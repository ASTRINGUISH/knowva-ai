"""Local LLM client for Ollama.

`KNOWVA_LLM_PROVIDER=mock` swaps in a deterministic extractive responder that is used
ONLY by the mocked unit tests; it is clearly reported as `mock` in every response and metric.
"""
import re

import httpx

from app.config import settings


class LLMError(RuntimeError):
    pass


def model_name() -> str:
    s = settings()
    return 'mock-extractive' if s.llm_provider == 'mock' else s.llm_model


def health() -> dict:
    s = settings()
    if s.llm_provider == 'mock':
        return {'reachable': True, 'provider': 'mock', 'model': model_name(), 'model_available': True, 'models': []}
    try:
        r = httpx.get(f'{s.ollama_url}/api/tags', timeout=3)
        r.raise_for_status()
        models = [m['name'] for m in r.json().get('models', [])]
        available = s.llm_model in models or f'{s.llm_model}:latest' in models
        return {'reachable': True, 'provider': 'ollama', 'url': s.ollama_url, 'model': s.llm_model,
                'model_available': available, 'models': models}
    except Exception as exc:
        return {'reachable': False, 'provider': 'ollama', 'url': s.ollama_url, 'model': s.llm_model,
                'model_available': False, 'models': [], 'error': f'{type(exc).__name__}: {exc}'}


def generate(system: str, user: str, temperature: float | None = None, max_tokens: int | None = None) -> str:
    s = settings()
    if s.llm_provider == 'mock':
        return _mock_answer(user)
    payload = {
        'model': s.llm_model,
        'messages': [{'role': 'system', 'content': system}, {'role': 'user', 'content': user}],
        'stream': False,
        'options': {'temperature': s.llm_temperature if temperature is None else temperature,
                    'num_predict': max_tokens or s.llm_max_tokens, 'num_ctx': 4096},
        'keep_alive': '30m',
    }
    try:
        r = httpx.post(f'{s.ollama_url}/api/chat', json=payload, timeout=s.llm_timeout_seconds)
    except httpx.HTTPError as exc:
        raise LLMError(f'Ollama is not reachable at {s.ollama_url}: {exc}') from exc
    if r.status_code != 200:
        raise LLMError(f'Ollama error {r.status_code}: {r.text[:300]}')
    return r.json().get('message', {}).get('content', '').strip()


def _mock_answer(user_prompt: str) -> str:
    """Deterministic extractive answer: picks the evidence sentence with most question-word overlap."""
    q = re.search(r'QUESTION:\s*(.*)', user_prompt)
    question = q.group(1) if q else ''
    ev = re.search(r'<<<EVIDENCE\n(.*)\nEVIDENCE>>>', user_prompt, re.S)
    if not ev or not ev.group(1).strip():
        return 'INSUFFICIENT_EVIDENCE'
    qwords = {w for w in re.findall(r'[a-z0-9]+', question.lower()) if len(w) > 3}
    best, best_score = None, 0
    for m in re.finditer(r'\[(\d+)\][^\n]*\n(.*?)(?=\n\[\d+\]|\Z)', ev.group(1), re.S):
        idx, body = m.group(1), m.group(2)
        for sent in re.split(r'(?<=[.!?])\s+|\n', body):
            if sent.lstrip().startswith(('#', '>')):
                continue  # skip markdown headings / quotes
            words = set(re.findall(r'[a-z0-9]+', sent.lower()))
            score = len(qwords & words) + (0.5 if re.search(r'\d', sent) else 0)
            if score > best_score and len(sent.strip()) > 10:
                best, best_score = f'{sent.strip()} [{idx}]', score
    return best if best and best_score >= 1 else 'INSUFFICIENT_EVIDENCE'
