"""KNOWVA AI — FastAPI application (local, no paid services). Swagger UI at /docs."""
import hashlib
import re
import logging
import statistics
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from app import __version__, db, evaluation, llm, memory, runtime_settings, vector
from app.config import ROOT, settings
from app.guardrails import check_input, sanitize_evidence, validate_output
from app.observability import configure_logging, read_traces, write_event
from app.prompts import PROMPTS, REFUSAL
from app.rag import answer_question
from worker.ingest import SUPPORTED, process_document

configure_logging()
log = logging.getLogger('knowva.api')
BASE = Path(__file__).resolve().parent
PROJECT_ROOT = BASE.parent


def display_path(path) -> str:
    """Path shown in the UI/API: relative to the project when possible, so the user's home folder is not exposed."""
    p = Path(path).resolve()
    try:
        return p.relative_to(PROJECT_ROOT).as_posix()
    except ValueError:
        return p.name
SAMPLE_DIR = ROOT / 'sample_data'
_index_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='knowva-index')


def _warmup():
    try:
        from app.embeddings import embed_query
        embed_query('warm up')
        vector.client()
        log.info('Embedding model and vector store ready')
    except Exception:
        log.exception('Warm-up failed')


def repair_vector_store() -> list[str]:
    """SQLite may say "ready" while Qdrant is missing or incomplete (deleted data/qdrant folder, crash
    mid-upsert). Re-index every such document from its stored upload. Returns the re-queued filenames."""
    requeued = []
    try:
        for d in db.rows("SELECT id,filename,chunk_count,stored_path FROM documents WHERE status='ready'"):
            if vector.count(d['id']) != d['chunk_count']:
                if not Path(d['stored_path']).exists():
                    db.execute("UPDATE documents SET status='failed', error=? WHERE id=?",
                               ('Stored file missing; re-upload the document', d['id']))
                    continue
                log.warning('Vector store out of sync for %s; re-indexing', d['filename'])
                db.execute("UPDATE documents SET status='queued' WHERE id=?", (d['id'],))
                _queue_index(d['id'])
                requeued.append(d['filename'])
    except Exception:
        log.exception('Vector consistency check failed')
    return requeued


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings().ensure_dirs()
    # Documents left mid-index by a previous crash are re-queued.
    for d in db.rows("SELECT id FROM documents WHERE status IN ('queued','processing')"):
        _queue_index(d['id'])
    repair_vector_store()
    # Fresh install (empty knowledge base): rebuild SQLite + Qdrant from ./sample_data automatically.
    if settings().autoload_samples and SAMPLE_DIR.exists() and not db.one('SELECT id FROM documents LIMIT 1'):
        log.info('Empty knowledge base: indexing sample documents from %s', SAMPLE_DIR)
        load_samples()
    # Evaluation runs cannot resume after a restart; mark them so the UI does not wait forever.
    db.execute("UPDATE eval_runs SET status='failed', finished_at=?, error='Interrupted by server restart' "
               "WHERE status IN ('queued','running')", (db.now(),))
    threading.Thread(target=_warmup, daemon=True).start()
    yield
    _index_pool.shutdown(wait=False, cancel_futures=True)
    vector.close()


app = FastAPI(
    title='KNOWVA AI — Enterprise Knowledge Intelligence Assistant',
    version=__version__,
    description='Local RAG assistant: document ingestion, Qdrant retrieval, Ollama generation, citations, '
                'guardrails, evaluation and observability. Runs fully on your machine.',
    docs_url='/docs', redoc_url='/redoc', lifespan=lifespan)
app.mount('/static', StaticFiles(directory=BASE / 'static'), name='static')
templates = Jinja2Templates(directory=BASE / 'templates')


@app.exception_handler(llm.LLMError)
async def llm_error_handler(_req: Request, exc: llm.LLMError):
    return JSONResponse(status_code=503, content={'detail': f'Local LLM unavailable: {exc}. '
                                                            'Start Ollama and run: ollama pull ' + settings().llm_model})


