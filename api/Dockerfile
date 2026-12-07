# Build from the repo root:  docker build -f api/Dockerfile -t loansight-api .
FROM python:3.11-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /srv

COPY common/ common/
COPY api/ api/
RUN pip install ./common ./api \
 && useradd --system --uid 10001 loansight
USER loansight

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health').status==200 else 1)"
CMD ["uvicorn", "loansight_api.main:app", "--host", "0.0.0.0", "--port", "8000"]
