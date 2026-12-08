"""KNOWVA AI configuration.

Static settings come from environment variables / `.env` (pydantic-settings).
A small set of *runtime-tunable* settings (retrieval and prompt options) can be
changed from the UI / API; they are persisted in SQLite and layered on top of
these defaults by `app.runtime_settings`.
"""
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[1]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=str(ROOT / '.env'), env_prefix='KNOWVA_', extra='ignore')

    app_name: str = 'KNOWVA AI'
    environment: str = 'local'

    # Storage (all local)
    data_dir: Path = ROOT / 'data'
    log_dir: Path = ROOT / 'logs'
    max_upload_bytes: int = 20 * 1024 * 1024

    # Local LLM (Ollama)
    ollama_url: str = 'http://127.0.0.1:11434'
    llm_model: str = 'qwen2.5:3b'
    llm_timeout_seconds: float = 180.0
    llm_temperature: float = 0.0  # deterministic, reproducible answers
    llm_max_tokens: int = 512
    llm_provider: str = 'ollama'  # 'ollama' or 'mock' (deterministic, used by unit tests)

    # Local embeddings
    embed_model: str = 'BAAI/bge-small-en-v1.5'
    embed_dim: int = 384
    embed_provider: str = 'sentence-transformers'  # or 'hash' (fast deterministic, tests only)

    # Vector store
    qdrant_collection: str = 'knowva_chunks'

    # Chunking
    chunk_size: int = 900
    chunk_overlap: int = 150
    table_rows_per_chunk: int = 8

    # Retrieval defaults (overridable at runtime)
    top_k: int = 5
    min_relevance: float = 0.50
    prompt_version: str = 'v4'
    memory_turns: int = 4

    # Guardrails
    max_question_chars: int = 2000
    hitl_enabled: bool = False
    keyword_weight: float = 0.15       # hybrid re-ranking: dense score + weight * keyword overlap
    structured_enabled: bool = True    # pandas aggregation for CSV/XLSX/JSON questions
    trace_content: bool = True         # false: traces keep only length + hash of questions/answers
    autoload_samples: bool = True      # index ./sample_data automatically when the knowledge base is empty

    @property
    def upload_dir(self) -> Path:
        return self.data_dir / 'uploads'

    @property
    def qdrant_path(self) -> Path:
        return self.data_dir / 'qdrant'

    @property
    def sqlite_path(self) -> Path:
        return self.data_dir / 'knowva.db'

    @property
    def trace_file(self) -> Path:
        return self.log_dir / 'traces.jsonl'

    def ensure_dirs(self) -> None:
        for p in (self.data_dir, self.upload_dir, self.qdrant_path, self.log_dir):
            p.mkdir(parents=True, exist_ok=True)


@lru_cache
def settings() -> Settings:
    s = Settings()
    s.ensure_dirs()
    return s