# ------------------------------------------------------------------ models
class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    conversation_id: str | None = None
    top_k: int | None = Field(default=None, ge=1, le=20)
    prompt_version: str | None = None
    document_ids: list[str] | None = None
    file_types: list[str] | None = None
    categories: list[str] | None = None


class SettingsUpdate(BaseModel):
    values: dict


class PromptActivate(BaseModel):
    version: str


DATASET_PATTERN = '^(main|heldout)$'


class EvalRequest(BaseModel):
    dataset: str = Field(default='main', pattern=DATASET_PATTERN)
    prompt_version: str | None = None
    top_k: int | None = Field(default=None, ge=1, le=20)
    limit: int | None = Field(default=None, ge=1, le=100)
    label: str | None = None


class CompareRequest(BaseModel):
    dataset: str = Field(default='main', pattern=DATASET_PATTERN)
    prompt_versions: list[str] = Field(min_length=2, max_length=len(PROMPTS))
    top_k: int | None = Field(default=None, ge=1, le=20)
    limit: int | None = Field(default=None, ge=1, le=100)


class GuardTest(BaseModel):
    text: str = Field(max_length=10000)
    mode: str = Field(default='input', pattern='^(input|evidence|output)$')
    evidence: list[str] = []


class FeedbackIn(BaseModel):
    request_id: str | None = None
    rating: int = Field(ge=-1, le=1)
    note: str = Field(default='', max_length=500)


# ------------------------------------------------------------------ UI
@app.get('/', response_class=HTMLResponse, include_in_schema=False)
def home(request: Request):
    return templates.TemplateResponse(request, 'index.html', {'version': __version__})


# ------------------------------------------------------------------ health
@app.get('/api/health', tags=['Health'])
def health():
    from app.embeddings import is_loaded
    s = settings()
    try:
        db.one('SELECT 1 AS ok')
        db_ok = True
    except Exception:
        db_ok = False
    try:
        vectors = vector.count()
        vec_ok = True
    except Exception as exc:
        vectors, vec_ok = str(exc), False
    ollama = llm.health()
    ok = db_ok and vec_ok and ollama['reachable'] and ollama['model_available']
    return {'status': 'ok' if ok else 'degraded', 'version': __version__, 'database': db_ok,
            'vector_store': {'ok': vec_ok, 'mode': 'qdrant-local', 'path': display_path(s.qdrant_path), 'points': vectors},
            'embeddings': {'model': s.embed_model, 'provider': s.embed_provider, 'loaded': is_loaded()},
            'llm': ollama}


@app.get('/health/live', tags=['Health'], include_in_schema=False)
def live():
    return {'status': 'alive'}


# ------------------------------------------------------------------ documents
def _queue_index(doc_id: str):
    def job():
        try:
            process_document(doc_id)
        except Exception:
            pass  # status + error already stored on the document
    _index_pool.submit(job)


WINDOWS_RESERVED = {'con', 'prn', 'aux', 'nul', *(f'com{i}' for i in range(1, 10)), *(f'lpt{i}' for i in range(1, 10))}
BLOCKED_INNER_EXT = {'.exe', '.dll', '.bat', '.cmd', '.ps1', '.vbs', '.js', '.jar', '.msi', '.scr', '.sh', '.com', '.hta'}


def safe_filename(raw: str | None) -> tuple[str, str | None]:
    """Return (display_name, error). Strips any directory part (both / and backslash), rejects control
    characters, reserved device names, hidden/dot names, over-long names and double extensions that hide
    an executable (report.exe.pdf). The stored file is always named <uuid><ext>, never the user's name."""
    name = (raw or '').replace('\\', '/').split('/')[-1].strip()
    if not name or name in ('.', '..'):
        return name, 'Missing or invalid filename'
    if any(ord(ch) < 32 or ch in '<>:"|?*' for ch in name):
        return name, 'Filename contains invalid characters'
    if len(name) > 180:
        return name[:180], 'Filename is too long (max 180 characters)'
    stem = name.split('.')[0].lower()
    if name.startswith('.') or stem in WINDOWS_RESERVED:
        return name, 'Filename is not allowed'
    inner = {('.' + p).lower() for p in name.split('.')[1:-1]}
    if inner & BLOCKED_INNER_EXT:
        return name, 'Executable double extensions are not allowed'
    return name, None


