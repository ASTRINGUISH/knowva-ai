"""Local automated evaluation harness for KNOWVA AI.

Ragas was evaluated but not used: its metrics need an LLM judge, and running a 3B local model as
judge was slow and unreliable on CPU (see docs/EVALUATION.md). Instead this harness computes
transparent, reproducible metrics locally:

  retrieval_hit_rate   expected source document appears in the retrieved (kept) chunks
  mrr                  reciprocal rank of the first chunk from an expected source
  context_relevance    mean cosine similarity (bge-small) between the question and retrieved chunks
  context_recall       share of the item's key facts present in the retrieved context
  answer_relevance     cosine similarity between question and answer embeddings
  answer_correctness   share of key facts present in the answer
  citation_coverage    share of answer sentences that carry a valid [n] citation
  citation_precision   share of cited sources that are expected source documents
  faithfulness         share of answer sentences whose content tokens are >=60% found in the context
  citation_support     share of cited sentences whose *own* cited passage(s) contain all their numbers and
                       >=50% of their content words (per-citation check, same rule as the output guardrail)
  refusal_accuracy     answerable questions answered, unanswerable questions refused
  latency_ms           end-to-end latency per question; p95 uses the nearest-rank method (see percentile)

Metric families (none of them is an LLM judge, so none guarantees semantic correctness):
  lexical   : answer_correctness, context_recall (key-fact string match), faithfulness, citation_support
  embedding : context_relevance, answer_relevance (bge-small cosine similarity)
  rank/label: retrieval_hit, mrr, citation_precision, citation_coverage, refusal_accuracy
"""
import json
import logging
import re
import statistics
import threading
import uuid
from pathlib import Path

from app import db, llm
from app.config import ROOT
from app.embeddings import cosine, embed_documents, embed_query
from app.guardrails import claim_support, lexical_support
from app.observability import write_event

log = logging.getLogger('knowva.eval')
DATASET_PATH = ROOT / 'evaluation' / 'dataset.json'
DATASETS = {'main': DATASET_PATH, 'heldout': ROOT / 'evaluation' / 'heldout_dataset.json'}
_running = threading.Lock()


def load_dataset(path: Path | str = DATASET_PATH) -> list[dict]:
    if isinstance(path, str):
        if path not in DATASETS:
            raise ValueError(f'Unknown dataset {path}. Available: {", ".join(DATASETS)}')
        path = DATASETS[path]
    return json.loads(path.read_text(encoding='utf-8'))['items']


def percentile(values: list[float], q: float) -> float | None:
    """Nearest-rank percentile: the smallest observed value with at least q*100 % of values <= it
    (rank = ceil(q * n), 1-based). Always returns a real observation, never an interpolated one.
    Example: 18 latencies -> p95 is the 18th (largest) value because ceil(0.95 * 18) = 18."""
    import math
    if not values:
        return None
    if not 0 < q <= 1:
        raise ValueError('q must be in (0, 1]')
    vals = sorted(values)
    return vals[max(1, math.ceil(q * len(vals))) - 1]


def _norm(s: str) -> str:
    s = s.lower().replace(',', '')
    return re.sub(r'\s+', ' ', s)


def fact_recall(facts: list[str], text: str) -> float:
    if not facts:
        return 1.0
    t = _norm(text)
    return sum(1 for f in facts if _norm(f) in t) / len(facts)


def sentences(text: str) -> list[str]:
    # Models often write "fact. [1]" - move trailing citations before the full stop so they stay
    # attached to the sentence they support.
    text = re.sub(r'([.!?])\s*((?:\[\d+\]\s*)+)', lambda m: ' ' + m.group(2).replace(' ', '') + m.group(1) + ' ', text)
    return [s.strip() for s in re.split(r'(?<=[.!?])\s+|\n+', text) if len(s.strip()) > 3]


