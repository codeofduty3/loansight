# Build from the repo root:  docker build -f app/Dockerfile -t loansight-app .
# The Streamlit app, one container per environment on the API instance, behind Caddy
# (infra/templates/api-cloud-init.sh.tftpl). It has no secrets of its own: start.sh writes
# secrets.toml on the instance from Parameter Store and mounts it read-only at
# /srv/app/.streamlit/secrets.toml. Never copy a secrets.toml into the image (.dockerignore drops it).
FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /srv/app

COPY app/requirements.txt requirements.txt
RUN pip install -r requirements.txt \
 && useradd --system --create-home --uid 10001 loansight

COPY app/ ./
RUN rm -f .streamlit/secrets.toml
USER loansight

EXPOSE 8501
# /_stcore/health answers "ok" once the server is up; it doesn't call the API, so a down API
# doesn't fail a deploy of the app.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
  CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://localhost:8501/_stcore/health', timeout=4)"]
# .streamlit/config.toml (headless, no usage stats) comes in with app/.
CMD ["streamlit", "run", "Home.py", "--server.port=8501", "--server.address=0.0.0.0"]
