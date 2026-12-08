# Optional container build (the primary, tested way to run KNOWVA AI is scripts\start.ps1 on Windows).
# Ollama runs on the host; the container reaches it through host.docker.internal.
#   docker build -t knowva-ai .
#   docker run --rm -p 127.0.0.1:8030:8000 -e KNOWVA_OLLAMA_URL=http://host.docker.internal:11434 knowva-ai
# Publishing on 127.0.0.1 keeps the app local-only (it has no authentication).
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HF_HUB_DISABLE_SYMLINKS_WARNING=1 \
    HF_HOME=/srv/.cache/huggingface
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu \
 && pip install --no-cache-dir -r requirements.txt && useradd -r -u 10001 knowva
# Bake the embedding model into the image so the container needs no download at start-up.
RUN python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('BAAI/bge-small-en-v1.5')"
COPY app ./app
COPY worker ./worker
COPY evaluation ./evaluation
COPY sample_data ./sample_data
COPY scripts ./scripts
RUN mkdir -p data logs && chown -R knowva /srv
USER knowva
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/live', timeout=4)"
CMD ["uvicorn","app.main:app","--host","0.0.0.0","--port","8000"]
