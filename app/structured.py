"""Deterministic structured-data analytics over uploaded CSV / XLSX / JSON tables (pandas).

Semantic retrieval cannot add up spreadsheet rows reliably, so questions that ask for an aggregate
("total", "average", "highest", "how many", "compare", "by region") are first offered to this module.
It works only on the original uploaded files (no text-to-SQL, no extra database):

  1. detect the operation (sum, mean, count, max, min, compare) and an optional group-by column;
  2. pick the table and numeric column whose names best match the question (with a small synonym map);
  3. filter rows by category values named in the question ("South", "Q4 2025", "Engineering");
  4. compute the result with pandas and cite the file, sheet and spreadsheet row numbers used.

If the question does not clearly match a table and a column, the module returns None and the normal
RAG pipeline answers instead. Row numbers follow the ingestion convention: header = row 1, first data
row = row 2 (after empty rows are dropped), so citations match the indexed chunks.
"""
import io
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from app import db

TABULAR = ('csv', 'xlsx', 'json')

OPS = [  # order matters: first match wins
    ('compare', r'\b(?:compare|comparison|versus|vs\.?|difference\s+between)\b'),
    ('mean', r'\b(?:average|mean|avg)\b'),
    ('max', r'\b(?:highest|maximum|max|largest|biggest|greatest|most|top|best)\b'),
    ('min', r'\b(?:lowest|minimum|min|smallest|least|fewest|worst)\b'),
    ('sum', r'\b(?:total|sum|combined|overall|altogether|aggregate|in\s+total)\b'),
    ('count', r'\b(?:how\s+many|number\s+of|count)\b'),
]
SYNONYMS = {
    'revenue': {'sales', 'turnover', 'income'}, 'price': {'cost', 'priced', 'pricing'},
    'headcount': {'employees', 'staff', 'people', 'employee', 'headcount'}, 'attrition': {'turnover', 'churn'},
    'spent': {'spend', 'spending', 'expenditure', 'expenses'}, 'budget': {'budgeted', 'allocation'},
    'units': {'unit', 'volume'}, 'sold': {'sold', 'sales'}, 'users': {'user', 'seats'},
    'achievement': {'achieved', 'attainment'},
}
STOP = set('the a an of in on for to and or by per each with what which who is was were are how many much '
           'total sum average mean highest lowest all across did does do has have had its their than'.split())


def _tokens(text: str) -> list[str]:
    toks = re.findall(r'[a-z0-9]+', re.sub(r'([a-z])([A-Z])', r'\1 \2', str(text)).lower().replace('_', ' '))
    return [t[:-1] if len(t) > 3 and t.endswith('s') and not t.endswith('ss') else t for t in toks]


@dataclass
class Table:
    document_id: str
    filename: str
    file_type: str
    sheet: str | None
    df: pd.DataFrame          # cleaned, with a 'row' column holding the spreadsheet row number
    numeric: list[str] = field(default_factory=list)
    categorical: list[str] = field(default_factory=list)


_cache: dict[tuple, list[Table]] = {}


def _frames(path: Path, file_type: str) -> list[tuple[str | None, pd.DataFrame]]:
    blob = path.read_bytes()
    if file_type == 'csv':
        from worker.ingest import _decode
        return [(None, pd.read_csv(io.StringIO(_decode(blob)), sep=None, engine='python'))]
    if file_type == 'xlsx':
        return [(str(k), v) for k, v in pd.read_excel(io.BytesIO(blob), sheet_name=None, engine='openpyxl').items()]
    data = json.loads(blob.decode('utf-8-sig'))
    is_table = lambda v: isinstance(v, list) and v and all(isinstance(x, dict) for x in v)  # noqa: E731
    if is_table(data):
        return [(None, pd.DataFrame(data))]
    if isinstance(data, dict):
        return [(k, pd.DataFrame(v)) for k, v in data.items() if is_table(v)]
    return []


