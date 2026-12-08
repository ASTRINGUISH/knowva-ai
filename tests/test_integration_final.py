"""Integration tests for the final QA pass (FastAPI TestClient, MOCK LLM, real embeddings/Qdrant/SQLite):
structured-data aggregation, hybrid retrieval ranking, upload security, held-out dataset, consistency repair."""
from pathlib import Path

import pytest

from tests.conftest import wait_indexed


def _chat(client, q, **kw):
    r = client.post('/api/chat', json={'question': q, **kw})
    assert r.status_code == 200, r.text
    return r.json()


# ------------------------------------------------------------- structured data (pandas)
def test_sum_with_filter_cites_csv_rows(client, indexed):
    b = _chat(client, 'What was the total revenue of the West region across all quarters of 2025?')
    assert b['mode'] == 'structured' and b['status'] == 'answered'
    assert '536' in b['answer'] and '[1]' in b['answer']
    src = b['sources'][0]
    assert src['filename'] == 'Quarterly_Sales_2025.csv' and src['rows'] == [14, 15, 16, 17] and src['cited']
    assert 'Row 14' in src['excerpt'] and b['computation']['aggregation'] == 'sum'


def test_group_max_on_csv(client, indexed):
    b = _chat(client, 'Which region had the highest total revenue?')
    assert b['mode'] == 'structured' and 'South' in b['answer'] and '589' in b['answer']
    assert b['computation']['group_by'] == 'Region'


def test_grouped_average_when_question_starts_with_what(client, indexed):
    """Regression: 'What is the average X by Region?' returned one overall average (98.08)."""
    b = _chat(client, 'What is the average Target_Achievement_pct by Region?')
    assert b['mode'] == 'structured' and b['computation']['group_by'] == 'Region'
    assert b['computation']['aggregation'] == 'mean'
    for region, avg in (('North', '99.05'), ('South', '113.28'), ('East', '76.92'), ('West', '103.05')):
        assert f'{region}: {avg}' in b['answer'], (region, b['answer'])
    assert '98.08' not in b['answer']
    per = _chat(client, 'What is the total units sold per quarter?')
    assert per['mode'] == 'structured' and per['computation']['group_by'] == 'Quarter'


def test_average_and_rate_columns_on_xlsx_sheet(client, indexed):
    b = _chat(client, 'Which department has the highest average attrition?')
    assert b['mode'] == 'structured' and 'Sales' in b['answer'] and '17.25' in b['answer']
    assert b['sources'][0]['sheet'] == 'Headcount' and b['sources'][0]['filename'] == 'Regional_Performance_FY2025.xlsx'


def test_count_min_and_compare(client, indexed):
    c = _chat(client, 'How many departments are there?')
    assert c['mode'] == 'structured' and '5 distinct Department' in c['answer']
    m = _chat(client, 'What is the lowest monthly price?')
    assert m['mode'] == 'structured' and '99' in m['answer'] and m['sources'][0]['filename'] == 'Product_Catalog.json'
    cmp_ = _chat(client, 'Compare North and South revenue')
    assert cmp_['mode'] == 'structured' and '515' in cmp_['answer'] and '589' in cmp_['answer'] and '-74' in cmp_['answer']
    h = _chat(client, 'What is the total headcount in Bengaluru?')
    assert '434' in h['answer'] and h['sources'][0]['rows'] == [2, 6]


def test_lookup_questions_still_use_rag(client, indexed):
    for q in ('How many days of paid annual leave does a full-time employee get?',
              'What is the monthly price of Nimbus Enterprise?'):
        assert _chat(client, q)['mode'] == 'rag'


def test_structured_can_be_disabled(client, indexed):
    client.put('/api/settings', json={'values': {'structured_enabled': False}})
    try:
        assert _chat(client, 'Which region had the highest total revenue?')['mode'] == 'rag'
    finally:
        client.put('/api/settings', json={'values': {'structured_enabled': True}})


def test_structured_respects_document_filter(client, indexed):
    docs = client.get('/api/documents').json()['documents']
    pdf = next(d['id'] for d in docs if d['filename'] == 'Employee_Handbook.pdf')
    b = _chat(client, 'Which region had the highest total revenue?', document_ids=[pdf])
    assert b['mode'] == 'rag'


# ------------------------------------------------------------- retrieval ranking + citations
def test_q04_notice_period_ranked_and_cited_from_handbook(client, indexed):
    b = _chat(client, 'What is the notice period after confirmation?')
    assert b['status'] == 'answered' and '60 days' in b['answer']
    assert b['retrieved'][0]['filename'] == 'Employee_Handbook.pdf'
    cited = [s for s in b['sources'] if s['cited']]
    assert cited and all(s['filename'] == 'Employee_Handbook.pdf' for s in cited) and cited[0]['page'] == 3


def test_every_cited_source_supports_its_sentence(client, indexed):
    from app.guardrails import claim_support, split_claims
    import re
    b = _chat(client, 'Within how many hours must a security incident be reported?')
    assert b['status'] == 'answered'
    for _, sent in split_claims(b['answer']):
        for n in re.findall(r'\[(\d+)\]', sent):
            assert claim_support(sent, b['contexts'][int(n) - 1]) >= 0.5