ZIP_MAGIC = b'PK\x03\x04'
MAGIC = {'pdf': b'%PDF', 'docx': ZIP_MAGIC, 'xlsx': ZIP_MAGIC}
BINARY_MAGIC = (b'MZ', b'\x7fELF', ZIP_MAGIC, b'%PDF')


def content_error(blob: bytes, file_type: str) -> str | None:
    """Cheap content sniffing so a renamed binary is rejected before it is stored."""
    if file_type in MAGIC:
        if not blob.startswith(MAGIC[file_type]):
            return f'File content does not match the .{file_type} format'
        return None
    head = blob[:8192]
    if b'\x00' in head or head.startswith(BINARY_MAGIC):
        return f'Binary content is not allowed for {file_type} files'
    return None


def _register_file(raw_name: str, blob: bytes, category: str) -> dict:
    name, err = safe_filename(raw_name)
    if err:
        return {'filename': name, 'status': 'rejected', 'error': err}
    suffix = Path(name).suffix.lower()
    if suffix not in SUPPORTED:
        return {'filename': name, 'status': 'rejected',
                'error': f'Unsupported type {suffix or "(none)"}. Allowed: {", ".join(sorted(SUPPORTED))}'}
    if not blob:
        return {'filename': name, 'status': 'rejected', 'error': 'File is empty'}
    if len(blob) > settings().max_upload_bytes:
        return {'filename': name, 'status': 'rejected',
                'error': f'File exceeds {settings().max_upload_bytes // (1024 * 1024)} MB limit'}
    bad = content_error(blob, SUPPORTED[suffix])
    if bad:
        return {'filename': name, 'status': 'rejected', 'error': bad}
    sha = hashlib.sha256(blob).hexdigest()
    dup = db.one('SELECT id,filename,status FROM documents WHERE sha256=?', (sha,))
    if dup:
        return {'filename': name, 'status': 'duplicate', 'document_id': dup['id'],
                'error': f'Identical content already uploaded as {dup["filename"]}'}
    doc_id = uuid.uuid4().hex
    stored = settings().upload_dir / f'{doc_id}{suffix}'
    stored.write_bytes(blob)
    db.execute('INSERT INTO documents(id,filename,file_type,stored_path,size_bytes,sha256,status,category,created_at) '
               'VALUES (?,?,?,?,?,?,?,?,?)', (doc_id, name, SUPPORTED[suffix], str(stored), len(blob), sha,
                                             'queued', category, db.now()))
    write_event({'kind': 'upload', 'status': 'ok', 'document_id': doc_id, 'filename': name, 'bytes': len(blob)})
    _queue_index(doc_id)
    return {'filename': name, 'status': 'queued', 'document_id': doc_id}


@app.post('/api/documents/upload', tags=['Documents'])
async def upload_documents(files: list[UploadFile] = File(...), category: str = Form('general')):
    """Upload one or more PDF, DOCX, TXT, MD, CSV, XLSX or JSON files. Indexing runs in the background."""
    category = re.sub(r'[^a-z0-9_-]+', '-', (category or 'general').strip().lower())[:40].strip('-') or 'general'
    if len(files) > 20:
        raise HTTPException(400, 'At most 20 files per upload')
    results = []
    for f in files:
        blob = await f.read(settings().max_upload_bytes + 1)
        results.append(_register_file(f.filename, blob, category))
    return {'results': results}