def load_tables(filters: dict | None = None) -> list[Table]:
    docs = db.rows("SELECT id,filename,file_type,stored_path,category,indexed_at FROM documents "
                   "WHERE status='ready' AND file_type IN ('csv','xlsx','json')")
    f = filters or {}
    out = []
    for d in docs:
        if f.get('document_id') and d['id'] not in f['document_id']:
            continue
        if f.get('file_type') and d['file_type'] not in f['file_type']:
            continue
        if f.get('category') and d['category'] not in f['category']:
            continue
        key = (d['id'], d['indexed_at'])
        if key not in _cache:
            tables = []
            try:
                for sheet, df in _frames(Path(d['stored_path']), d['file_type']):
                    df = df.dropna(how='all').dropna(axis=1, how='all').reset_index(drop=True)
                    if df.empty:
                        continue
                    df.columns = [str(c).strip() for c in df.columns]
                    df['row'] = range(2, len(df) + 2)
                    num = [c for c in df.columns if c != 'row' and pd.api.types.is_numeric_dtype(df[c])]
                    cat = [c for c in df.columns if c != 'row' and c not in num and df[c].map(
                        lambda v: isinstance(v, str)).all()]
                    tables.append(Table(d['id'], d['filename'], d['file_type'], sheet, df, num, cat))
            except Exception:
                tables = []
            _cache[key] = tables
        out.extend(_cache[key])
    return out


def _col_score(col: str, qtok: set[str]) -> float:
    ctoks = [t for t in _tokens(col) if t not in STOP]
    score = 0.0
    for t in ctoks:
        if t in qtok:
            score += 1
        elif qtok & SYNONYMS.get(t, set()):
            score += 0.8
    return score


def _value_filters(t: Table, q_low: str, qtok: set[str]) -> dict[str, list[str]]:
    """Category values named in the question. Per column keep the best-matching values only."""
    filters = {}
    for c in t.categorical:
        values = list(dict.fromkeys(t.df[c].astype(str)))
        scored = []
        for v in values:
            vt = [x for x in _tokens(v) if x not in STOP]
            if not vt:
                continue
            frac = sum(1 for x in vt if x in qtok) / len(vt)
            if re.search(r'(?<![a-z0-9])' + re.escape(v.lower()) + r'(?![a-z0-9])', q_low):
                frac = 1.0
            scored.append((frac, v))
        best = max((s for s, _ in scored), default=0)
        if best <= 0:
            continue
        keep = [v for s, v in scored if s == best]
        # "2025" matches every quarter -> no information; a value hit by only a generic token is ignored
        if len(keep) < len(values):
            filters[c] = keep
    return filters


def _group_col(t: Table, q: str) -> str | None:
    # Explicit grouping phrases ("by region", "per quarter") take priority over "which/what X"; every
    # occurrence is checked, so a leading "What is the average ... by Region?" still groups by Region.
    # "across (all) X" means aggregate over X, so it is deliberately not a grouping phrase.
    for rx in (r'\b(?:by|per|for\s+each|each|for\s+every|every)\s+([a-z_ ]{3,30})',
               r'\b(?:which|what)\s+([a-z_ ]{3,30})'):
        for m in re.finditer(rx, q):
            words = set(_tokens(m.group(1))[:2])
            for c in t.categorical:
                if set(_tokens(c)) & words:
                    return c
    return None


def _fmt(v) -> str:
    if isinstance(v, float):
        return f'{v:,.2f}'.rstrip('0').rstrip('.') if not v.is_integer() else f'{int(v):,}'
    return f'{v:,}' if isinstance(v, int) else str(v)


def _row_text(t: Table, r: pd.Series) -> str:
    return f'Row {int(r["row"])}: ' + '; '.join(f'{c} = {_fmt(r[c])}' for c in t.df.columns if c != 'row')


