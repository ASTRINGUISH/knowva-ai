"""Document ingestion for KNOWVA AI.

Pipeline: validate -> extract -> clean -> chunk (with metadata) -> embed (local) -> upsert into Qdrant.
Supported: PDF, DOCX, TXT, Markdown, CSV, XLSX, JSON.
Structured data (CSV/XLSX/JSON arrays) keeps sheet, row-range and column information.
"""
import io
import json
import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from app import db
from app.config import settings
from app.embeddings import embed_documents
from app.observability import write_event
from app import vector

log = logging.getLogger('knowva.ingest')

SUPPORTED = {'.pdf': 'pdf', '.docx': 'docx', '.txt': 'txt', '.md': 'markdown', '.markdown': 'markdown',
             '.csv': 'csv', '.xlsx': 'xlsx', '.json': 'json'}


class IngestError(ValueError):
    pass


@dataclass
class Section:
    text: str
    page: int | None = None
    section: str | None = None
    sheet: str | None = None
    row_start: int | None = None
    row_end: int | None = None
    columns: list[str] = field(default_factory=list)
    structured: bool = False


# ---------------------------------------------------------------- cleaning
def clean_text(text: str) -> str:
    text = (text or '').replace('\x00', ' ').replace('\r\n', '\n').replace('\r', '\n')
    text = re.sub(r'(\w)-\n(\w)', r'\1\2', text)          # de-hyphenate line breaks
    text = re.sub(r'[ \t\f\v]+', ' ', text)
    text = re.sub(r' *\n *', '\n', text)
    text = re.sub(r'\n{3,}', '\n\n', text)
    return text.strip()


# ---------------------------------------------------------------- extraction
def _decode(blob: bytes) -> str:
    for enc in ('utf-8-sig', 'cp1252', 'latin-1'):
        try:
            return blob.decode(enc)
        except UnicodeDecodeError:
            continue
    raise IngestError('Could not decode text file')


def parse_pdf(blob: bytes) -> tuple[list[Section], int]:
    import pymupdf as fitz  # PyMuPDF
    if not blob.startswith(b'%PDF'):
        raise IngestError('File is not a valid PDF (missing %PDF header)')
    try:
        doc = fitz.open(stream=blob, filetype='pdf')
    except Exception as exc:
        raise IngestError(f'Could not open PDF: {exc}') from exc
    with doc:
        if doc.needs_pass:
            raise IngestError('Encrypted PDFs are not supported')
        secs = [Section(clean_text(p.get_text('text')), page=i + 1) for i, p in enumerate(doc)]
        return [s for s in secs if s.text], doc.page_count


def _table_rows_text(header: list[str], rows: list[list[str]]) -> list[str]:
    out = []
    for r in rows:
        cells = [f'{h}: {v}' for h, v in zip(header, r) if str(v).strip()]
        if cells:
            out.append(' | '.join(cells))
    return out


def parse_docx(blob: bytes) -> list[Section]:
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    if not blob.startswith(b'PK'):
        raise IngestError('File is not a valid DOCX (not a zip container)')
    try:
        d = Document(io.BytesIO(blob))
    except Exception as exc:
        raise IngestError(f'Could not open DOCX: {exc}') from exc
    sections, heading, buf = [], None, []

    def flush():
        if buf:
            sections.append(Section(clean_text('\n'.join(buf)), section=heading))
            buf.clear()

    for child in d.element.body.iterchildren():
        tag = child.tag.split('}')[-1]
        if tag == 'p':
            p = Paragraph(child, d)
            if not p.text.strip():
                continue
            if p.style is not None and p.style.name.lower().startswith(('heading', 'title')):
                flush()
                heading = p.text.strip()
            buf.append(p.text)
        elif tag == 'tbl':
            t = Table(child, d)
            grid = [[c.text.strip() for c in row.cells] for row in t.rows]
            if grid:
                buf.append('Table: ' + ' || '.join(_table_rows_text(grid[0], grid[1:]) or [' | '.join(grid[0])]))
    flush()
    return [s for s in sections if s.text]


def parse_markdown(text: str) -> list[Section]:
    sections, heading, buf = [], None, []
    for line in text.splitlines():
        m = re.match(r'^(#{1,6})\s+(.*)', line)
        if m:
            if buf:
                sections.append(Section(clean_text('\n'.join(buf)), section=heading))
                buf = []
            heading = m.group(2).strip()
        buf.append(line)
    if buf:
        sections.append(Section(clean_text('\n'.join(buf)), section=heading))
    return [s for s in sections if s.text]


