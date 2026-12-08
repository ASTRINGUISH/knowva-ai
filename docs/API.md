# KNOWVA AI — REST API

Base URL: `http://127.0.0.1:8010`. Interactive documentation: **`/docs`** (Swagger UI), `/redoc`,
schema at `/openapi.json`. All endpoints return JSON. Errors use `{"detail": "..."}` with 400 (validation),
404, 409 (conflict, e.g. evaluation already running) or 503 (local LLM unavailable).

## Health

| Method | Path | Description |
| --- | --- | --- |
| GET | `/api/health` | Status of SQLite, Qdrant (point count), embedding model, Ollama (reachable, model pulled). `status` is `ok` or `degraded`. |

## Documents

| Method | Path | Description |
| --- | --- | --- |
| POST | `/api/documents/upload` | multipart: `files` (one or more) + optional `category`. Returns per-file `queued`, `rejected` or `duplicate`. Indexing runs in the background. Rejection reasons: unsupported type, empty, over 20 MB, invalid file name (control characters, reserved names, dot files, over 180 characters), executable double extension (`x.exe.pdf`), or content that does not match the extension (magic bytes or binary data). Directory parts of the name are stripped. At most 20 files per request. |
| GET | `/api/documents?status=&file_type=` | List documents with status, chunk count, page count, error. |
| GET | `/api/documents/{id}` | One document incl. live vector count. |
| GET | `/api/documents/{id}/status` | Indexing status + error message. |
| GET | `/api/indexing/status` | Counts per status, total chunks, Qdrant points, in-progress count. |
| POST | `/api/documents/{id}/reindex` | Re-extract and re-embed (409 if already indexing). |
| DELETE | `/api/documents/{id}` | Deletes vectors, stored file and record. |
| POST | `/api/demo/load-samples` | Upload & index the fictional files in `sample_data/`. |

```powershell
curl.exe -F "files=@sample_data/Employee_Handbook.pdf" -F "category=hr" http://127.0.0.1:8010/api/documents/upload
```

## Chat

| Method | Path | Description |
| --- | --- | --- |
| POST | `/api/chat` | Ask a question (see body below). |
| GET | `/api/conversations` | Conversation list (title, message count). |
| GET | `/api/conversations/{id}/messages` | Full history incl. stored sources. |
| DELETE | `/api/conversations/{id}` | Delete a conversation. |
| POST | `/api/feedback` | `{request_id, rating: -1|0|1, note}` |

Request:

```json
{"question": "Up to what amount can a Director approve purchase requests?",
 "conversation_id": null, "top_k": 5, "prompt_version": "v2",
 "document_ids": null, "file_types": ["docx"], "categories": null}
```

Response (real output from qwen2.5:3b, abridged):

```json
{"request_id": "7883ba0d4f624549", "status": "answered",
 "answer": "The Director can approve purchase requests up to INR 5,00,000. [1]",
 "sources": [{"index": 1, "filename": "Company_Policies.docx", "section": "Spending Approval Limits",
              "page": null, "sheet": null, "row_start": null, "score": 0.82, "cited": true,
              "excerpt": "Table: Approver: Manager | Approval limit: up to INR 50,000 || ..."}],
 "model": "qwen2.5:3b", "prompt_version": "v2", "top_k": 5, "retrieved_chunks": 5,
 "timings_ms": {"guard": 0.1, "retrieval": 146, "generation": 12700, "validation": 1, "total": 12900},
 "guardrail_events": [], "conversation_id": "…"}
```

`status` values: `answered` (grounded, with citations), `refused` (insufficient evidence),
`blocked` (input or output guardrail), `pending_approval` (HITL enabled and action-like request).

`mode` is `rag` (retrieval + LLM) or `structured` (computed with pandas, no LLM call). A structured response
also contains `computation` and a source with the exact rows used:

```json
{"status": "answered", "mode": "structured",
 "answer": "The total Revenue_INR_Lakh for Region = West is 536 across 4 rows [1].",
 "computation": {"operation": "sum", "column": "Revenue_INR_Lakh", "aggregation": "sum", "group_by": null,
                 "filters": {"Region": ["West"]}, "rows_used": [14, 15, 16, 17]},
 "sources": [{"index": 1, "filename": "Quarterly_Sales_2025.csv", "sheet": null, "row_start": 14, "row_end": 17,
              "rows": [14, 15, 16, 17], "score": null, "cited": true,
              "excerpt": "Row 14: Region = West; Quarter = Q1 2025; ..."}]}
```

`guardrail_events` can include the output rules `citation_corrected`, `irrelevant_citation_removed`,
`unsupported_claim_removed`, `citation_attributed`, `invalid_citation_removed`,
`label_only_answer_regenerated`, `ungrounded_answer`, `no_supported_claim` and `sensitive_output`, and the
evidence rule `embedded_instruction_neutralised`.

## Prompt configuration & settings

| Method | Path | Description |
| --- | --- | --- |
| GET | `/api/prompts` | All prompt templates (version, name, description, system/user text), active version, refusal text. |
| PUT | `/api/prompts/active` | `{"version": "v3"}` |
| GET | `/api/settings` | Runtime values, defaults and read-only environment. |
| PUT | `/api/settings` | `{"values": {"top_k": 4, "min_relevance": 0.5, "prompt_version": "v4", "memory_turns": 4, "llm_temperature": 0.1, "llm_max_tokens": 512, "hitl_enabled": false, "keyword_weight": 0.15, "structured_enabled": true}}` (validated, 400 on bad values) |
| POST | `/api/settings/reset` | Restore defaults. |

## Evaluation

| Method | Path | Description |
| --- | --- | --- |
| GET | `/api/evaluation/dataset?name=main\|heldout` | Development (default) or held-out question set. |
| POST | `/api/evaluation/run` | `{dataset?: "main"\|"heldout", prompt_version?, top_k?, limit?, label?}` → `{run_id, dataset}`; runs in background. |
| POST | `/api/evaluation/compare` | `{dataset?, prompt_versions: ["v1","v2","v3"], top_k?, limit?}` → one run per version, same label. |
| GET | `/api/evaluation/runs` | All runs with summaries; `running` flag. |
| GET | `/api/evaluation/runs/{id}` | Summary + per-question results (partial while running). |
| GET | `/api/evaluation/results?dataset=` | Latest completed run, optionally for one dataset. Summaries include `latency_ms_p95` (nearest-rank), `citation_support` and `structured_answers`. |

## Guardrails

| Method | Path | Description |
| --- | --- | --- |
| GET | `/api/guardrails/events?limit=` | Recent events and counts per stage/rule. |
| POST | `/api/guardrails/test` | Dry-run: `{"mode": "input"|"evidence"|"output", "text": "...", "evidence": ["..."]}` |
| GET | `/api/approvals` | HITL approval queue. |
| POST | `/api/approvals/{id}/decision?approve=true` | Records a decision only (never executes an action). |

## Observability

| Method | Path | Description |
| --- | --- | --- |
| GET | `/api/metrics` | Request counts by status, latency mean/p50/p95, mean retrieval & generation time, avg chunks, documents by type/status, guardrail counts, feedback, latest evaluation summary, last 40 requests. |
| GET | `/api/observability/traces?kind=&limit=` | Entries from `logs/traces.jsonl` (kinds: chat, eval, ingest, upload, delete, eval_run, feedback). |
| GET | `/api/observability/requests/{request_id}` | Metrics row + guardrail events + raw trace for one request. |
