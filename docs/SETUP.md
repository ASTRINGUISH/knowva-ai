# KNOWVA AI — Setup (Windows 11, verified)

Everything is free and local. No API keys, cloud accounts or paid services.

## Requirements

| Item | Version used for verification |
| --- | --- |
| Windows | 11 Home 10.0.26300 |
| Python | 3.13.1 (3.11+ should work) |
| Ollama | 0.40.21 |
| LLM | `qwen2.5:3b` (~1.9 GB) |
| Disk | ~5 GB (PyTorch CPU, model weights, embeddings) |
| RAM | 8 GB minimum, 16 GB recommended |

## Fastest path (fresh machine)

Install Python 3.11+ and Ollama, then from the project folder:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start.ps1
```

On the first run the script does the following:
1. creates `.venv` and installs CPU PyTorch and `requirements.txt` (about 10–20 minutes, mostly PyTorch);
2. starts Ollama and pulls `qwen2.5:3b` if it is missing;
3. starts the server on <http://127.0.0.1:8010>.

The app then builds SQLite and the Qdrant vector store and indexes `sample_data/` automatically, because the
knowledge base is empty. This path was tested on a fresh folder without an existing `.venv`. Steps 1–4 below are the same thing done by hand.

## 1. Install Ollama and the model

```powershell
winget install --id Ollama.Ollama -e
```

```powershell
ollama pull qwen2.5:3b
```

If `ollama` is not on PATH in an already-open terminal, use the full path:
`& "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe" pull qwen2.5:3b`. The Ollama tray app starts the
server automatically on `http://127.0.0.1:11434`.

## 2. Install Python dependencies

From the project folder (`KNOWVA AI`):

```powershell
python -m venv .venv
```

```powershell
.\.venv\Scripts\pip install torch --index-url https://download.pytorch.org/whl/cpu
```

```powershell
.\.venv\Scripts\pip install -r requirements.txt
```

`requirements-lock.txt` holds the exact versions that were tested.
The embedding model `BAAI/bge-small-en-v1.5` (~130 MB) downloads from Hugging Face on first use and is
cached in `%USERPROFILE%\.cache\huggingface`.

## 3. Start the application

One command (creates the venv and pulls the model on the first run if missing; `-Port 8011` picks another port):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start.ps1
```

or manually:

```powershell
.\.venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port 8010
```

* Application: <http://127.0.0.1:8010>
* Swagger UI: <http://127.0.0.1:8010/docs>
* ReDoc: <http://127.0.0.1:8010/redoc>

Port 8010 is used because port 8000 was already taken by Docker Desktop on the development machine.
Use `--port` to choose another.

## 4. Demo data

When the knowledge base is empty, the app indexes the seven fictional Orbitra Technologies files in
`sample_data/` automatically at start-up. This takes a few seconds and is controlled by
`KNOWVA_AUTOLOAD_SAMPLES`. You can also click **Load sample documents** (or call
`POST /api/demo/load-samples`); duplicates are detected and skipped. To regenerate the files, run
`.\.venv\Scripts\python scripts\generate_sample_data.py`.

If `data\qdrant` is deleted or incomplete while SQLite still lists the documents, the next start-up detects
the mismatch (chunk count ≠ vector count) and re-indexes those documents from `data\uploads`.

## Configuration

Copy `.env.example` to `.env` to override defaults (all variables use the `KNOWVA_` prefix).
Retrieval and prompt options can also be changed at runtime on the **Settings** page.

## Resetting

Stop the server and delete `data\` (documents, vectors, chats, metrics) and/or `logs\` (traces). On the next
start the sample documents are indexed again automatically.

Set `KNOWVA_TRACE_CONTENT=false` to keep question and answer text out of `logs\traces.jsonl`; only the length
and a short hash are stored.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| Sidebar shows "Ollama offline" | Start the Ollama app, or run `ollama serve`. |
| "Model qwen2.5:3b not pulled" | `ollama pull qwen2.5:3b` |
| Chat returns 503 "Local LLM unavailable" | Same as above; the API returns 503 rather than a fabricated answer. |
| `Storage folder ... is already accessed by another instance` | Only one KNOWVA process can use `data\` (Qdrant local lock). Stop the other process. |
| Port already in use | `scripts\start.ps1 -Port 8011` (the script checks the port first), or `--port` for uvicorn. |
| First install is slow | PyTorch (CPU) is a large download; later starts take seconds. |
| First answer is slow | Ollama loads the model into memory on first request (kept for 30 min). |
