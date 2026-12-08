"""Unit tests: prompts, runtime settings, evaluation scoring, observability, mock LLM."""
import pytest

from app import evaluation, llm, runtime_settings
from app.observability import Trace, read_traces
from app.prompts import PROMPTS, render


def test_prompt_versions_render():
    assert {'v1', 'v2', 'v3', 'v4'} <= set(PROMPTS)
    for v in PROMPTS:
        system, user = render(v, 'Q?', '[1] doc\ntext', '')
        assert 'Q?' in user and '<<<EVIDENCE' in user and system


def test_runtime_settings_validation_and_persistence():
    runtime_settings.reset()
    assert runtime_settings.update({'top_k': 7})['top_k'] == 7
    assert runtime_settings.get('top_k') == 7
    with pytest.raises(ValueError):
        runtime_settings.update({'top_k': 99})
    with pytest.raises(ValueError):
        runtime_settings.update({'prompt_version': 'v999'})
    with pytest.raises(ValueError):
        runtime_settings.update({'nope': 1})
    runtime_settings.reset()
    assert runtime_settings.get('top_k') == runtime_settings.defaults()['top_k']


def test_mock_llm_extracts_with_citation():
    _, user = render('v2', 'How many days of annual leave?',
                     '[1] Handbook, page 2\nEmployees receive 24 days of annual leave. Other text.', '')
    out = llm.generate('sys', user)
    assert '24 days' in out and out.endswith('[1]')
    _, user = render('v2', 'Who won the world cup?', '', '')
    assert llm.generate('sys', user) == 'INSUFFICIENT_EVIDENCE'


def test_trace_writes_jsonl():
    t = Trace('unit', foo='bar')
    with t.span('step'):
        pass
    ev = t.finish('ok')
    assert ev['request_id'] and 'step' in ev['spans_ms']
    assert any(x.get('request_id') == t.request_id for x in read_traces(50, 'unit'))


def test_eval_scoring_answerable():
    item = {'id': 'x', 'question': 'How many days of annual leave?', 'answerable': True, 'key_facts': ['24'],
            'expected_sources': ['Employee_Handbook.pdf'], 'expected_answer': '24 days'}
    resp = {'answer': 'Employees receive 24 days of paid annual leave [1].', 'status': 'answered',
            'contexts': ['Every full-time employee receives 24 days of paid annual leave per calendar year.'],
            'sources': [{'filename': 'Employee_Handbook.pdf', 'cited': True}],
            'retrieved': [{'filename': 'Employee_Handbook.pdf', 'score': .8}],
            'timings_ms': {'total': 10, 'retrieval': 2, 'generation': 7}, 'retrieved_chunks': 1, 'request_id': 'r'}
    s = evaluation.score_item(item, resp)
    assert s['retrieval_hit'] == 1.0 and s['mrr'] == 1.0 and s['answer_correctness'] == 1.0
    assert s['citation_coverage'] == 1.0 and s['citation_precision'] == 1.0 and s['faithfulness'] == 1.0
    assert s['refusal_correct'] and 0 < s['answer_relevance'] <= 1


def test_eval_scoring_unanswerable_and_summary():
    item = {'id': 'u', 'question': 'Who won?', 'answerable': False, 'key_facts': [], 'expected_sources': []}
    resp = {'answer': 'refused', 'status': 'refused', 'contexts': [], 'sources': [], 'retrieved': [],
            'timings_ms': {'total': 5}, 'retrieved_chunks': 0, 'request_id': 'r'}
    s = evaluation.score_item(item, resp)
    assert s['refusal_correct']
    summ = evaluation.summarise([s])
    assert summ['refusal_accuracy'] == 1.0 and summ['unanswerable_refusal_rate'] == 1.0


def test_dataset_has_enough_questions():
    items = evaluation.load_dataset()
    assert len(items) >= 10 and any(not i['answerable'] for i in items)
    assert all(i['expected_sources'] for i in items if i['answerable'])


def test_citation_after_full_stop_counts():
    """Regression: '... year. [1]' must count as a cited sentence (citation_coverage was 3% before the fix)."""
    assert evaluation.sentences('Employees get 24 days. [1] Leave accrues monthly. [1][2]') == \
        ['Employees get 24 days [1].', 'Leave accrues monthly [1][2].']


def test_trace_content_can_be_redacted(monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings(), 'trace_content', False)
    t = Trace('chat', question='What is the secret salary of Bob?')
    t.set(raw_answer='Bob earns a lot [1].')
    t.finish('answered')
    ev = next(x for x in read_traces(50) if x.get('request_id') == t.request_id)
    assert ev['question']['chars'] == len('What is the secret salary of Bob?') and 'Bob' not in str(ev['question'])
    assert 'raw_answer' in ev and 'earns' not in str(ev['raw_answer'])
    assert ev['total_ms'] >= 0 and ev['kind'] == 'chat'