@app.get('/api/documents', tags=['Documents'])
def list_documents(status: str | None = None, file_type: str | None = None):
    sql, params = 'SELECT id,filename,file_type,size_bytes,status,error,chunk_count,page_count,category,created_at,' \
                  'indexed_at FROM documents WHERE 1=1', []
    if status:
        sql += ' AND status=?'
        params.append(status)
    if file_type:
        sql += ' AND file_type=?'
        params.append(file_type)
    return {'documents': db.rows(sql + ' ORDER BY created_at DESC', params)}


@app.get('/api/documents/{document_id}', tags=['Documents'])
def get_document(document_id: str):
    d = db.one('SELECT id,filename,file_type,size_bytes,status,error,chunk_count,page_count,category,created_at,'
               'indexed_at FROM documents WHERE id=?', (document_id,))
    if not d:
        raise HTTPException(404, 'Document not found')
    d['vectors'] = vector.count(document_id)
    return d


@app.get('/api/documents/{document_id}/status', tags=['Documents'])
def document_status(document_id: str):
    d = db.one('SELECT id,filename,status,error,chunk_count,indexed_at FROM documents WHERE id=?', (document_id,))
    if not d:
        raise HTTPException(404, 'Document not found')
    return d


@app.get('/api/indexing/status', tags=['Documents'])
def indexing_status():
    counts = {r['status']: r['n'] for r in db.rows('SELECT status,count(*) AS n FROM documents GROUP BY status')}
    total_chunks = db.one("SELECT coalesce(sum(chunk_count),0) AS n FROM documents WHERE status='ready'")['n']
    return {'documents': counts, 'total_chunks': total_chunks, 'vector_points': vector.count(),
            'in_progress': counts.get('queued', 0) + counts.get('processing', 0)}


@app.post('/api/documents/{document_id}/reindex', tags=['Documents'])
def reindex_document(document_id: str):
    d = db.one('SELECT id,status FROM documents WHERE id=?', (document_id,))
    if not d:
        raise HTTPException(404, 'Document not found')
    if d['status'] in ('queued', 'processing'):
        raise HTTPException(409, 'Document is already being indexed')
    db.execute("UPDATE documents SET status='queued', error=NULL WHERE id=?", (document_id,))
    _queue_index(document_id)
    return {'document_id': document_id, 'status': 'queued'}


@app.delete('/api/documents/{document_id}', tags=['Documents'])
def delete_document(document_id: str):
    d = db.one('SELECT id,filename,stored_path,status FROM documents WHERE id=?', (document_id,))
    if not d:
        raise HTTPException(404, 'Document not found')
    if d['status'] == 'processing':
        raise HTTPException(409, 'Document is being indexed; try again in a moment')
    vector.delete_document(document_id)
    Path(d['stored_path']).unlink(missing_ok=True)
    db.execute('DELETE FROM documents WHERE id=?', (document_id,))
    write_event({'kind': 'delete', 'status': 'ok', 'document_id': document_id, 'filename': d['filename']})
    return {'deleted': True, 'document_id': document_id, 'filename': d['filename']}


@app.post('/api/demo/load-samples', tags=['Documents'])
def load_samples():
    """Upload & index the fictional sample enterprise documents from ./sample_data."""
    if not SAMPLE_DIR.exists():
        raise HTTPException(404, 'sample_data folder not found. Run: python scripts/generate_sample_data.py')
    results = []
    for p in sorted(SAMPLE_DIR.iterdir()):
        if p.is_file() and p.suffix.lower() in SUPPORTED and not p.name.lower().startswith('readme'):
            cat ='business-data' if p.suffix.lower() in ('.csv', '.xlsx', '.json') else 'sample'
            results.append(_register_file(p.name, p.read_bytes(), cat))
    return {'results': results}


