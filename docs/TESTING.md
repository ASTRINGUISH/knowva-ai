# KNOWVA AI — Testing

## Suites

| File | Type | LLM | Other components | Count |
| --- | --- | --- | --- | --- |
| `tests/test_unit_guardrails.py` | Unit | none | pure functions | 29 |
| `tests/test_unit_ingestion.py` | Unit | none | real parsers on real sample files | 15 |
| `tests/test_unit_citations.py` | Unit | none / **mock** | per-claim citation validation (q04 regression), sanitised evidence, obfuscated injection, nearest-rank percentile, `safe_filename`, content sniffing, label-only answers, structured N/A scoring, new sensitive patterns | 45 |
| `tests/test_unit_core.py` | Unit | **mock** | prompts, runtime settings (SQLite), traces and trace redaction, eval scoring (real bge embeddings) | 9 |
| `tests/test_integration_api.py` | Integration (FastAPI `TestClient`) | **mock** | real SQLite, real Qdrant local, real bge-small embeddings, real ingestion, LangGraph, guardrails, evaluation runner | 24 |
| `tests/test_integration_final.py` | Integration | **mock** | pandas operations and disabling them, document filter, q04 ranking and citation, every citation supports its sentence, upload security, oversize, category, held-out API and run, `repair_vector_store`, UI paths do not expose the home folder, grouped averages | 17 |
| `tests/test_live_ollama.py` | Live end-to-end | **real Ollama `qwen2.5:3b`** | everything real; adds q04 citation, follow-up, indirect injection, structured | 11 |
| **Total** | | | | **150** |

*Mock vs real:* the mock LLM (`KNOWVA_LLM_PROVIDER=mock`) is a deterministic extractive responder that picks the
evidence sentence with the highest question-word overlap and appends its citation. It exists so the pipeline,
API, guardrails and evaluation code can be tested quickly and reproducibly. Every mocked response/eval run is
labelled `mock-extractive` / `llm_provider=mock`. Live tests flip the provider to `ollama` and are **skipped**
(not passed) when Ollama or the model is unavailable.

Every test session uses an isolated temporary data directory, so tests never touch `data/` or `logs/` and can
run while the app is running.

## Commands

```powershell
.\.venv\Scripts\python -m pytest -m "not live"
```

```powershell
.\.venv\Scripts\python -m pytest -m live -v
```

```powershell
.\.venv\Scripts\python -m pytest
```

Expected duration on the development laptop (CPU only): ~1 min for `not live` (embedding model load dominates),
~2 min for `live`.

## What is covered

* **All document formats:** extraction + metadata for PDF (pages), DOCX (headings, tables), MD (sections), TXT,
  CSV (columns, row ranges), XLSX (sheets), JSON (tables + flattened fields); corrupt/empty/unsupported files.
* **Embeddings & vector retrieval:** real bge-small + Qdrant local; vector counts match chunk counts; delete removes
  vectors; re-index is idempotent; metadata filters (document, file type); configurable top-k.
* **RAG & citations:** grounded answer cites the right file and page/sheet/rows; structured-data citation;
  conversation history and follow-ups.
* **Refusal:** off-topic (relevance gate) and in-domain unanswerable (live model).
* **Guardrails:** 10 injection variants, benign look-alikes, input validation, indirect injection in an uploaded
  document, invalid citation stripping, ungrounded answer refusal, sensitive output, numeric-answer regression,
  HITL approval flow, dry-run endpoint.
* **APIs:** every endpoint family incl. Swagger/OpenAPI and the UI route.
* **Evaluation:** metric scoring unit tests, full run through the API, prompt comparison.
* **Logging/observability:** JSONL trace kinds (chat, ingest, upload, eval, eval_run), request detail, metrics.

