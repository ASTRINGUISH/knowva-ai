<div align="center">

# KNOWVA AI

### Enterprise Knowledge Intelligence Assistant

Ask questions about your organisation's documents and get grounded answers with verifiable citations.
Everything runs locally, at no cost.

![Version](https://img.shields.io/badge/version-1.1.0-4f46e5)
![Python](https://img.shields.io/badge/python-3.11%2B-3776ab)
![LLM](https://img.shields.io/badge/LLM-Ollama%20qwen2.5%3A3b-10b981)
![Vector store](https://img.shields.io/badge/vector%20store-Qdrant%20local-dc2626)
![Platform](https://img.shields.io/badge/platform-Windows%2011-0078d4)

</div>

---

## Demo

[![KNOWVA AI demo: upload, grounded answer with citation, pandas aggregation, refusal, evaluation and tracing](assets/demo/knowva-ai-demo.gif)](assets/demo/knowva-ai-demo.mp4)

**[▶ Watch the full demonstration (MP4, 1080p, 81 s)](assets/demo/knowva-ai-demo.mp4)**

The full video shows the following, in order:

1. the dashboard;
2. a document being uploaded and indexed;
3. a question about the new document, answered with a citation;
4. a revenue question computed with pandas;
5. an off-topic question being refused;
6. the evaluation results;
7. the request tracing view.

The animation above is a 24-second excerpt. The video was recorded from the real running application, a local
install with the fictional sample data, using a scripted headless Chrome session. Answer times are shown as they
happened, on a CPU-only laptop. GitHub does not play repository MP4 files inline in a README, so the link opens
the file in GitHub's viewer, where you can play or download it.

## Contents

- [Overview](#overview)
- [Screenshots](#screenshots)
- [Key features](#key-features)
- [Architecture](#architecture)
- [Technology stack](#technology-stack)
- [How it works](#how-it-works)
- [Installation (Windows)](#installation-windows)
- [Configuration](#configuration)
- [Running and using KNOWVA AI](#running-and-using-knowva-ai)
- [Citations and source grounding](#citations-and-source-grounding)
- [Evaluation](#evaluation)
- [Guardrails](#guardrails)
- [Observability](#observability)
- [API overview](#api-overview)
- [Testing](#testing)
- [Project structure](#project-structure)
- [Known limitations](#known-limitations)
- [Future improvements](#future-improvements)
- [Acknowledgements](#acknowledgements)

## Overview

**The problem.** Company knowledge is spread across PDFs, Word documents, wikis, text files and spreadsheets.
Employees waste time searching it, and general-purpose chatbots answer confidently without showing where an
answer came from. Many organisations also cannot send internal documents to a cloud AI service.

**What KNOWVA AI does.** KNOWVA AI is a retrieval-augmented generation (RAG) assistant that runs entirely on one
machine. It ingests enterprise documents, indexes them in a local vector database, and answers questions with a
local language model.

Every answer cites:

* the source file;
* the page, section, sheet or rows;
* the exact excerpt it relied on.

When the documents do not contain the answer, KNOWVA refuses instead of guessing. Numeric questions about
spreadsheets ("total", "average", "which region has the highest…") are computed exactly with pandas instead of
being estimated by the language model.

**Objectives**

* Answer only from the indexed documents, with citations that can be checked.
* Run fully locally and for free, with no API keys or cloud accounts.
* Measure quality with a built-in evaluation harness rather than by impression.
* Defend against prompt injection, including instructions hidden inside uploaded documents.
* Make every request traceable: timings, model, prompt version, evidence used and guardrail decisions.

## Screenshots

**Dashboard.** System health, knowledge-base size, answer statistics and the latest evaluation.

![Dashboard](assets/screenshots/dashboard.png)

**Knowledge Base.** Upload documents, follow indexing status, and re-index or delete files.

![Knowledge Base](assets/screenshots/knowledge.png)

**AI Assistant.** A grounded answer with its citation, page reference, excerpt and status badges.

![AI Assistant](assets/screenshots/assistant.png)

**Evaluation.** A run summary on the held-out dataset, with per-question results.

![Evaluation](assets/screenshots/evaluation.png)

**Observability.** Latency breakdown, outcomes and the request trace log.

![Observability](assets/screenshots/observability.png)

**Guardrails.** A dry-run tester, active protections, events by rule and the approval queue.

![Guardrails](assets/screenshots/guardrails.png)

## Key features

| Feature | Description |
| --- | --- |
| Multi-format ingestion | PDF, DOCX, TXT, Markdown, CSV, XLSX and JSON. Text is cleaned, chunked and stored with metadata. Indexing runs in the background, with status tracking, re-indexing, deletion and duplicate detection. |
| Grounded answers | Each sentence is checked against the passage it cites. Wrong citations are corrected, unsupported sentences removed, and unsupported answers refused. |
| Hybrid retrieval | Dense vector search, re-ranked by keyword overlap, with a relevance threshold. Off-topic questions are refused without calling the LLM. |
| Spreadsheet analytics | Sum, average, count, minimum, maximum, group-by and comparison over CSV, XLSX and JSON tables, computed with pandas. Answers cite the file, sheet and row numbers. |
| Conversations | Follow-up questions use the previous turns, stored in SQLite. |
| Prompt versions | Four prompt templates (v1–v4), switchable at run time and comparable side by side. |
| Guardrails | Detection of direct and obfuscated prompt injection, neutralisation of instructions hidden in documents, blocking of sensitive output, upload hardening and an optional human approval queue. |
| Evaluation | A development dataset and a held-out dataset, with 13 retrieval, answer, citation, refusal and latency metrics, runnable from the UI or the API. |
| Observability | Request IDs, per-stage timings, guardrail events, a JSONL trace log and a dashboard. |
| REST API | FastAPI, with interactive Swagger and ReDoc documentation. |

## Architecture

```mermaid
flowchart LR
    UI["Web UI<br/>7 pages"] -->|REST| API["FastAPI<br/>127.0.0.1:8010"]
    API --> ING["Ingestion worker<br/>PyMuPDF · python-docx · pandas"]
    ING --> EMB["bge-small-en-v1.5<br/>embeddings"]
    EMB --> QD[("Qdrant local<br/>vectors")]
    ING --> DB[("SQLite<br/>documents · chats · runs")]
    API --> G["LangGraph RAG pipeline"]
    G --> QD
    G --> LLM["Ollama<br/>qwen2.5:3b"]
    G --> PD["pandas<br/>structured operations"]
    API --> OBS["Traces<br/>logs/traces.jsonl"]
    API --> EV["Evaluation runner"]
```

## Technology stack

| Layer | Technology |
| --- | --- |
| API and web server | FastAPI, Uvicorn |
| RAG orchestration | LangGraph |
| Language model | [Ollama](https://ollama.com) running `qwen2.5:3b` locally (temperature 0) |
| Embeddings | Sentence-Transformers `BAAI/bge-small-en-v1.5` (384 dimensions, CPU) |
| Vector database | Qdrant in local (embedded) mode: no server needed, stored in `data/qdrant` |
| Relational storage | SQLite (WAL mode): documents, chunks, chats, settings, evaluation runs |
| Document parsing | PyMuPDF, python-docx, pandas, openpyxl |
| Frontend | HTML, CSS and vanilla JavaScript: one page with 7 views, no build step |
| Tests | pytest: unit, integration and live-model suites |

## How it works

### Supported document formats

| Format | What is extracted | Citation location |
| --- | --- | --- |
| PDF | Text per page | Page |
| DOCX | Headings, paragraphs and tables | Section |
| Markdown | Sections by heading | Section |
| TXT | Plain text | Chunk |
| CSV | Rows as text, plus a pandas table | Rows |
| XLSX | Every sheet, plus pandas tables | Sheet and rows |
| JSON | Arrays as tables, plus flattened fields | Rows or fields |

### Ingestion and indexing

1. **Upload.** Files are checked before they are stored:
   * extension allow-list, with double extensions such as `x.exe.pdf` rejected;
   * content check by magic bytes;
   * file-name sanitisation;
   * size limit of 20 MB per file and 20 files per request.

   Each file is stored in `data/uploads/` under a random name. A file whose content is already indexed is
   reported as a duplicate.
2. **Extract.** A background worker extracts text and structure per format: pages, headings, sheets and rows.
3. **Chunk.** Text is split into overlapping chunks: 900 characters with a 150-character overlap by default.
   Each chunk keeps its file name, page, section, sheet and row metadata.
4. **Embed and store.** Chunks are embedded with `bge-small-en-v1.5` and written to the local Qdrant collection.
   Document and chunk records go to SQLite. The document's status moves from *queued* to *processing*, then to
   *ready* or *failed*.

At start-up, KNOWVA checks that SQLite and Qdrant agree and re-indexes any document whose vectors are missing.
On a fresh install with an empty knowledge base, the fictional documents in `sample_data/` are indexed
automatically.

### RAG pipeline

```mermaid
flowchart TD
    Q[Question] --> GUARD{Input guardrails}
    GUARD -- injection detected --> BLOCK[Blocked]
    GUARD -- ok --> STRUCT{Aggregation over a table?}
    STRUCT -- yes --> PANDAS[Compute with pandas<br/>cite file, sheet, rows] --> VAL
    STRUCT -- no --> RET[Retrieve top 15 by vector similarity<br/>re-rank with keyword overlap]
    RET --> GATE{Relevant evidence?}
    GATE -- no --> REFUSE[Refuse: not in the knowledge base]
    GATE -- yes --> SAN[Sanitise evidence<br/>remove embedded instructions]
    SAN --> GEN[Generate with qwen2.5:3b<br/>numbered passages, prompt v4]
    GEN --> VAL[Validate output<br/>per-claim citation check, sensitive data]
    VAL --> ANS[Answer with citations and excerpts]
```

1. **Guard.** The question is validated and checked for injection patterns, including leetspeak, spaced letters,
   zero-width and full-width characters, and base64.
2. **Structured route.** If the question asks for an aggregation over a known table column, pandas computes the
   answer from the original file, and the LLM is not called.
3. **Retrieve.** The question is embedded. The 15 most similar chunks are fetched from Qdrant and re-ranked by
   `similarity + 0.15 × keyword overlap`. Chunks below the relevance threshold (0.50) are dropped. If none
   remain, KNOWVA refuses.
4. **Generate.** The top 5 chunks are sanitised and sent to the local model as numbered passages, together with
   any conversation history. The prompt requires a citation `[n]` for every claim, or the reply
   `INSUFFICIENT_EVIDENCE`.
5. **Validate.** Each cited sentence is checked against its passage, as described under
   [Citations and source grounding](#citations-and-source-grounding).

## Installation (Windows)

### Prerequisites

| Requirement | Notes |
| --- | --- |
| Windows 10 or 11, 64-bit | Developed and tested on Windows 11 |
| Python 3.11 or newer | Tested with Python 3.13 |
| Ollama | Free local LLM runtime. The `qwen2.5:3b` model is about 1.9 GB. |
| Disk space | About 5 GB: CPU PyTorch, models and embeddings |
| RAM | 8 GB minimum, 16 GB recommended |
| Internet | Needed only on the first run, to download packages and models |

No GPU, API key or cloud account is needed.

### Step 1: install Python

Download Python from <https://www.python.org/downloads/>. Tick **"Add python.exe to PATH"** during
installation.

### Step 2: install Ollama and download the model

```powershell
winget install --id Ollama.Ollama -e
```

```powershell
ollama pull qwen2.5:3b
```

If `ollama` is not recognised, open a new terminal, or call it by its full path:
`& "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe" pull qwen2.5:3b`. The start script also pulls the model if it
is missing.

### Step 3: get the code

```powershell
git clone https://github.com/ASTRINGUISH/knowva-ai.git
```

```powershell
cd knowva-ai
```

### Step 4: start KNOWVA AI

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start.ps1
```

On the first run the script takes about 10–20 minutes, mostly downloading PyTorch. It:

1. checks the Python version and creates `.venv`;
2. installs CPU-only PyTorch and `requirements.txt`;
3. starts Ollama and pulls `qwen2.5:3b` if needed;
4. starts the server on <http://127.0.0.1:8010>.

The embedding model (about 130 MB) downloads from Hugging Face the first time it is used. Later starts take a
few seconds.

If port 8010 is busy, choose another one:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start.ps1 -Port 8011
```

### Manual installation (alternative)

```powershell
python -m venv .venv
```

```powershell
.\.venv\Scripts\pip install torch --index-url https://download.pytorch.org/whl/cpu
```

```powershell
.\.venv\Scripts\pip install -r requirements.txt
```

```powershell
.\.venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port 8010
```

`requirements-lock.txt` lists the exact versions that were tested. Troubleshooting is in
[docs/SETUP.md](docs/SETUP.md).

### Docker (optional)

Ollama keeps running on the host:

```powershell
docker build -t knowva-ai:1.1.0 .
```

```powershell
docker run --rm -p 127.0.0.1:8030:8000 -e KNOWVA_OLLAMA_URL=http://host.docker.internal:11434 knowva-ai:1.1.0
```

## Configuration

All settings are optional. To override the defaults, copy `.env.example` to `.env`:

```powershell
Copy-Item .env.example .env
```

| Variable | Default | Purpose |
| --- | --- | --- |
| `KNOWVA_OLLAMA_URL` | `http://127.0.0.1:11434` | Ollama server |
| `KNOWVA_LLM_MODEL` | `qwen2.5:3b` | Model used for answers |
| `KNOWVA_EMBED_MODEL` | `BAAI/bge-small-en-v1.5` | Embedding model |
| `KNOWVA_DATA_DIR` / `KNOWVA_LOG_DIR` | `./data` / `./logs` | Storage and trace locations |
| `KNOWVA_TOP_K` / `KNOWVA_MIN_RELEVANCE` | `5` / `0.50` | Retrieval depth and relevance threshold |
| `KNOWVA_PROMPT_VERSION` | `v4` | Default prompt template |
| `KNOWVA_KEYWORD_WEIGHT` | `0.15` | Hybrid re-ranking weight (0 means vector ranking only) |
| `KNOWVA_STRUCTURED_ENABLED` | `true` | pandas aggregations for spreadsheet questions |
| `KNOWVA_AUTOLOAD_SAMPLES` | `true` | Index `sample_data/` when the knowledge base is empty |
| `KNOWVA_TRACE_CONTENT` | `true` | When `false`, traces store only the length and a hash of questions and answers |
| `KNOWVA_MAX_UPLOAD_BYTES` | `20971520` | Upload size limit (20 MB) |

Retrieval and prompt settings can also be changed at run time on the **Settings** page.

## Running and using KNOWVA AI

| | URL |
| --- | --- |
| Web application | <http://127.0.0.1:8010> |
| Swagger UI (interactive API docs) | <http://127.0.0.1:8010/docs> |
| ReDoc | <http://127.0.0.1:8010/redoc> |

### Example workflow

1. Open the **Dashboard**. All four components should show *online*, and the seven sample documents are already
   indexed.
2. Go to **Knowledge Base**. Drop in a PDF, DOCX, TXT, MD, CSV, XLSX or JSON file and click **Upload & index**.
   The status changes to *ready*, and the chunk count is shown.
3. Go to **AI Assistant** and ask a question. For example, with the sample data:
   * *How long does it take to get a replacement laptop?*
   * *What is the notice period after confirmation?*
   * *Which region had the highest total revenue?* This is computed with pandas from the CSV.
   * *What is the average Target_Achievement_pct by Region?* This gives one pandas average per region.
   * *What is the capital of Australia?* KNOWVA refuses, because the answer is not in the documents.
4. Expand a citation to see the file, page or rows, and the excerpt. Use the document filter to restrict a
   question to specific files.
5. Open **Evaluation** to run the built-in datasets, and **Observability** to inspect each request.

The first answer after start-up takes longer, while Ollama loads the model into memory.

## Citations and source grounding

KNOWVA numbers the evidence passages it sends to the model and requires a citation `[n]` for each claim. After
generation, a validator checks the answer one sentence at a time:

* every number in the sentence must appear in the cited passage;
* at least half of the sentence's content words must appear in the cited passage;
* a citation that points to a passage the model was never given is removed;
* if the sentence is supported by a different passage, the citation is **corrected**. The UI shows a
  "citation corrected" badge;
* a sentence that no passage supports is **removed**. If no sentence survives, the answer is refused;
* a reply that only repeats a file name, instead of answering, is regenerated once.

Validation uses the same sanitised evidence text that the model saw. In the UI, each citation card shows the file
name, the page, section, sheet or rows, the relevance score and the excerpt. For pandas answers, it shows the
exact spreadsheet rows used.

## Evaluation

The evaluation runner is available on the **Evaluation** page and at `POST /api/evaluation/run`. It sends a
dataset through the full pipeline and scores four kinds of metric:

* **Retrieval:** hit rate, MRR, context relevance, context recall.
* **Answer:** answer relevance, key-fact correctness, faithfulness.
* **Citation:** coverage, precision (the cited file is an expected source) and per-citation support.
* **Behaviour:** refusal accuracy, plus mean and p95 latency (nearest-rank percentile).

Metrics are computed locally with lexical and embedding measures, **not** with an LLM judge. Definitions are in
[docs/EVALUATION.md](docs/EVALUATION.md).

| Dataset | File | Questions | Purpose |
| --- | --- | --- | --- |
| Development | `evaluation/dataset.json` | 18 (15 answerable, 3 must be refused) | Used while building and tuning, so results are optimistic |
| Held-out | `evaluation/heldout_dataset.json` | 21 (17 answerable, 4 must be refused) | Written after tuning was frozen and never used for tuning. It covers paraphrases, all formats, aggregations, follow-ups and confusable facts. |

### Results measured for this release

> **Scope.** These figures come from two **small test datasets** (18 and 21 questions) over the bundled
> **fictional** sample documents. They show how this pipeline behaves on that corpus. They are **not** a
> measure or guarantee of accuracy on real-world documents, which you should evaluate with your own questions.

These runs used a clean install of this repository on 2026-12-08: CPU-only laptop, `qwen2.5:3b`, temperature 0,
top-k 5, prompt v4. Results were measured locally, not in CI.

| Metric | Development set | Held-out set |
| --- | --- | --- |
| Retrieval hit rate | 100 % | 100 % |
| MRR | 1.000 | 0.941 |
| Context recall | 100 % | 94.1 % |
| Answer correctness (key facts) | 100 % (15/15) | **94.1 % (16/17)** |
| Citation coverage | 100 % | 94.1 % |
| Citation precision | 100 % | 94.1 % |
| Citation support | 100 % | 93.3 % |
| Faithfulness | 100 % | 93.3 % |
| Refusal accuracy | 100 % (18/18) | 95.2 % (20/21) |
| Unanswerable questions refused | 3/3 | 4/4 |
| Mean latency / p95 | 8.0 s / 14.8 s | 8.9 s / 15.1 s |

* **Earlier runs.** Earlier runs during development, on the same datasets and settings, gave the same quality
  scores, except a held-out MRR of 0.971. Their latency was lower (development 4.3 s / 11.0 s, held-out
  3.8 s / 10.2 s), because CPU latency depends on machine load.
* **Which result to trust.** The **held-out** figures are the better estimate of quality on new questions.
* **The one consistent miss.** *"Which tool is used to encrypt company laptops?"* fails in every run: the right
  passage ranks first, but the 3B model refuses to answer. It was deliberately left untuned, so that the
  held-out set stays honest.
* **Scope.** Both datasets are small and cover a clean, fictional corpus, so small changes in the numbers
  (one question either way) are within normal run-to-run variation.

## Guardrails

| Layer | Protection |
| --- | --- |
| Input | Length and control-character validation. Patterns for prompt injection, system-prompt extraction and secret exfiltration, also checked against normalised forms: leetspeak, spaced letters, zero-width and full-width characters, markdown emphasis and base64. Blocked requests never reach retrieval or the LLM. |
| Evidence | Instruction-like text and zero-width characters inside retrieved documents are removed. Passages are fenced and marked as untrusted data. |
| Relevance | No sufficiently similar passage means a refusal, without an LLM call. |
| Output | Per-claim citation validation. Answers containing private keys, cloud keys, API tokens, credential assignments, card numbers or national-ID-style numbers are blocked. |
| Uploads | Extension allow-list, double-extension and magic-byte checks, a size limit, file-name sanitisation (path traversal, reserved Windows names) and random storage names. |
| Human in the loop | Optional approval queue for action-like requests. Approving records the decision only; KNOWVA never performs actions. |
| Network | Binds to `127.0.0.1` by default. |

The **Guardrails** page includes a dry-run tester and a log of every guardrail event.

## Observability

* Every request gets a request ID and per-stage timings: guard, structured, retrieval, generation and
  validation.
* Each trace records the model, prompt version, chunk count, top score, outcome and guardrail events.
* Traces are written to `logs/traces.jsonl` and SQLite. Ingestion, upload, deletion and evaluation events are
  traced too.
* The **Observability** page shows latency percentiles, a stacked latency chart, outcomes, user feedback and the
  trace log. Click a request ID to see the full trace.
* Set `KNOWVA_TRACE_CONTENT=false` to keep question and answer text out of the trace file.

## API overview

| Area | Endpoints |
| --- | --- |
| Health | `GET /api/health` |
| Documents | `POST /api/documents/upload`, `GET /api/documents`, `GET /api/documents/{id}`, `GET /api/documents/{id}/status`, `POST /api/documents/{id}/reindex`, `DELETE /api/documents/{id}`, `GET /api/indexing/status`, `POST /api/demo/load-samples` |
| Chat | `POST /api/chat`, `GET /api/conversations`, `GET /api/conversations/{id}/messages`, `DELETE /api/conversations/{id}`, `POST /api/feedback` |
| Prompts and settings | `GET /api/prompts`, `PUT /api/prompts/active`, `GET /api/settings`, `PUT /api/settings`, `POST /api/settings/reset` |
| Evaluation | `GET /api/evaluation/dataset`, `POST /api/evaluation/run`, `POST /api/evaluation/compare`, `GET /api/evaluation/runs`, `GET /api/evaluation/runs/{id}`, `GET /api/evaluation/results` |
| Guardrails | `GET /api/guardrails/events`, `POST /api/guardrails/test`, `GET /api/approvals`, `POST /api/approvals/{id}/decision` |
| Observability | `GET /api/metrics`, `GET /api/observability/traces`, `GET /api/observability/requests/{id}` |

Ask a question from PowerShell:

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8010/api/chat -ContentType 'application/json' -Body '{"question":"What is the notice period after confirmation?"}'
```

Request and response examples are in [docs/API.md](docs/API.md), and every endpoint can be tried in Swagger at
`/docs`.

## Testing

```powershell
.\.venv\Scripts\python -m pytest -m "not live"
```

```powershell
.\.venv\Scripts\python -m pytest -m live
```

| Suite | LLM | Coverage |
| --- | --- | --- |
| Unit | none or mock | Guardrails, citation validation, ingestion parsers, percentiles, upload checks |
| Integration | deterministic mock | API, SQLite, Qdrant, real embeddings, ingestion, RAG graph, evaluation runner |
| Live | real `qwen2.5:3b` | Grounded answers, refusals, injection, follow-ups, citations, pandas path |

Live tests are skipped automatically if Ollama is not running.

| Where | What runs | LLM | Status |
| --- | --- | --- | --- |
| Local (Windows 11, CPU) | Full suite: `pytest` | Mock for unit and integration tests; **real `qwen2.5:3b`** for the 11 live tests | Ran for this release from a clean copy of this repository: **150 passed, 0 failed, 0 skipped** |
| GitHub Actions CI ([cicd.yaml](.github/workflows/cicd.yaml)) | `pytest -m "not live"` on Ubuntu, Python 3.12 | **Mock only.** CI has no Ollama, so it does not test real model answers. | Runs on every push to `main` ([Actions](https://github.com/ASTRINGUISH/knowva-ai/actions)); the first run passed: 139 passed, 11 live tests deselected |

Details are in [docs/TESTING.md](docs/TESTING.md).

## Project structure

```
knowva-ai/
├── app/                    FastAPI application
│   ├── main.py             REST API, upload checks, start-up repair
│   ├── graph.py            LangGraph RAG pipeline (guard → structured → retrieve → generate → validate)
│   ├── rag.py              orchestration, conversation history, metrics, traces
│   ├── guardrails.py       input, evidence and output guardrails; citation validation
│   ├── structured.py       pandas aggregations with row-level citations
│   ├── prompts.py          versioned prompt templates (v1–v4)
│   ├── evaluation.py       evaluation runner and metrics
│   ├── observability.py    request tracing (JSONL)
│   ├── embeddings.py · vector.py · llm.py · db.py · memory.py · config.py · runtime_settings.py
│   ├── templates/          single-page UI
│   └── static/             CSS and JavaScript
├── worker/ingest.py        extraction, chunking and indexing for 7 formats
├── evaluation/             development and held-out datasets
├── sample_data/            fictional demo documents (Orbitra Technologies)
├── scripts/                start.ps1 · generate_sample_data.py · make_demo_media.ps1
├── tests/                  unit, integration and live tests
├── docs/                   setup, architecture, API, testing and evaluation guides
├── assets/                 screenshots and demo video
├── .github/workflows/      CI (mocked test suite)
├── Dockerfile · requirements.txt · requirements-lock.txt · .env.example · pytest.ini
└── data/, logs/            created at run time (not in the repository)
```

## Sample data

`sample_data/` contains **fictional** documents for an invented company, *Orbitra Technologies*:

* an employee handbook (PDF);
* company policies (DOCX);
* technical documentation (Markdown);
* an IT helpdesk FAQ (TXT);
* quarterly sales (CSV);
* regional performance (XLSX);
* a product catalogue (JSON).

None of it is real company or personal data. Run `scripts/generate_sample_data.py` to regenerate them.

## Known limitations

* **No authentication, authorisation or rate limiting.** It is a single-user local application, so keep it
  bound to localhost.
* **CPU generation is slow.** Expect a few seconds to about 15 seconds per answer, depending on load. The first
  answer after start-up takes longer.
* **Grounding and injection detection are lexical and pattern-based, not semantic.** A heavily paraphrased
  correct sentence can be removed, and new attack phrasings can pass the input filter.
* **Meta follow-ups** such as *"Which document says that?"* are refused. The source is shown in the citation
  card instead.
* **Spreadsheet routing is heuristic.** Questions must name an operation (total, average, highest, how many…)
  and a column. Grouping works with phrases such as "by Region", "per quarter" or "which region". Unusual wording
  falls back to normal RAG, and multi-condition filters and joins across files are not supported.
* **No OCR.** Scanned PDFs without a text layer cannot be indexed.
* **Qdrant local mode** allows one process per data folder.
* **Evaluation** datasets are small and the metrics are proxies, not an LLM judge.

## Future improvements

* Authentication and role-based access to documents.
* A semantic (NLI or embedding-based) entailment check alongside the lexical citation check.
* OCR for scanned PDFs, using Tesseract.
* Source names in the validated evidence, to support "which document says that?" follow-ups.
* Richer spreadsheet queries: multiple filters and cross-file aggregation.
* Larger, externally written held-out datasets, with an optional LLM-as-judge.
* GPU support and a Qdrant server mode for multi-user deployments.

## Acknowledgements

KNOWVA AI is built on these open-source projects:

* [FastAPI](https://fastapi.tiangolo.com);
* [LangGraph](https://github.com/langchain-ai/langgraph);
* [Ollama](https://ollama.com) and the [Qwen 2.5](https://github.com/QwenLM/Qwen2.5) model;
* [Sentence-Transformers](https://www.sbert.net) and [BAAI bge-small-en-v1.5](https://huggingface.co/BAAI/bge-small-en-v1.5);
* [Qdrant](https://qdrant.tech);
* [PyMuPDF](https://pymupdf.readthedocs.io), [python-docx](https://python-docx.readthedocs.io), [pandas](https://pandas.pydata.org) and [openpyxl](https://openpyxl.readthedocs.io).

Each component is distributed under its own licence. Note in particular that PyMuPDF is licensed under AGPL-3.0,
and the Qwen 2.5 model weights have their own licence terms.
