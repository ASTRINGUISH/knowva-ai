"""Runtime-tunable settings persisted in SQLite (retrieval + prompt configuration)."""
import json

from app import db
from app.config import settings

# key -> (type, min, max)
TUNABLE = {
    'top_k': (int, 1, 20),
    'min_relevance': (float, 0.0, 1.0),
    'prompt_version': (str, None, None),
    'memory_turns': (int, 0, 10),
    'llm_temperature': (float, 0.0, 1.5),
    'llm_max_tokens': (int, 64, 2048),
    'hitl_enabled': (bool, None, None),
    'keyword_weight': (float, 0.0, 1.0),
    'structured_enabled': (bool, None, None),
}


def defaults() -> dict:
    s = settings()
    return {k: getattr(s, k) for k in TUNABLE}


def get_all() -> dict:
    values = defaults()
    for r in db.rows('SELECT key,value FROM app_settings'):
        if r['key'] in TUNABLE:
            values[r['key']] = json.loads(r['value'])
    return values


def get(key: str):
    return get_all()[key]


def validate(key: str, value):
    if key not in TUNABLE:
        raise ValueError(f'Unknown setting: {key}')
    typ, lo, hi = TUNABLE[key]
    if typ is bool:
        if not isinstance(value, bool):
            raise ValueError(f'{key} must be true or false')
        return value
    try:
        value = typ(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f'{key} must be {typ.__name__}') from exc
    if lo is not None and not (lo <= value <= hi):
        raise ValueError(f'{key} must be between {lo} and {hi}')
    if key == 'prompt_version':
        from app.prompts import PROMPTS
        if value not in PROMPTS:
            raise ValueError(f'Unknown prompt version {value}. Available: {", ".join(PROMPTS)}')
    return value


def update(changes: dict) -> dict:
    clean = {k: validate(k, v) for k, v in changes.items()}
    with db.connection() as conn:
        for k, v in clean.items():
            conn.execute('INSERT INTO app_settings(key,value) VALUES (?,?) '
                         'ON CONFLICT(key) DO UPDATE SET value=excluded.value', (k, json.dumps(v)))
    return get_all()


def reset() -> dict:
    db.execute('DELETE FROM app_settings')
    return get_all()