def _frame_sections(df, sheet: str | None, label: str) -> list[Section]:
    import pandas as pd
    df = df.dropna(how='all').dropna(axis=1, how='all')
    if df.empty:
        return []
    df.columns = [str(c).strip() for c in df.columns]
    cols = list(df.columns)
    n = settings().table_rows_per_chunk
    secs = []
    records = df.astype(object).where(pd.notna(df), '').values.tolist()
    # Header is spreadsheet row 1, so data row i (0-based) is spreadsheet row i + 2.
    for start in range(0, len(records), n):
        block = records[start:start + n]
        lines = []
        for offset, rec in enumerate(block):
            row_no = start + offset + 2
            cells = '; '.join(f'{c} = {_fmt(v)}' for c, v in zip(cols, rec) if str(v).strip() != '')
            lines.append(f'Row {row_no}: {cells}')
        where = f'sheet "{sheet}" of {label}' if sheet else label
        head = f'Table data from {where}. Columns: {", ".join(cols)}.'
        secs.append(Section(head + '\n' + '\n'.join(lines), sheet=sheet, row_start=start + 2,
                            row_end=start + len(block) + 1, columns=cols, structured=True))
    return secs


def _fmt(v):
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def parse_csv(blob: bytes, label: str) -> list[Section]:
    import pandas as pd
    try:
        df = pd.read_csv(io.StringIO(_decode(blob)), sep=None, engine='python')
    except Exception as exc:
        raise IngestError(f'Could not parse CSV: {exc}') from exc
    return _frame_sections(df, None, label)


def parse_xlsx(blob: bytes, label: str) -> list[Section]:
    import pandas as pd
    if not blob.startswith(b'PK'):
        raise IngestError('File is not a valid XLSX (not a zip container)')
    try:
        sheets = pd.read_excel(io.BytesIO(blob), sheet_name=None, engine='openpyxl')
    except Exception as exc:
        raise IngestError(f'Could not parse XLSX: {exc}') from exc
    secs = []
    for name, df in sheets.items():
        secs.extend(_frame_sections(df, str(name), label))
    return secs


def _flatten(obj, prefix=''):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from _flatten(v, f'{prefix}.{k}' if prefix else str(k))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _flatten(v, f'{prefix}[{i}]')
    else:
        yield prefix, obj


def parse_json(blob: bytes, label: str) -> list[Section]:
    import pandas as pd
    try:
        data = json.loads(_decode(blob))
    except json.JSONDecodeError as exc:
        raise IngestError(f'Invalid JSON: {exc}') from exc
    def is_table(v):
        return isinstance(v, list) and v and all(isinstance(x, dict) for x in v)

    def table(arr, key):
        rows = [{k: (json.dumps(v) if isinstance(v, (dict, list)) else v) for k, v in x.items()} for x in arr]
        return _frame_sections(pd.DataFrame(rows), key, label)

    # Arrays of objects become tables (row/column metadata); everything else is flattened to key paths.
    secs: list[Section] = []
    if is_table(data):
        secs = table(data, None)
    elif isinstance(data, dict):
        rest = {k: v for k, v in data.items() if not is_table(v)}
        if rest:
            secs.append(Section(clean_text('\n'.join(f'{p}: {v}' for p, v in _flatten(rest))), section='JSON fields'))
        for k, v in data.items():
            if is_table(v):
                secs.extend(table(v, k))
    else:
        secs.append(Section(clean_text('\n'.join(f'{p}: {v}' for p, v in _flatten(data))), section='JSON'))
    return [s for s in secs if s.text]


def extract(path: Path, file_type: str, label: str | None = None) -> tuple[list[Section], int | None]:
    blob = path.read_bytes()
    if not blob.strip():
        raise IngestError('File is empty')
    label = label or path.name
    if file_type == 'pdf':
        return parse_pdf(blob)
    if file_type == 'docx':
        return parse_docx(blob), None
    if file_type == 'markdown':
        return parse_markdown(_decode(blob)), None
    if file_type == 'txt':
        t = clean_text(_decode(blob))
        return ([Section(t)] if t else []), None
    if file_type == 'csv':
        return parse_csv(blob, label), None
    if file_type == 'xlsx':
        return parse_xlsx(blob, label), None
    if file_type == 'json':
        return parse_json(blob, label), None
    raise IngestError(f'Unsupported file type: {file_type}')


