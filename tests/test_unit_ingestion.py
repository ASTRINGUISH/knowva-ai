"""Unit tests: extraction, cleaning and chunking for every supported format (no embeddings)."""
import json

import pytest

from conftest import SAMPLES
from worker.ingest import IngestError, SUPPORTED, build_chunks, clean_text, extract, split_text


def _chunks(name):
    p = SAMPLES / name
    secs, pages = extract(p, SUPPORTED[p.suffix.lower()])
    return build_chunks(secs), pages


def test_pdf_pages_preserved():
    chunks, pages = _chunks('Employee_Handbook.pdf')
    assert pages == 4
    leave = [c for c in chunks if '24 days of paid annual leave' in c.text]
    assert leave and leave[0].page == 2


def test_docx_headings_and_tables():
    chunks, _ = _chunks('Company_Policies.docx')
    approval = [c for c in chunks if 'Director' in c.text]
    assert approval and approval[0].section == 'Spending Approval Limits'
    assert 'Approver: Director | Approval limit: up to INR 5,00,000' in approval[0].text


def test_markdown_sections():
    chunks, _ = _chunks('Nimbus_Technical_Documentation.md')
    rl = [c for c in chunks if '600 requests per minute' in c.text]
    assert rl and rl[0].section == 'Rate Limits'


def test_txt():
    chunks, _ = _chunks('IT_Helpdesk_FAQ.txt')
    assert any('4357' in c.text for c in chunks)


def test_csv_rows_and_columns():
    chunks, _ = _chunks('Quarterly_Sales_2025.csv')
    assert all(c.structured and c.columns[0] == 'Region' for c in chunks)
    south = [c for c in chunks if 'Region = South; Quarter = Q4 2025' in c.text][0]
    assert 'Revenue_INR_Lakh = 163' in south.text
    assert south.row_start <= 9 <= south.row_end  # North Q1-Q4 = rows 2-5, South Q1-Q4 = rows 6-9


def test_xlsx_sheets():
    chunks, _ = _chunks('Regional_Performance_FY2025.xlsx')
    assert {c.sheet for c in chunks} == {'Headcount', 'Budget'}
    head = [c for c in chunks if c.sheet == 'Headcount'][0]
    assert 'Row 2: Department = Engineering; Location = Bengaluru; Headcount = 412' in head.text


def test_json_table_and_fields():
    chunks, _ = _chunks('Product_Catalog.json')
    assert any(c.section == 'JSON fields' and 'catalog_version: 2025.2' in c.text for c in chunks)
    prod = [c for c in chunks if c.sheet == 'products'][0]
    assert 'name = Nimbus Enterprise; monthly_price_usd = 499' in prod.text


def test_json_scalar_and_invalid(tmp_path):
    p = tmp_path / 'x.json'
    p.write_text(json.dumps({'a': {'b': [1, 2]}}))
    secs, _ = extract(p, 'json')
    assert 'a.b[1]: 2' in secs[0].text
    p.write_text('{not json')
    with pytest.raises(IngestError):
        extract(p, 'json')


@pytest.mark.parametrize('ftype,blob', [('pdf', b'hello not a pdf'), ('docx', b'not a zip'), ('xlsx', b'nope')])
def test_corrupt_files_rejected(tmp_path, ftype, blob):
    p = tmp_path / f'bad.{ftype}'
    p.write_bytes(blob)
    with pytest.raises(IngestError):
        extract(p, ftype)


def test_empty_file_rejected(tmp_path):
    p = tmp_path / 'e.txt'
    p.write_bytes(b'   ')
    with pytest.raises(IngestError):
        extract(p, 'txt')


def test_clean_text():
    assert clean_text('a  b\r\n\r\n\r\n\ninfor-\nmation\x00') == 'a b\n\ninformation'


def test_split_text_overlap_and_size():
    text = ' '.join(f'Sentence number {i} is here.' for i in range(200))
    chunks = split_text(text, 300, 60)
    assert len(chunks) > 5 and all(len(c) <= 330 for c in chunks)
    # consecutive chunks overlap
    assert chunks[0].split('. ')[-1].rstrip('.') in chunks[1]


def test_supported_formats():
    assert set(SUPPORTED.values()) == {'pdf', 'docx', 'txt', 'markdown', 'csv', 'xlsx', 'json'}