def analyse(question: str, filters: dict | None = None) -> dict | None:
    q = question.lower()
    op = next((name for name, rx in OPS if re.search(rx, q)), None)
    if not op:
        return None
    qtok = {t for t in _tokens(question) if t not in STOP}
    best = None
    for t in load_tables(filters):
        col_scores = {c: _col_score(c, qtok) for c in t.numeric}
        col = max(col_scores, key=col_scores.get) if col_scores else None
        vfilters = _value_filters(t, q, qtok)
        group = _group_col(t, q)
        name_score = 0.5 * len(qtok & set(_tokens(f'{t.filename} {t.sheet or ""}')))
        if op == 'count':
            m = re.search(r'\b(?:how\s+many|number\s+of)\s+([a-z_ ]{3,30})', q)
            target = set(_tokens(m.group(1))[:2]) if m else set()
            entity = next((c for c in t.categorical if set(_tokens(c)) & target), None)
            if not entity and not (target & {'row', 'record', 'entry', 'item'}):
                continue
            score = 2 + name_score + len(vfilters)
            cand = (score, t, None, vfilters, group, entity)
        else:
            if not col or col_scores[col] < 1:
                continue
            score = col_scores[col] + name_score + 0.5 * len(vfilters) + (0.5 if group else 0)
            cand = (score, t, col, vfilters, group, None)
        if best is None or cand[0] > best[0]:
            best = cand
    if best is None:
        return None
    _, t, col, vfilters, group, entity = best
    df = t.df
    for c, vals in vfilters.items():
        if c != group:
            df = df[df[c].astype(str).isin(vals)]
    # "Compare North and South" -> group by the column that has several selected values
    if not group:
        multi = [c for c, vals in vfilters.items() if len(vals) > 1]
        if multi and op in ('compare', 'sum', 'mean', 'max', 'min'):
            group = multi[0]
            df = df[df[group].astype(str).isin(vfilters[group])]
    if df.empty:
        return None
    if op == 'compare' and not group:
        return None

    where = ', '.join(f'{c} = {" / ".join(v)}' for c, v in vfilters.items() if c != group or len(v) > 1)
    scope = f' for {where}' if where else ''
    # Rates, percentages and prices cannot be added up meaningfully: they are always averaged.
    is_rate = bool(col and re.search(r'pct|percent|rate|ratio|price|avg|average|achievement', col, re.I))
    agg = 'mean' if op == 'mean' or is_rate else 'sum'
    lines: list[str] = []
    if op == 'count':
        if entity and not vfilters:
            vals = list(dict.fromkeys(df[entity].astype(str)))
            answer = f'There are {len(vals)} distinct {entity} values ({", ".join(vals)}) in {len(df)} rows'
        else:
            answer = f'{len(df)} row{"s" if len(df) != 1 else ""} match{scope}'
    elif group:
        g = df.groupby(group, sort=False)[col].agg(agg)
        label = f'{"average" if agg == "mean" else "total"} {col}'
        if op in ('max', 'min'):
            k = g.idxmax() if op == 'max' else g.idxmin()
            answer = (f'{group} {k} has the {"highest" if op == "max" else "lowest"} {label} '
                      f'({_fmt(g[k])}){scope}')
            lines = [f'{i}: {_fmt(v)}' for i, v in g.items()]
        else:
            lines = [f'{i}: {_fmt(v)}' for i, v in g.items()]
            answer = f'{label[0].upper() + label[1:]} by {group}{scope}: ' + '; '.join(lines)
            if op == 'compare' and len(g) == 2:
                (a, va), (b, vb) = list(g.items())
                answer += f'. The difference ({a} minus {b}) is {_fmt(va - vb)}'
            lines = []
    elif op in ('max', 'min'):
        r = df.loc[df[col].idxmax() if op == 'max' else df[col].idxmin()]
        who = '; '.join(f'{c} = {r[c]}' for c in t.categorical)
        answer = f'The {"highest" if op == "max" else "lowest"} {col}{scope} is {_fmt(r[col])} ({who})'
        df = df[df['row'] == r['row']]
    else:
        val = df[col].mean() if agg == 'mean' else df[col].sum()
        answer = f'The {"average" if agg == "mean" else "total"} {col}{scope} is {_fmt(float(val))} across {len(df)} row{"s" if len(df) != 1 else ""}'
    answer += ' [1].'
    if lines and op in ('max', 'min'):
        answer += ' Per ' + group + ': ' + '; '.join(lines) + '.'

    rows = [int(x) for x in df['row']]
    excerpt_rows = [_row_text(t, r) for _, r in df.head(12).iterrows()]
    if len(df) > 12:
        excerpt_rows.append(f'… {len(df) - 12} more rows')
    computation = {'operation': op, 'column': col, 'aggregation': agg if op != 'count' else 'count',
                   'group_by': group, 'filters': vfilters, 'rows_used': rows}
    source = {'index': 1, 'document_id': t.document_id, 'filename': t.filename, 'file_type': t.file_type,
              'page': None, 'section': None, 'sheet': t.sheet, 'row_start': min(rows), 'row_end': max(rows),
              'rows': rows, 'score': None, 'cited': True, 'excerpt': '\n'.join(excerpt_rows)}
    return {'answer': answer, 'source': source, 'computation': computation,
            'context': '\n'.join(_row_text(t, r) for _, r in df.iterrows())}
