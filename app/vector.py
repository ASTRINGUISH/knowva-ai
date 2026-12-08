"""Qdrant local persistent vector store.

Runs embedded in the API process (`QdrantClient(path=...)`), persisting to `data/qdrant/`.
No Qdrant server or cloud account is required.
"""
import threading
import uuid

from qdrant_client import QdrantClient
from qdrant_client.http import models as qm

from app.config import settings

_lock = threading.RLock()
_client: QdrantClient | None = None
_client_path: str | None = None


def client() -> QdrantClient:
    global _client, _client_path
    s = settings()
    with _lock:
        if _client is None or _client_path != str(s.qdrant_path):
            if _client is not None:
                _client.close()
            _client = QdrantClient(path=str(s.qdrant_path))
            _client_path = str(s.qdrant_path)
            _ensure_collection(_client)
        return _client


def close():
    global _client, _client_path
    with _lock:
        if _client is not None:
            _client.close()
        _client, _client_path = None, None


def _ensure_collection(c: QdrantClient):
    s = settings()
    if not c.collection_exists(s.qdrant_collection):
        c.create_collection(s.qdrant_collection,
                            vectors_config=qm.VectorParams(size=s.embed_dim, distance=qm.Distance.COSINE))
    # Payload indexes are a no-op in local mode; metadata filtering still works via query_filter.


def point_id(document_id: str, chunk_index: int) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f'{document_id}:{chunk_index}'))


def upsert(records: list[dict]):
    """records: [{'id','vector','payload'}]"""
    pts = [qm.PointStruct(id=r['id'], vector=r['vector'], payload=r['payload']) for r in records]
    with _lock:
        for i in range(0, len(pts), 128):
            client().upsert(settings().qdrant_collection, points=pts[i:i + 128], wait=True)


def _filter(filters: dict | None):
    if not filters:
        return None
    must = []
    for key in ('document_id', 'file_type', 'category'):
        val = filters.get(key)
        if not val:
            continue
        vals = val if isinstance(val, list) else [val]
        must.append(qm.FieldCondition(key=key, match=qm.MatchAny(any=vals)))
    return qm.Filter(must=must) if must else None


def search(vector: list[float], limit: int = 5, filters: dict | None = None) -> list[dict]:
    with _lock:
        res = client().query_points(settings().qdrant_collection, query=vector, limit=limit,
                                    query_filter=_filter(filters), with_payload=True)
    return [{'id': str(p.id), 'score': float(p.score), 'payload': p.payload or {}} for p in res.points]


def delete_document(document_id: str):
    with _lock:
        client().delete(settings().qdrant_collection, points_selector=qm.FilterSelector(filter=qm.Filter(
            must=[qm.FieldCondition(key='document_id', match=qm.MatchValue(value=document_id))])), wait=True)


def count(document_id: str | None = None) -> int:
    with _lock:
        flt = _filter({'document_id': document_id}) if document_id else None
        return client().count(settings().qdrant_collection, count_filter=flt, exact=True).count
