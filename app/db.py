"""SQLite persistence for KNOWVA AI."""
import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone

from app.config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,
    filename TEXT NOT NULL,
    file_type TEXT NOT NULL,
    stored_path TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('queued','processing','ready','failed')),
    error TEXT,
    chunk_count INTEGER NOT NULL DEFAULT 0,
    page_count INTEGER,
    category TEXT NOT NULL DEFAULT 'general',
    created_at TEXT NOT NULL,
    indexed_at TEXT
);
CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK(role IN ('user','assistant')),
    content TEXT NOT NULL,
    sources TEXT,
    status TEXT,
    request_id TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS messages_conv_idx ON messages(conversation_id, id);
CREATE TABLE IF NOT EXISTS request_metrics (
    request_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    created_at TEXT NOT NULL,
    status TEXT NOT NULL,
    total_ms REAL,
    retrieval_ms REAL,
    generation_ms REAL,
    guard_ms REAL,
    chunk_count INTEGER,
    top_score REAL,
    model TEXT,
    prompt_version TEXT,
    error TEXT
);
CREATE TABLE IF NOT EXISTS guardrail_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id TEXT,
    stage TEXT NOT NULL,
    rule TEXT NOT NULL,
    detail TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS eval_runs (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    top_k INTEGER NOT NULL,
    model TEXT NOT NULL,
    llm_provider TEXT NOT NULL,
    label TEXT,
    summary TEXT,
    results TEXT,
    error TEXT
);
CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id TEXT,
    rating INTEGER NOT NULL CHECK(rating BETWEEN -1 AND 1),
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS approvals (
    id TEXT PRIMARY KEY,
    question TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL,
    reviewed_at TEXT
);
"""

_lock = threading.RLock()
_initialised: set[str] = set()


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds')


def _connect() -> sqlite3.Connection:
    path = str(settings().sqlite_path)
    conn = sqlite3.connect(path, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys=ON')
    conn.execute('PRAGMA journal_mode=WAL')
    if path not in _initialised:
        conn.executescript(SCHEMA)
        cols = {r[1] for r in conn.execute('PRAGMA table_info(eval_runs)')}
        if 'dataset' not in cols:  # migration for databases created before the held-out dataset existed
            conn.execute("ALTER TABLE eval_runs ADD COLUMN dataset TEXT NOT NULL DEFAULT 'main'")
        conn.commit()
        _initialised.add(path)
    return conn


@contextmanager
def connection():
    with _lock:
        conn = _connect()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


def rows(sql: str, params=()) -> list[dict]:
    with connection() as conn:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]


def one(sql: str, params=()) -> dict | None:
    with connection() as conn:
        r = conn.execute(sql, params).fetchone()
        return dict(r) if r else None


def execute(sql: str, params=()) -> int:
    with connection() as conn:
        return conn.execute(sql, params).rowcount


def record_guardrail(stage: str, rule: str, detail: dict | str | None = None, request_id: str | None = None):
    if isinstance(detail, dict):
        detail = json.dumps(detail)
    execute('INSERT INTO guardrail_events(request_id,stage,rule,detail,created_at) VALUES (?,?,?,?,?)',
            (request_id, stage, rule, detail, now()))
