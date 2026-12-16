# Build from the repo root:  docker build -f api/Dockerfile -t loansight-api .
# One image for the API and the agents behind /ask and /explain (ai/), as in proposal 5.5.
FROM python:3.11-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    LOANSIGHT_HF_CACHE_DIR=/opt/hf_cache
WORKDIR /srv

# The agents' pinned dependencies first (litellm is pinned exactly), so this layer is cached.
COPY ai/requirements.lock ai/requirements.lock
RUN pip install -r ai/requirements.lock

COPY common/ common/
COPY ai/pyproject.toml ai/pyproject.toml
COPY ai/loansight_ai/ ai/loansight_ai/
COPY api/ api/
RUN pip install ./common ./ai ./api \
 && useradd --system --create-home --uid 10001 loansight

# The guidance index's embedding model, in the image: no download when the first question comes in.
RUN python -c "from pathlib import Path; from loansight_ai.rag.index import FastEmbedder; FastEmbedder('BAAI/bge-small-en-v1.5', Path('/opt/hf_cache')).embed_query('warmup')" \
 && chown -R loansight /opt/hf_cache
USER loansight
# DuckDB's httpfs, in the user's ~/.duckdb: /loans reads a loan that isn't on the list from gold in S3.
RUN python -c "import duckdb; duckdb.connect().execute('INSTALL httpfs')"

EXPOSE 8000
# Healthy when /health answers 200 or 503: a 503 (no serving file yet) is the pipeline's to fix, not a
# failed deploy, and /health still reports it (api/scripts/healthcheck.py).
HEALTHCHECK --interval=30s --timeout=5s CMD ["python", "/srv/api/scripts/healthcheck.py"]
CMD ["uvicorn", "loansight_api.main:app", "--host", "0.0.0.0", "--port", "8000"]