def score_item(item: dict, resp: dict) -> dict:
    answer, contexts, sources = resp['answer'], resp.get('contexts', []), resp.get('sources', [])
    refused = resp['status'] in ('refused', 'blocked')
    # Contexts exist even when the answer was refused; use them for retrieval metrics.
    ctx_text = '\n'.join(contexts)
    out = {'id': item['id'], 'question': item['question'], 'answerable': item['answerable'],
           'status': resp['status'], 'answer': answer, 'expected_answer': item.get('expected_answer', ''),
           'latency_ms': resp['timings_ms'].get('total'), 'retrieval_ms': resp['timings_ms'].get('retrieval'),
           'generation_ms': resp['timings_ms'].get('generation'), 'retrieved_chunks': resp['retrieved_chunks'],
           'request_id': resp['request_id']}
    out['refusal_correct'] = (refused == (not item['answerable']))
    if not item['answerable']:
        return out

    exp = set(item.get('expected_sources', []))
    ranked = [r['filename'] for r in resp.get('retrieved', [])]
    hit_rank = next((i + 1 for i, f in enumerate(ranked) if f in exp), None)
    out['retrieval_hit'] = 1.0 if hit_rank else 0.0
    out['mrr'] = 1.0 / hit_rank if hit_rank else 0.0
    qv = embed_query(item['question'])
    if contexts:
        cvs = embed_documents(contexts)
        out['context_relevance'] = round(statistics.mean(cosine(qv, c) for c in cvs), 4)
    else:
        out['context_relevance'] = 0.0
    out['context_recall'] = round(fact_recall(item.get('key_facts', []), ctx_text), 4)

    if refused:
        out.update(answer_relevance=0.0, answer_correctness=0.0, citation_coverage=0.0,
                   citation_precision=0.0, citation_support=0.0, faithfulness=0.0)
        return out
    av = embed_documents([answer])[0]
    out['answer_relevance'] = round(cosine(qv, av), 4)
    out['answer_correctness'] = round(fact_recall(item.get('key_facts', []), answer), 4)
    sents = sentences(re.sub(r'^\s*[-*•]\s*', '', answer, flags=re.M))
    n = len(contexts)
    cited_sents = [s for s in sents if any(1 <= int(c) <= n for c in re.findall(r'\[(\d+)\]', s))]
    out['citation_coverage'] = round(len(cited_sents) / len(sents), 4) if sents else 0.0
    cited_files = [s['filename'] for s in sources if s.get('cited')]
    out['citation_precision'] = round(sum(1 for f in cited_files if f in exp) / len(cited_files), 4) if cited_files else 0.0
    supported = [s for s in sents if lexical_support(s, ctx_text) >= 0.6]
    out['faithfulness'] = round(len(supported) / len(sents), 4) if sents else 0.0
    checked = []
    for s in cited_sents:
        idx = [int(c) for c in re.findall(r'\[(\d+)\]', s) if 1 <= int(c) <= n]
        checked.append(claim_support(s, '\n'.join(contexts[i - 1] for i in idx)) >= 0.5)
    out['citation_support'] = round(sum(checked) / len(checked), 4) if checked else 0.0
    if resp.get('mode'):
        out['mode'] = resp['mode']
    if resp.get('mode') == 'structured':
        # A computed aggregate (e.g. a total of 536) never appears verbatim in the source rows, so the
        # lexical faithfulness / citation-support proxies cannot judge it. They are reported as not
        # applicable (None) and excluded from averages; correctness is still scored on the key facts and
        # the pandas computations themselves are covered by deterministic tests.
        out['faithfulness'] = None
        out['citation_support'] = None
    return out


METRICS = ['retrieval_hit', 'mrr', 'context_relevance', 'context_recall', 'answer_relevance',
           'answer_correctness', 'citation_coverage', 'citation_precision', 'citation_support', 'faithfulness']


def summarise(results: list[dict]) -> dict:
    ans = [r for r in results if r['answerable']]
    summary = {'questions': len(results), 'answerable': len(ans), 'unanswerable': len(results) - len(ans)}
    for m in METRICS:
        vals = [r[m] for r in ans if r.get(m) is not None]
        summary[m if m != 'retrieval_hit' else 'retrieval_hit_rate'] = round(statistics.mean(vals), 4) if vals else None
    summary['refusal_accuracy'] = round(statistics.mean(1.0 if r['refusal_correct'] else 0.0 for r in results), 4)
    unans = [r for r in results if not r['answerable']]
    summary['unanswerable_refusal_rate'] = round(statistics.mean(1.0 if r['refusal_correct'] else 0.0 for r in unans), 4) if unans else None
    lats = [r['latency_ms'] for r in results if r.get('latency_ms') is not None]
    summary['latency_ms_mean'] = round(statistics.mean(lats), 1) if lats else None
    summary['latency_ms_p95'] = round(percentile(lats, 0.95), 1) if lats else None
    summary['structured_answers'] = sum(1 for r in results if r.get('mode') == 'structured')
    summary['percentile_method'] = 'nearest-rank'
    gens = [r['generation_ms'] for r in results if r.get('generation_ms')]
    summary['generation_ms_mean'] = round(statistics.mean(gens), 1) if gens else None
    rets = [r['retrieval_ms'] for r in results if r.get('retrieval_ms')]
    summary['retrieval_ms_mean'] = round(statistics.mean(rets), 1) if rets else None
    return summary


