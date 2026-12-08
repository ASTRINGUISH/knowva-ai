"""LangGraph RAG workflow.

    START -> guard --blocked--> END
               |
               v
           structured --computed--> END        (pandas aggregation over CSV/XLSX/JSON tables)
               |
               v
           retrieve --no evidence--> no_evidence -> END
               |
               v
           generate -> validate -> END

The model only ever sees *sanitised* evidence (instruction-like text neutralised). The same sanitised
texts are stored in the state as `evidence` and validation runs against exactly those texts; the original
payload text is kept only for the excerpt shown under a citation.
"""
import re
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from app import llm, structured, vector
from app.embeddings import embed_query
from app.guardrails import (STOPWORDS, check_input, is_label_echo, lexical_support, sanitize_evidence,
                            validate_output)
from app.prompts import REFUSAL, render

FOLLOW_UP = re.compile(r'\b(it|its|that|this|those|these|they|them|he|she|him|her|there|same|above|previous|more)\b', re.I)


class State(TypedDict, total=False):
    question: str
    history: list
    config: dict          # top_k, min_relevance, prompt_version, filters, max_question_chars
    trace: Any            # observability.Trace
    retrieval_query: str
    passages: list
    evidence: list        # sanitised passage texts exactly as sent to the model
    sources: list
    mode: str             # rag | structured
    computation: dict
    raw_answer: str
    answer: str
    status: str
    guard_events: list


def guard(s: State):
    with s['trace'].span('guard'):
        r = check_input(s['question'], s['config'].get('max_question_chars', 2000))
    if r.allowed:
        return {'status': 'ok', 'guard_events': []}
    return {'status': 'blocked', 'answer': r.message, 'sources': [],
            'guard_events': [('input', r.rule, s['question'][:200])]}


def after_guard(s: State):
    return 'structured' if s['status'] != 'blocked' else END


def structured_node(s: State):
    """Aggregation questions over spreadsheets are computed with pandas instead of asking the LLM."""
    if not s['config'].get('structured_enabled', True):
        return {'mode': 'rag'}
    with s['trace'].span('structured'):
        try:
            r = structured.analyse(s['question'], s['config'].get('filters'))
        except Exception as exc:  # never break chat because of a malformed table
            s['trace'].set(structured_error=f'{type(exc).__name__}: {exc}')
            r = None
    if not r:
        return {'mode': 'rag'}
    s['trace'].set(structured=r['computation'])
    src = r['source']
    passage = {'score': None, 'payload': {'filename': src['filename'], 'document_id': src['document_id'],
                                          'text': r['context']}}
    return {'mode': 'structured', 'answer': r['answer'], 'status': 'answered', 'sources': [src],
            'passages': [passage], 'evidence': [r['context']], 'computation': r['computation']}


def after_structured(s: State):
    return END if s.get('mode') == 'structured' else 'retrieve'


def _stem(w: str) -> str:
    return w[:-1] if len(w) > 3 and w.endswith('s') and not w.endswith('ss') else w


def keyword_overlap(query: str, payload: dict) -> float:
    """Share of the query's content words found in the chunk text, file name and section (light stemming)."""
    words = {_stem(w) for w in re.findall(r'[a-z0-9]+', query.lower()) if w not in STOPWORDS and len(w) > 1}
    if not words:
        return 0.0
    hay = ' '.join(str(payload.get(k) or '') for k in ('text', 'filename', 'section', 'sheet')).lower()
    have = {_stem(w) for w in re.findall(r'[a-z0-9]+', hay)}
    return len(words & have) / len(words)


def retrieve(s: State):
    cfg = s['config']
    q = s['question']
    prior = [m['content'] for m in s.get('history', []) if m['role'] == 'user']
    # Short / pronoun-based follow-ups ("what about it?") are expanded with the previous question.
    if prior and (len(q.split()) <= 6 or FOLLOW_UP.search(q)):
        q = prior[-1] + '\nFollow-up: ' + q
    top_k = cfg['top_k']
    with s['trace'].span('retrieval'):
        # Hybrid re-ranking: fetch a wider candidate pool by vector similarity, gate on the dense score,
        # then order by dense score + keyword overlap so exact terms ("notice period", "South") rank first.
        hits = vector.search(embed_query(q), limit=max(top_k * 3, 15), filters=cfg.get('filters'))
        w = cfg.get('keyword_weight', 0.15)
        for h in hits:
            h['keyword'] = round(keyword_overlap(s['question'] + ' ' + q, h['payload']), 4)
            h['rank_score'] = h['score'] + w * h['keyword']
    passages = sorted((h for h in hits if h['score'] >= cfg['min_relevance']),
                      key=lambda h: -h['rank_score'])[:top_k]
    s['trace'].set(retrieved=len(hits), kept=len(passages),
                   top_score=round(max(h['score'] for h in hits), 4) if hits else None)
    return {'passages': passages, 'retrieval_query': q, 'mode': 'rag'}


def route(s: State):
    return 'generate' if s['passages'] else 'no_evidence'