# ---------------------------------------------------------------- chunking
def split_text(text: str, size: int, overlap: int) -> list[str]:
    """Sentence/paragraph-aware chunking with character overlap."""
    if len(text) <= size:
        return [text]
    units = [u.strip() for u in re.split(r'(?<=[.!?])\s+|\n+', text) if u.strip()]
    # Hard-split very long units.
    parts = []
    for u in units:
        while len(u) > size:
            parts.append(u[:size])
            u = u[size - overlap:]
        parts.append(u)
    chunks, cur = [], []
    for u in parts:
        if cur and sum(len(x) + 1 for x in cur) + len(u) > size:
            chunks.append(' '.join(cur))
            tail, tail_len = [], 0
            for x in reversed(cur):
                if tail_len + len(x) > overlap:
                    break
                tail.insert(0, x)
                tail_len += len(x) + 1
            cur = tail
        cur.append(u)
    if cur:
        chunks.append(' '.join(cur))
    return chunks


def build_chunks(sections: list[Section]) -> list[Section]:
    s = settings()
    out = []
    for sec in sections:
        if sec.structured:
            out.append(sec)
            continue
        for piece in split_text(sec.text, s.chunk_size, s.chunk_overlap):
            out.append(Section(piece, page=sec.page, section=sec.section))
    return out


# ---------------------------------------------------------------- pipeline
def process_document(document_id: str) -> dict:
    t0 = time.perf_counter()
    doc = db.one('SELECT * FROM documents WHERE id=?', (document_id,))
    if not doc:
        raise IngestError(f'Document {document_id} not found')
    db.execute("UPDATE documents SET status='processing', error=NULL WHERE id=?", (document_id,))
    try:
        sections, page_count = extract(Path(doc['stored_path']), doc['file_type'], doc['filename'])
        chunks = build_chunks(sections)
        if not chunks:
            raise IngestError('No extractable text found (scanned/image-only documents are not supported)')
        t_embed = time.perf_counter()
        texts_for_embedding = [f"{doc['filename']}" + (f" — {c.section}" if c.section else '') +
                               (f" — sheet {c.sheet}" if c.sheet else '') + f"\n{c.text}" for c in chunks]
        vectors = embed_documents(texts_for_embedding)
        embed_ms = (time.perf_counter() - t_embed) * 1000
        records = []
        for i, (c, v) in enumerate(zip(chunks, vectors)):
            payload = {'document_id': document_id, 'filename': doc['filename'], 'file_type': doc['file_type'],
                       'category': doc['category'], 'chunk_index': i, 'text': c.text, 'page': c.page,
                       'section': c.section, 'sheet': c.sheet, 'row_start': c.row_start, 'row_end': c.row_end,
                       'columns': c.columns}
            records.append({'id': vector.point_id(document_id, i), 'vector': v, 'payload': payload})
        vector.delete_document(document_id)   # idempotent re-index
        vector.upsert(records)
        db.execute("UPDATE documents SET status='ready', chunk_count=?, page_count=?, indexed_at=?, error=NULL "
                   "WHERE id=?", (len(chunks), page_count, db.now(), document_id))
        result = {'document_id': document_id, 'status': 'ready', 'chunks': len(chunks)}
        write_event({'kind': 'ingest', 'status': 'ok', 'document_id': document_id, 'filename': doc['filename'],
                     'file_type': doc['file_type'], 'chunks': len(chunks), 'embed_ms': round(embed_ms, 1),
                     'total_ms': round((time.perf_counter() - t0) * 1000, 1)})
        log.info('Indexed %s (%s chunks)', doc['filename'], len(chunks))
        return result
    except Exception as exc:
        msg = str(exc) if isinstance(exc, IngestError) else f'{type(exc).__name__}: {exc}'
        db.execute("UPDATE documents SET status='failed', error=? WHERE id=?", (msg[:500], document_id))
        write_event({'kind': 'ingest', 'status': 'error', 'document_id': document_id, 'filename': doc['filename'],
                     'error': msg[:500], 'total_ms': round((time.perf_counter() - t0) * 1000, 1)})
        log.exception('Ingestion failed for %s', doc['filename'])
        raise
