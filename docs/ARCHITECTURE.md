# KNOWVA AI — Architecture

KNOWVA AI is a single-process, fully local RAG application. One FastAPI process serves the
web UI, the REST API, background indexing and background evaluation. Everything persists under
`data/` and `logs/`; the only other local service is Ollama.

```
 Browser (HTML/CSS/vanilla JS, 7 pages)
        │  fetch /api/*
        ▼
 FastAPI app  (app/main.py)  ──────────────►  Swagger UI  /docs
   │  upload ─► data/uploads/ ─► index queue (1 worker thread)
   │                              └─► worker/ingest.py
   │                                   extract → clean → chunk → embed → upsert
   │  chat ─► app/rag.py ─► LangGraph (app/graph.py)
   │            guard → structured ──► pandas answer (CSV/XLSX/JSON aggregations, no LLM call)
   │                      │
   │                      └─► retrieve ─┬─► no_evidence (refusal, no LLM call)
   │                                    └─► generate (Ollama) → validate (per-citation guardrails)
   │  evaluation ─► app/evaluation.py (background thread, development or held-out dataset)
   ▼
 ┌────────────────┬────────────────────┬─────────────────────┬──────────────────────┐
 │ Qdrant (local) │ SQLite             │ JSONL traces        │ Ollama               │
 │ data/qdrant/   │ data/knowva.db     │ logs/traces.jsonl   │ 127.0.0.1:11434      │
 │ 384-d cosine   │ docs, chats,       │ request spans,      │ qwen2.5:3b           │
 │ chunk payloads │ metrics, evals,    │ ingest, eval runs   │                      │
 │                │ guardrail events,  │                     │                      │
 │                │ settings           │                     │                      │
 └────────────────┴────────────────────┴─────────────────────┴──────────────────────┘
 Embeddings: sentence-transformers BAAI/bge-small-en-v1.5 (CPU, in-process)
```

## Modules

| Module | Responsibility | 
| --- | --- | 
| `app/config.py` | Static settings from env / `.env` (`KNOWVA_` prefix) | 
| `app/runtime_settings.py` | UI-editable settings persisted in SQLite (top-k, threshold, prompt version, …) | 
| `app/db.py` | SQLite schema + helpers | 
| `app/embeddings.py` | bge-small embeddings, BGE query prefix | 
| `app/vector.py` | Qdrant local persistent collection, filtered search, delete | 
| `app/llm.py` | Ollama `/api/chat` client, health check; mock provider for unit tests | 
| `app/prompts.py` | Versioned prompt templates (v1–v4) + refusal text | 
| `app/guardrails.py` | Input validation, injection detection, evidence sanitisation, output validation | 
| `app/graph.py` | LangGraph workflow, hybrid re-ranking, sanitised-evidence state | 
| `app/structured.py` | pandas aggregation over uploaded tables with row-level citations | 
| `app/rag.py` | Orchestrates graph, history, metrics, traces | 
| `app/memory.py` | Conversation history in SQLite | 
| `app/evaluation.py` | Local evaluation harness | 
| `app/observability.py` | Request traces (spans) → JSONL | 
| `app/main.py` | REST API + UI route | 
| `worker/ingest.py` | Multi-format ingestion pipeline | 
| `app/templates`, `app/static` | Single-page UI (vanilla HTML, CSS and JavaScript) |

## RAG workflow (LangGraph)

1. **guard** — `check_input`: empty/too long/control chars, prompt-injection & exfiltration patterns.
   Blocked requests end here (no retrieval, no LLM call) and are logged as guardrail events.
2. **structured**: if the question names an aggregation ("total", "average", "highest", "how many",
   "compare", "by region", "which department…") **and** matches a numeric column of an uploaded CSV, XLSX or
   JSON table, pandas computes the answer from the original file. Rows are filtered by category values named
   in the question. The answer cites the file, sheet and exact spreadsheet rows, and the graph ends with no
   LLM call. Anything else continues to retrieval.
