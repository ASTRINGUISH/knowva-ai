"""High-level RAG entry point: runs the LangGraph workflow, persists history, records metrics/traces."""
import logging

from app import db, llm, memory, runtime_settings
from app.config import settings
from app.graph import graph
from app.observability import Trace

log = logging.getLogger('knowva.rag')


def answer_question(question: str, conversation_id: str | None = None, filters: dict | None = None,
                    overrides: dict | None = None, persist: bool = True, kind: str = 'chat',
                    history: list | None = None) -> dict:
    """`history` (list of {role, content}) is used by the evaluation harness for follow-up questions."""
    cfg = runtime_settings.get_all()
    cfg.update({k: v for k, v in (overrides or {}).items() if v is not None})
    cfg['filters'] = filters or None
    cfg['max_question_chars'] = settings().max_question_chars
    trace = Trace(kind, model=llm.model_name(), prompt_version=cfg['prompt_version'], top_k=cfg['top_k'],
                  question=question[:200])

    hist = list(history or [])
    if persist and conversation_id:
        hist = memory.history(conversation_id, cfg['memory_turns'])
    status = 'error'
    try:
        result = graph.invoke({'question': question, 'history': hist, 'config': cfg, 'trace': trace})
        status = result.get('status', 'answered')
    except llm.LLMError as exc:
        trace.error = str(exc)
        _record(trace, status, cfg, 0, str(exc))
        raise
    except Exception as exc:
        trace.error = f'{type(exc).__name__}: {exc}'
        _record(trace, status, cfg, 0, trace.error)
        raise

    for stage, rule, detail in result.get('guard_events', []):
        db.record_guardrail(stage, rule, detail, trace.request_id)
    trace.set(mode=result.get('mode'), guardrail_events=[r for _, r, _ in result.get('guard_events', [])],
              cited=sum(1 for x in result.get('sources', []) if x.get('cited')))
    passages = result.get('passages', [])
    _record(trace, status, cfg, len(passages), None)

    response = {'request_id': trace.request_id, 'answer': result['answer'], 'status': status,
                'sources': result.get('sources', []), 'model': llm.model_name(),
                'prompt_version': cfg['prompt_version'], 'top_k': cfg['top_k'],
                'mode': result.get('mode'), 'computation': result.get('computation'),
                'retrieved_chunks': len(passages), 'timings_ms': {**trace.spans, 'total': trace.total_ms},
                'guardrail_events': [{'stage': s, 'rule': r, 'detail': d} for s, r, d in result.get('guard_events', [])],
                'contexts': [p['payload'].get('text', '') for p in passages],
                'retrieved': [{'filename': p['payload'].get('filename'), 'document_id': p['payload'].get('document_id'),
                               'score': round(p['score'], 4) if p.get('score') is not None else None}
                              for p in passages]}
    if persist:
        cid = memory.ensure_conversation(conversation_id, question)
        memory.save_turn(cid, question, response['answer'], response['sources'], status, trace.request_id)
        response['conversation_id'] = cid
    return response


def _record(trace: Trace, status: str, cfg: dict, chunks: int, error: str | None):
    ev = trace.finish(status)
    try:
        db.execute('INSERT OR REPLACE INTO request_metrics(request_id,kind,created_at,status,total_ms,retrieval_ms,'
                   'generation_ms,guard_ms,chunk_count,top_score,model,prompt_version,error) '
                   'VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',
                   (trace.request_id, trace.kind, db.now(), status, ev['total_ms'], trace.spans.get('retrieval'),
                    trace.spans.get('generation'), trace.spans.get('guard'), chunks, trace.attrs.get('top_score'),
                    llm.model_name(), cfg['prompt_version'], error))
    except Exception:
        log.exception('Failed to record metrics')