def create_run(prompt_version: str, top_k: int, label: str | None = None, dataset: str = 'main') -> str:
    from app.config import settings
    if dataset not in DATASETS:
        raise ValueError(f'Unknown dataset {dataset}')
    run_id = uuid.uuid4().hex[:12]
    db.execute('INSERT INTO eval_runs(id,created_at,status,prompt_version,top_k,model,llm_provider,label,dataset) '
               'VALUES (?,?,?,?,?,?,?,?,?)', (run_id, db.now(), 'queued', prompt_version, top_k, llm.model_name(),
                                              settings().llm_provider, label, dataset))
    return run_id


def execute_run(run_id: str, limit: int | None = None):
    from app.rag import answer_question
    run = db.one('SELECT * FROM eval_runs WHERE id=?', (run_id,))
    items = load_dataset(run.get('dataset') or 'main')
    items = items[:limit] if limit else items
    db.execute("UPDATE eval_runs SET status='running' WHERE id=?", (run_id,))
    results = []
    try:
        for item in items:
            # Follow-up items carry the previous turn so history-dependent questions can be evaluated.
            history = []
            for turn in item.get('history', []):
                history += [{'role': 'user', 'content': turn['question']},
                            {'role': 'assistant', 'content': turn['answer']}]
            resp = answer_question(item['question'], persist=False, kind='eval', history=history,
                                   overrides={'prompt_version': run['prompt_version'], 'top_k': run['top_k']})
            results.append(score_item(item, resp))
            db.execute('UPDATE eval_runs SET results=? WHERE id=?', (json.dumps(results), run_id))
        summary = summarise(results)
        db.execute("UPDATE eval_runs SET status='completed', finished_at=?, summary=?, results=? WHERE id=?",
                   (db.now(), json.dumps(summary), json.dumps(results), run_id))
        write_event({'kind': 'eval_run', 'status': 'ok', 'run_id': run_id, 'dataset': run.get('dataset'),
                     'prompt_version': run['prompt_version'],
                     'model': run['model'], **summary})
        return summary
    except Exception as exc:
        log.exception('Evaluation run failed')
        db.execute("UPDATE eval_runs SET status='failed', finished_at=?, error=?, results=? WHERE id=?",
                   (db.now(), f'{type(exc).__name__}: {exc}', json.dumps(results), run_id))
        write_event({'kind': 'eval_run', 'status': 'error', 'run_id': run_id, 'error': str(exc)})
        raise


def run_in_background(run_ids: list[str], limit: int | None = None):
    def worker():
        with _running:
            for rid in run_ids:
                try:
                    execute_run(rid, limit)
                except Exception:
                    pass
    threading.Thread(target=worker, daemon=True, name='knowva-eval').start()


def is_running() -> bool:
    return _running.locked()


def get_run(run_id: str) -> dict | None:
    r = db.one('SELECT * FROM eval_runs WHERE id=?', (run_id,))
    if r:
        r['summary'] = json.loads(r['summary']) if r['summary'] else None
        r['results'] = json.loads(r['results']) if r['results'] else []
    return r


def list_runs(limit: int = 50) -> list[dict]:
    rs = db.rows('SELECT id,created_at,finished_at,status,prompt_version,top_k,model,llm_provider,label,dataset,summary,error '
                 'FROM eval_runs ORDER BY created_at DESC LIMIT ?', (limit,))
    for r in rs:
        r['summary'] = json.loads(r['summary']) if r['summary'] else None
    return rs