3. **retrieve**: the query is embedded with the BGE query instruction prefix. Short or pronoun-based
   follow-ups ("and for a Manager?") are expanded with the previous user question. Qdrant returns
   `max(3·top_k, 15)` candidates, optionally filtered by `document_id`, `file_type` or `category`. Chunks below
   `min_relevance` (cosine, default 0.50) are dropped. The rest are ordered by
   `cosine + keyword_weight × keyword overlap` (default weight 0.15) and the first top-k are kept.
4. **no_evidence** — if nothing passes the relevance gate, the fixed refusal is returned without
   calling the LLM.
5. **generate**: each passage is sanitised (instruction-like text and zero-width characters removed),
   labelled with `[n] filename, page/section/sheet/rows`, fenced between `<<<EVIDENCE … EVIDENCE>>>`, and
   sent to Ollama with the active prompt version and recent conversation history. The sanitised texts are
   stored in the graph state (`evidence`). If the model replies with only a source label, it is asked once
   more for the fact.
6. **validate**: `validate_output` runs against the **same sanitised evidence** the model saw.
   * Sensitive-data patterns → the answer is blocked.
   * `INSUFFICIENT_EVIDENCE` or other refusal phrasing → refusal.
   * Citations to passages that do not exist are removed.
   * If under 50 % of the answer's content words appear in the evidence → refusal.
   * Then **each sentence** is checked against the passage(s) it cites. Every number must appear there, and
     at least 50 % of the content words. A wrong citation is corrected to the passage that does support the
     sentence; an unsupported sentence is removed; an uncited supported sentence gets its supporting
     passage's citation.
   * If no sentence survives → refusal.
   * Every correction is recorded as a guardrail event.

Citations returned to the UI come only from Qdrant payload metadata of passages actually sent to
the model: file name, page (PDF), section heading (DOCX/MD), sheet and row range (CSV/XLSX/JSON), the
similarity score, and an excerpt from the **original** passage text. Computed (pandas) answers cite the file,
the sheet and the list of rows used, and the excerpt shows those rows.

## Ingestion

| Format | Extractor | Metadata kept |
| --- | --- | --- |
| PDF | PyMuPDF, per page | page number, page count |
| DOCX | python-docx, body order incl. tables | heading-based section; tables as `Header: value` rows |
| Markdown | heading splitter | section heading |
| TXT | UTF-8 / cp1252 / latin-1 decode | — |
| CSV | pandas (delimiter sniffing) | columns, spreadsheet row range (header = row 1) |
| XLSX | pandas + openpyxl, every sheet | sheet name, columns, row range |
| JSON | arrays of objects → tables; other fields flattened to `a.b[0].c: value` | key/sheet name, row range |

Text is cleaned (null bytes, de-hyphenation, whitespace) and chunked sentence-aware at 900 chars with
150-char overlap; tables are chunked 8 rows at a time with a header line naming the file, sheet and
columns. Each chunk is embedded together with its filename/section for better recall. Re-indexing is
idempotent (deterministic point IDs, old points deleted first). Duplicate uploads are detected by SHA-256.

Indexing runs on a single background worker thread, so uploads return immediately. Document status moves
`queued → processing → ready | failed`, with the error message on failure.

At start-up:
* documents left `queued` or `processing` by a crash are re-queued;
* `repair_vector_store()` compares each `ready` document's chunk count in SQLite with its point count in
  Qdrant, and re-indexes any mismatch from the stored upload (a missing or partial vector store is rebuilt);
* an empty knowledge base is filled from `sample_data/` (`KNOWVA_AUTOLOAD_SAMPLES`).

Before a file is stored, uploads are checked for:
* the file name: directory parts stripped; control characters, reserved device names, dot files, over-long
  names and executable double extensions rejected;
* the extension, against an allow-list;
* the size (20 MB);
* the content: magic bytes for PDF, DOCX and XLSX; no binary content in text formats.

Stored files are always named `<uuid><ext>`.

## Data model (SQLite)

`documents`, `conversations`, `messages`, `request_metrics`, `guardrail_events`, `eval_runs`,
`app_settings`, `feedback`, `approvals` — see `app/db.py`.

## Concurrency notes

* Qdrant local mode locks its folder: only one KNOWVA process may use a given `data/` directory.
* A process-wide lock serialises SQLite writes and Qdrant calls; embeddings are serialised by a lock.
* One evaluation can run at a time (409 otherwise).