# ------------------------------------------------------------------ chat
@app.post('/api/chat', tags=['Chat'])
def chat(body: ChatRequest):
    """Ask a question. Returns a grounded answer with citations, or an evidence-based refusal."""
    if body.prompt_version and body.prompt_version not in PROMPTS:
        raise HTTPException(400, f'Unknown prompt version {body.prompt_version}')
    if runtime_settings.get('hitl_enabled') and any(
            w in body.question.lower() for w in ('delete ', 'export all', 'send to ', 'update policy')):
        aid = uuid.uuid4().hex[:12]
        db.execute('INSERT INTO approvals(id,question,status,created_at) VALUES (?,?,?,?)',
                   (aid, body.question, 'pending', db.now()))
        db.record_guardrail('input', 'hitl_approval_required', body.question[:200])
        return {'answer': 'This request looks like an action and requires administrator approval. '
                          'It has been queued on the Guardrails page.', 'status': 'pending_approval',
                'approval_id': aid, 'sources': [], 'conversation_id': body.conversation_id}
    filters = {'document_id': body.document_ids, 'file_type': body.file_types, 'category': body.categories}
    filters = {k: v for k, v in filters.items() if v}
    return answer_question(body.question, body.conversation_id, filters or None,
                           overrides={'top_k': body.top_k, 'prompt_version': body.prompt_version})


@app.get('/api/conversations', tags=['Chat'])
def conversations():
    return {'conversations': memory.list_conversations()}


@app.get('/api/conversations/{conversation_id}/messages', tags=['Chat'])
def conversation_messages(conversation_id: str):
    return {'conversation_id': conversation_id, 'messages': memory.list_messages(conversation_id)}


@app.delete('/api/conversations/{conversation_id}', tags=['Chat'])
def delete_conversation(conversation_id: str):
    if not memory.delete_conversation(conversation_id):
        raise HTTPException(404, 'Conversation not found')
    return {'deleted': True}


@app.post('/api/feedback', tags=['Chat'])
def feedback(body: FeedbackIn):
    db.execute('INSERT INTO feedback(request_id,rating,note,created_at) VALUES (?,?,?,?)',
               (body.request_id, body.rating, body.note, db.now()))
    write_event({'kind': 'feedback', 'status': 'ok', 'request_id': body.request_id, 'rating': body.rating})
    return {'saved': True}


# ------------------------------------------------------------------ prompts & settings
@app.get('/api/prompts', tags=['Prompt configuration'])
def prompts():
    return {'active': runtime_settings.get('prompt_version'), 'prompts': [p.to_dict() for p in PROMPTS.values()],
            'refusal_text': REFUSAL}


@app.put('/api/prompts/active', tags=['Prompt configuration'])
def activate_prompt(body: PromptActivate):
    try:
        runtime_settings.update({'prompt_version': body.version})
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {'active': body.version}


@app.get('/api/settings', tags=['Prompt configuration'])
def get_settings():
    s = settings()
    return {'values': runtime_settings.get_all(), 'defaults': runtime_settings.defaults(),
            'static': {'llm_model': s.llm_model, 'llm_provider': s.llm_provider, 'ollama_url': s.ollama_url,
                       'embed_model': s.embed_model, 'chunk_size': s.chunk_size, 'chunk_overlap': s.chunk_overlap,
                       'max_upload_mb': s.max_upload_bytes // (1024 * 1024), 'qdrant_path': display_path(s.qdrant_path),
                       'sqlite_path': display_path(s.sqlite_path), 'trace_file': display_path(s.trace_file)}}


@app.put('/api/settings', tags=['Prompt configuration'])
def update_settings(body: SettingsUpdate):
    try:
        return {'values': runtime_settings.update(body.values)}
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post('/api/settings/reset', tags=['Prompt configuration'])
def reset_settings():
    return {'values': runtime_settings.reset()}


