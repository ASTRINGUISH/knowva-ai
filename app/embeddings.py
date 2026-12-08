"""Local embeddings.

Default: Sentence-Transformers `BAAI/bge-small-en-v1.5` (384-dim, normalised, CPU).
A deterministic hashing embedder exists only for fast unit tests (`KNOWVA_EMBED_PROVIDER=hash`).
"""
import hashlib
import re
import threading
from functools import lru_cache

import numpy as np

from app.config import settings

# BGE recommends this instruction prefix for short retrieval queries.
BGE_QUERY_PREFIX = 'Represent this sentence for searching relevant passages: '
_lock = threading.Lock()


@lru_cache(maxsize=1)
def _model():
    from sentence_transformers import SentenceTransformer
    return SentenceTransformer(settings().embed_model, device='cpu')


def _hash_embed(text: str) -> list[float]:
    dim = settings().embed_dim
    vec = np.zeros(dim, dtype=np.float32)
    for tok in re.findall(r'[a-z0-9]+', text.lower()):
        h = int(hashlib.md5(tok.encode()).hexdigest(), 16)
        vec[h % dim] += 1.0
    n = np.linalg.norm(vec)
    return (vec / n if n else vec).tolist()


def embed_documents(texts: list[str]) -> list[list[float]]:
    if not texts:
        return []
    if settings().embed_provider == 'hash':
        return [_hash_embed(t) for t in texts]
    with _lock:
        vecs = _model().encode(texts, batch_size=32, normalize_embeddings=True, show_progress_bar=False)
    return vecs.tolist()


def embed_query(text: str) -> list[float]:
    if settings().embed_provider == 'hash':
        return _hash_embed(text)
    return embed_documents([BGE_QUERY_PREFIX + text])[0]


def cosine(a, b) -> float:
    a, b = np.asarray(a, dtype=np.float32), np.asarray(b, dtype=np.float32)
    na, nb = np.linalg.norm(a), np.linalg.norm(b)
    return float(a @ b / (na * nb)) if na and nb else 0.0


def is_loaded() -> bool:
    return _model.cache_info().currsize > 0 or settings().embed_provider == 'hash'
