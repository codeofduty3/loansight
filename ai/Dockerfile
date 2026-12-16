# LoanSight AI service: FastAPI + LangGraph agents + MCP data server (stdio subprocess).
# Build from the repo root, so the image gets the shared schemas in common/:
#   docker build -f ai/Dockerfile -t loansight-ai .
# Data (the serving file and its current.json, the guidance index) is mounted at /app/var or synced
# from S3 at startup, never baked into the image, so a new release never needs a rebuild.
FROM python:3.11-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    LOANSIGHT_VAR_DIR=/app/var LOANSIGHT_RAG_DIR=/app/var/rag LOANSIGHT_HF_CACHE_DIR=/opt/hf_cache \
    LOANSIGHT_SERVING_POINTER=/app/var/serving/current.json
WORKDIR /app

COPY ai/requirements.lock .
RUN pip install -r requirements.lock

COPY common/ common/
COPY ai/pyproject.toml ai/pyproject.toml
COPY ai/loansight_ai ai/loansight_ai
RUN pip install --no-deps ./common ./ai

# Bake the embedding model into the image (no download on cold start, works offline).
RUN python -c "from loansight_ai.rag.index import FastEmbedder; FastEmbedder('BAAI/bge-small-en-v1.5', __import__('pathlib').Path('/opt/hf_cache')).embed_query('warmup')"

RUN useradd --create-home --uid 10001 app && mkdir -p /app/var && chown -R app:app /app/var /opt/hf_cache
USER app

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4).status == 200 else 1)"
CMD ["uvicorn", "loansight_ai.api.app:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