# ------------------------------------------------------------------ evaluation
@app.get('/api/evaluation/dataset', tags=['Evaluation'])
def eval_dataset(name: str = Query('main', pattern=DATASET_PATTERN)):
    """`main` = development dataset (used to choose the prompt); `heldout` = never used for tuning."""
    return {'name': name, 'items': evaluation.load_dataset(name)}


@app.post('/api/evaluation/run', tags=['Evaluation'])
def run_evaluation(body: EvalRequest):
    """Start an evaluation run on the fixed dataset (runs in the background; poll /api/evaluation/runs/{id})."""
    if evaluation.is_running():
        raise HTTPException(409, 'An evaluation is already running')
    pv = body.prompt_version or runtime_settings.get('prompt_version')
    if pv not in PROMPTS:
        raise HTTPException(400, f'Unknown prompt version {pv}')
    rid = evaluation.create_run(pv, body.top_k or runtime_settings.get('top_k'), body.label, body.dataset)
    evaluation.run_in_background([rid], body.limit)
    return {'run_id': rid, 'status': 'queued', 'dataset': body.dataset}


@app.post('/api/evaluation/compare', tags=['Evaluation'])
def compare_prompts(body: CompareRequest):
    """Run the same fixed dataset once per prompt version for side-by-side comparison."""
    if evaluation.is_running():
        raise HTTPException(409, 'An evaluation is already running')
    bad = [v for v in body.prompt_versions if v not in PROMPTS]
    if bad:
        raise HTTPException(400, f'Unknown prompt versions: {bad}')
    label = 'compare-' + uuid.uuid4().hex[:6]
    top_k = body.top_k or runtime_settings.get('top_k')
    ids = [evaluation.create_run(v, top_k, label, body.dataset) for v in body.prompt_versions]
    evaluation.run_in_background(ids, body.limit)
    return {'label': label, 'run_ids': ids, 'status': 'queued', 'dataset': body.dataset}


@app.get('/api/evaluation/runs', tags=['Evaluation'])
def eval_runs():
    return {'running': evaluation.is_running(), 'runs': evaluation.list_runs()}


@app.get('/api/evaluation/runs/{run_id}', tags=['Evaluation'])
def eval_run(run_id: str):
    r = evaluation.get_run(run_id)
    if not r:
        raise HTTPException(404, 'Run not found')
    return r


@app.get('/api/evaluation/results', tags=['Evaluation'])
def eval_latest(dataset: str | None = Query(None, pattern=DATASET_PATTERN)):
    """Latest completed evaluation run (summary + per-question results), optionally for one dataset."""
    sql, params = "SELECT id FROM eval_runs WHERE status='completed'", []
    if dataset:
        sql += ' AND dataset=?'
        params.append(dataset)
    r = db.one(sql + ' ORDER BY finished_at DESC LIMIT 1', params)
    if not r:
        return {'run': None}
    return {'run': evaluation.get_run(r['id'])}


# ------------------------------------------------------------------ guardrails
@app.get('/api/guardrails/events', tags=['Guardrails'])
def guardrail_events(limit: int = Query(100, ge=1, le=1000)):
    events = db.rows('SELECT * FROM guardrail_events ORDER BY id DESC LIMIT ?', (limit,))
    counts = db.rows('SELECT stage,rule,count(*) AS n FROM guardrail_events GROUP BY stage,rule ORDER BY n DESC')
    return {'events': events, 'counts': counts}


@app.post('/api/guardrails/test', tags=['Guardrails'])
def guardrail_test(body: GuardTest):
    """Dry-run a guardrail without calling the LLM."""
    if body.mode == 'input':
        r = check_input(body.text, settings().max_question_chars)
        return {'mode': 'input', 'allowed': r.allowed, 'rule': r.rule, 'message': r.message}
    if body.mode == 'evidence':
        clean, found = sanitize_evidence(body.text)
        return {'mode': 'evidence', 'neutralised': found, 'clean_text': clean}
    chk = validate_output(body.text, body.evidence or [], REFUSAL)
    return {'mode': 'output', 'status': chk.status, 'answer': chk.answer, 'events': chk.events,
            'support': round(chk.support, 3), 'cited': chk.cited_indices}