def no_evidence(s: State):
    return {'answer': REFUSAL, 'status': 'refused', 'sources': [],
            'guard_events': s.get('guard_events', []) + [('output', 'no_relevant_evidence',
                                                           f"no chunk >= {s['config']['min_relevance']}")]}


def _label(p: dict) -> str:
    bits = [p.get('filename', 'Document')]
    if p.get('page'):
        bits.append(f"page {p['page']}")
    if p.get('section'):
        bits.append(f"section \"{p['section']}\"")
    if p.get('sheet'):
        bits.append(f"sheet \"{p['sheet']}\"")
    if p.get('row_start'):
        bits.append(f"rows {p['row_start']}-{p['row_end']}")
    return ', '.join(bits)


def generate(s: State):
    events = list(s.get('guard_events', []))
    clean_passages = []
    for h in s['passages']:
        text, found = sanitize_evidence(h['payload'].get('text', ''))
        if found:
            events.append(('evidence', 'embedded_instruction_neutralised',
                           f"{h['payload'].get('filename')}: {found[0]}"))
        clean_passages.append(text)
    evidence = '\n\n'.join(f'[{i + 1}] {_label(h["payload"])}\n{t}' for i, (h, t) in enumerate(zip(s['passages'], clean_passages)))
    history = '\n'.join(f"{m['role']}: {m['content'][:500]}" for m in s.get('history', [])[-8:])
    system, user = render(s['config']['prompt_version'], s['question'], evidence, history)
    with s['trace'].span('generation'):
        raw = llm.generate(system, user, temperature=s['config'].get('llm_temperature'),
                           max_tokens=s['config'].get('llm_max_tokens'))
        # Small models sometimes reply with only the passage label ("Handbook.pdf, page 3 [3]").
        # Ask once more, explicitly, for the fact itself; the retry is recorded in the trace.
        if all(is_label_echo(line) for line in raw.splitlines() if line.strip()) and raw.strip():
            events.append(('output', 'label_only_answer_regenerated', raw[:120]))
            raw = llm.generate(system, user + '\n\nYour previous reply only named a source. Answer the QUESTION '
                               'itself in one or two complete sentences using the passage text, with [n] citations.',
                               temperature=s['config'].get('llm_temperature'),
                               max_tokens=s['config'].get('llm_max_tokens'))
            s['trace'].set(regenerated=True)
    s['trace'].set(raw_answer=raw[:300])
    return {'raw_answer': raw, 'guard_events': events, 'evidence': clean_passages}


def best_excerpt(text: str, answer: str, width: int = 360) -> str:
    sents = [x.strip() for x in re.split(r'(?<=[.!?])\s+|\n+', text) if x.strip()]
    if not sents:
        return text[:width]
    scored = max(range(len(sents)), key=lambda i: lexical_support(sents[i], answer) * min(len(sents[i]), 200))
    out = sents[scored]
    j = scored + 1
    while j < len(sents) and len(out) + len(sents[j]) < width:
        out += ' ' + sents[j]
        j += 1
    return out[:width] + ('…' if len(out) > width else '')


def validate(s: State):
    # Validate against the sanitised evidence the model actually received (not the raw payload text).
    passages = s.get('evidence') or [sanitize_evidence(h['payload'].get('text', ''))[0] for h in s['passages']]
    with s['trace'].span('validation'):
        chk = validate_output(s['raw_answer'], passages, REFUSAL)
    events = list(s.get('guard_events', [])) + [('output', r, d) for r, d in chk.events]
    sources = []
    if chk.status == 'answered':
        for i, h in enumerate(s['passages'], start=1):
            p = h['payload']
            sources.append({'index': i, 'document_id': p.get('document_id'), 'filename': p.get('filename'),
                            'file_type': p.get('file_type'), 'page': p.get('page'), 'section': p.get('section'),
                            'sheet': p.get('sheet'), 'row_start': p.get('row_start'), 'row_end': p.get('row_end'),
                            'score': round(h['score'], 4), 'keyword': h.get('keyword'),
                            'cited': i in chk.cited_indices,
                            'excerpt': best_excerpt(p.get('text', ''), chk.answer)})
    s['trace'].set(grounding_support=round(chk.support, 3))
    return {'answer': chk.answer, 'status': chk.status, 'sources': sources, 'guard_events': events}


def make_graph():
    g = StateGraph(State)
    for name, fn in [('guard', guard), ('structured', structured_node), ('retrieve', retrieve), ('no_evidence', no_evidence),
                     ('generate', generate), ('validate', validate)]:
        g.add_node(name, fn)
    g.add_edge(START, 'guard')
    g.add_conditional_edges('guard', after_guard, {'structured': 'structured', END: END})
    g.add_conditional_edges('structured', after_structured, {'retrieve': 'retrieve', END: END})
    g.add_conditional_edges('retrieve', route, {'generate': 'generate', 'no_evidence': 'no_evidence'})
    g.add_edge('generate', 'validate')
    g.add_edge('validate', END)
    g.add_edge('no_evidence', END)
    return g.compile()


graph = make_graph()
