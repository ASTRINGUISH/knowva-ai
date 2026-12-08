"""Test configuration.

All tests run against an isolated temporary data directory (SQLite, Qdrant, uploads, logs).
By default the LLM is the deterministic MOCK provider. Tests marked `live` use the real
local Ollama model and are skipped automatically when Ollama / the model is unavailable.
Embeddings are always the real BAAI/bge-small-en-v1.5 model unless KNOWVA_EMBED_PROVIDER is set.
"""
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

_TMP = Path(tempfile.mkdtemp(prefix='knowva-test-'))
os.environ['KNOWVA_DATA_DIR'] = str(_TMP / 'data')
os.environ['KNOWVA_LOG_DIR'] = str(_TMP / 'logs')
os.environ.setdefault('KNOWVA_LLM_PROVIDER', 'mock')
os.environ['KNOWVA_AUTOLOAD_SAMPLES'] = 'false'  # tests load samples explicitly
os.environ.setdefault('HF_HUB_DISABLE_SYMLINKS_WARNING', '1')

import pytest  # noqa: E402

SAMPLES = ROOT / 'sample_data'


def pytest_configure(config):
    config.addinivalue_line('markers', 'live: uses the real local Ollama LLM (skipped if unavailable)')
    if not SAMPLES.exists() or not any(SAMPLES.iterdir()):
        import subprocess
        subprocess.run([sys.executable, str(ROOT / 'scripts' / 'generate_sample_data.py')], check=True)


def pytest_sessionfinish(session, exitstatus):
    try:
        from app import vector
        vector.close()
    except Exception:
        pass
    shutil.rmtree(_TMP, ignore_errors=True)


@pytest.fixture(scope='session')
def client():
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app) as c:
        yield c


def wait_indexed(client, timeout=180):
    t0 = time.time()
    while time.time() - t0 < timeout:
        st = client.get('/api/indexing/status').json()
        if st['in_progress'] == 0:
            return st
        time.sleep(0.5)
    raise TimeoutError('indexing did not finish')


@pytest.fixture(scope='session')
def indexed(client):
    r = client.post('/api/demo/load-samples')
    assert r.status_code == 200, r.text
    st = wait_indexed(client)
    return st