@app.get('/api/approvals', tags=['Guardrails'])
def approvals():
    return {'approvals': db.rows('SELECT * FROM approvals ORDER BY created_at DESC LIMIT 100')}


@app.post('/api/approvals/{approval_id}/decision', tags=['Guardrails'])
def approval_decision(approval_id: str, approve: bool = Query(...)):
    n = db.execute("UPDATE approvals SET status=?, reviewed_at=? WHERE id=? AND status='pending'",
                   ('approved' if approve else 'rejected', db.now(), approval_id))
    if not n:
        raise HTTPException(404, 'Pending approval not found')
    # Decision record only: approving never executes an action automatically.
    return {'status': 'approved' if approve else 'rejected', 'executed': False}


# ------------------------------------------------------------------ observability
def _pct(vals, q):
    v = evaluation.percentile(vals, q)  # nearest-rank, same method as the evaluation report
    return round(v, 1) if v is not None else None


@app.get('/api/metrics', tags=['Observability'])
def metrics():
    reqs = db.rows("SELECT * FROM request_metrics WHERE kind='chat' ORDER BY created_at DESC LIMIT 500")
    tot = [r['total_ms'] for r in reqs if r['total_ms'] is not None]
    ret = [r['retrieval_ms'] for r in reqs if r['retrieval_ms'] is not None]
    gen = [r['generation_ms'] for r in reqs if r['generation_ms'] is not None]
    by_status: dict[str, int] = {}
    for r in reqs:
        by_status[r['status']] = by_status.get(r['status'], 0) + 1
    docs = db.rows('SELECT file_type,status,count(*) AS n,coalesce(sum(chunk_count),0) AS chunks '
                   'FROM documents GROUP BY file_type,status')
    fb = db.rows('SELECT rating,count(*) AS n FROM feedback GROUP BY rating')
    latest = db.one("SELECT id,summary,prompt_version,model,finished_at FROM eval_runs WHERE status='completed' "
                    "ORDER BY finished_at DESC LIMIT 1")
    if latest:
        import json
        latest['summary'] = json.loads(latest['summary'])
    return {
        'requests': {'total': len(reqs), 'by_status': by_status, 'errors': by_status.get('error', 0),
                     'latency_ms': {'mean': round(statistics.mean(tot), 1) if tot else None,
                                    'p50': _pct(tot, .5), 'p95': _pct(tot, .95)},
                     'retrieval_ms_mean': round(statistics.mean(ret), 1) if ret else None,
                     'generation_ms_mean': round(statistics.mean(gen), 1) if gen else None,
                     'avg_chunks': round(statistics.mean(r['chunk_count'] or 0 for r in reqs), 2) if reqs else None},
        'recent': list(reversed(reqs[:40])),
        'documents': docs,
        'guardrails': db.rows('SELECT rule,count(*) AS n FROM guardrail_events GROUP BY rule ORDER BY n DESC'),
        'feedback': fb,
        'latest_evaluation': latest,
        'model': llm.model_name(),
    }


@app.get('/api/observability/traces', tags=['Observability'])
def traces(limit: int = Query(100, ge=1, le=1000), kind: str | None = None):
    return {'traces': read_traces(limit, kind), 'file': display_path(settings().trace_file)}


@app.get('/api/observability/requests/{request_id}', tags=['Observability'])
def request_detail(request_id: str):
    r = db.one('SELECT * FROM request_metrics WHERE request_id=?', (request_id,))
    if not r:
        raise HTTPException(404, 'Request not found')
    r['guardrail_events'] = db.rows('SELECT stage,rule,detail,created_at FROM guardrail_events WHERE request_id=?',
                                    (request_id,))
    r['trace'] = next((t for t in read_traces(2000) if t.get('request_id') == request_id), None)
    return r
