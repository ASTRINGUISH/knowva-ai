"""Local observability: structured JSONL traces + SQLite request metrics.

Traces stay on the local machine.
Each request gets a request_id; spans record durations of guard / retrieval / generation / validation.
Question text is logged truncated (first 200 chars) for debugging; answers are not logged in full.
"""
import json
import logging
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from functools import wraps

from app.config import settings

log = logging.getLogger('knowva')
_file_lock = threading.Lock()


def new_request_id() -> str:
    return uuid.uuid4().hex[:16]


CONTENT_FIELDS = ('question', 'raw_answer')


def _redact(event: dict) -> dict:
    """With KNOWVA_TRACE_CONTENT=false, question/answer text is replaced by its length and a short hash."""
    import hashlib
    out = dict(event)
    for k in CONTENT_FIELDS:
        if isinstance(out.get(k), str):
            v = out[k]
            out[k] = {'chars': len(v), 'sha256': hashlib.sha256(v.encode('utf-8')).hexdigest()[:12]}
    return out


def write_event(event: dict):
    event = {'ts': datetime.now(timezone.utc).isoformat(timespec='milliseconds'), **event}
    if not settings().trace_content:
        event = _redact(event)
    line = json.dumps(event, default=str, ensure_ascii=False)
    with _file_lock:
        with open(settings().trace_file, 'a', encoding='utf-8') as f:
            f.write(line + '\n')


class Trace:
    """Collects span timings for one request and flushes them to JSONL."""

    def __init__(self, kind: str, request_id: str | None = None, **attrs):
        self.request_id = request_id or new_request_id()
        self.kind = kind
        self.attrs = dict(attrs)
        self.spans: dict[str, float] = {}
        self.start = time.perf_counter()
        self.error: str | None = None

    @contextmanager
    def span(self, name: str):
        t0 = time.perf_counter()
        try:
            yield
        finally:
            self.spans[name] = round(self.spans.get(name, 0) + (time.perf_counter() - t0) * 1000, 2)

    def set(self, **attrs):
        self.attrs.update(attrs)

    @property
    def total_ms(self) -> float:
        return round((time.perf_counter() - self.start) * 1000, 2)

    def finish(self, status: str = 'ok') -> dict:
        event = {'request_id': self.request_id, 'kind': self.kind, 'status': status,
                 'total_ms': self.total_ms, 'spans_ms': self.spans, **self.attrs}
        if self.error:
            event['error'] = self.error
        try:
            write_event(event)
        except Exception:  # logging must never break a request
            log.exception('Failed to write trace')
        return event


def read_traces(limit: int = 200, kind: str | None = None) -> list[dict]:
    path = settings().trace_file
    if not path.exists():
        return []
    with _file_lock:
        lines = path.read_text(encoding='utf-8').splitlines()
    out = []
    for line in reversed(lines):
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if kind and ev.get('kind') != kind:
            continue
        out.append(ev)
        if len(out) >= limit:
            break
    return out


def timed(name: str):
    """Decorator that logs function duration as a standalone event (used for ingestion)."""
    def deco(fn):
        @wraps(fn)
        def wrapper(*a, **kw):
            t0 = time.perf_counter()
            status = 'ok'
            try:
                return fn(*a, **kw)
            except Exception:
                status = 'error'
                raise
            finally:
                write_event({'kind': name, 'status': status, 'total_ms': round((time.perf_counter() - t0) * 1000, 2)})
        return wrapper
    return deco


def configure_logging():
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s %(message)s')