# ------------------------------------------------------------- upload security
def test_upload_security_rejections(client):
    files = [('files', ('../../evil.txt', b'hello path traversal', 'text/plain')),
             ('files', ('invoice.exe.pdf', b'%PDF-1.4 x', 'application/pdf')),
             ('files', ('payload.txt', b'MZ\x90\x00\x03binary', 'text/plain')),
             ('files', ('script.ps1', b'Write-Host hi', 'text/plain')),
             ('files', ('CON.md', b'# hi', 'text/markdown')),
             ('files', ('sheet.xlsx', b'not a zip', 'application/octet-stream'))]
    res = client.post('/api/documents/upload', files=files).json()['results']
    first = res[0]
    assert first['status'] == 'queued' and first['filename'] == 'evil.txt'  # directory part stripped
    assert [r['status'] for r in res[1:]] == ['rejected'] * 5
    doc = client.get(f"/api/documents/{first['document_id']}").json()
    wait_indexed(client)
    client.delete(f"/api/documents/{first['document_id']}")
    assert doc['filename'] == 'evil.txt'


def test_oversized_upload_rejected(client, monkeypatch):
    from app import config
    monkeypatch.setattr(config.settings(), 'max_upload_bytes', 1024)
    r = client.post('/api/documents/upload', files=[('files', ('big.txt', b'a' * 2048, 'text/plain'))]).json()
    assert r['results'][0]['status'] == 'rejected' and 'limit' in r['results'][0]['error']


def test_category_is_sanitised(client):
    r = client.post('/api/documents/upload', data={'category': '../../<script>'},
                    files=[('files', ('cat_test.txt', b'Category sanitising test document.', 'text/plain'))]).json()
    doc_id = r['results'][0]['document_id']
    wait_indexed(client)
    d = client.get(f'/api/documents/{doc_id}').json()
    assert d['category'] == 'script' and '/' not in d['category']
    client.delete(f'/api/documents/{doc_id}')


# ------------------------------------------------------------- evaluation datasets
def test_heldout_dataset_api_and_structure(client):
    main = client.get('/api/evaluation/dataset').json()
    held = client.get('/api/evaluation/dataset?name=heldout').json()
    assert main['name'] == 'main' and held['name'] == 'heldout' and len(held['items']) >= 10
    assert not {i['question'] for i in main['items']} & {i['question'] for i in held['items']}
    cats = {i.get('category', '') for i in held['items']}
    assert any(c.startswith('follow-up') for c in cats) and sum(not i['answerable'] for i in held['items']) >= 3
    assert {'pdf', 'docx', 'markdown', 'txt', 'csv', 'xlsx', 'json'} <= {c.split('-')[0] for c in cats}
    assert client.get('/api/evaluation/dataset?name=bogus').status_code == 422


def test_heldout_run_with_followups(client, indexed):
    r = client.post('/api/evaluation/run', json={'dataset': 'heldout', 'limit': 21}).json()
    assert r['dataset'] == 'heldout'
    import time
    for _ in range(600):
        run = client.get(f"/api/evaluation/runs/{r['run_id']}").json()
        if run['status'] in ('completed', 'failed'):
            break
        time.sleep(0.5)
    assert run['status'] == 'completed', run.get('error')
    assert run['dataset'] == 'heldout' and run['summary']['questions'] == 21
    assert run['summary']['percentile_method'] == 'nearest-rank' and 'citation_support' in run['summary']
    latest = client.get('/api/evaluation/results?dataset=heldout').json()['run']
    assert latest['id'] == r['run_id']


# ------------------------------------------------------------- SQLite / Qdrant consistency
def test_missing_vectors_are_rebuilt_on_startup(client, indexed):
    from app import vector
    from app.main import repair_vector_store
    docs = client.get('/api/documents').json()['documents']
    txt = next(d for d in docs if d['filename'] == 'IT_Helpdesk_FAQ.txt')
    vector.delete_document(txt['id'])                      # simulate a lost / partial vector store
    assert vector.count(txt['id']) == 0
    assert repair_vector_store() == ['IT_Helpdesk_FAQ.txt']  # the same function runs at start-up
    wait_indexed(client)
    assert vector.count(txt['id']) == txt['chunk_count']
    assert repair_vector_store() == []


def test_ui_paths_do_not_expose_home_folder(client):
    """Trace file and vector-store paths are shown relative to the project (or as a bare name)."""
    from app.main import display_path, PROJECT_ROOT
    assert display_path(PROJECT_ROOT / 'logs' / 'traces.jsonl') == 'logs/traces.jsonl'
    assert display_path(PROJECT_ROOT.parent / 'elsewhere' / 'x.jsonl') == 'x.jsonl'
    home = str(Path.home())
    assert home not in client.get('/api/observability/traces').json()['file']
    assert home not in client.get('/api/health').json()['vector_store']['path']
    assert home not in str(client.get('/api/settings').json()['static'])
