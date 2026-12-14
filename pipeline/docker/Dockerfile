# One image for every service: Airflow (api-server, scheduler, dag-processor)
# and the Spark standalone master/worker. Build from the repo root:
#   docker build -f pipeline/docker/Dockerfile -t loansight-pipeline .
# The image holds the code and the Compose file, so a server runs it with no checkout
# (infra/processing.tf). Locally, docker-compose.override.yml mounts the code over it.
# Same Python + same PySpark everywhere,
# so the Spark driver (in the scheduler) and executors (in the worker) match.
ARG AIRFLOW_VERSION=3.1.7
ARG PYTHON_VERSION=3.11
FROM apache/airflow:${AIRFLOW_VERSION}-python${PYTHON_VERSION}
ARG AIRFLOW_VERSION
ARG PYTHON_VERSION

USER root
# Java for Spark 4.x (Debian's default JRE: 17 on bookworm, 21 on trixie; both supported).
# JAVA_HOME is linked in an arch-independent way (Intel or Apple Silicon).
RUN apt-get update \
 && apt-get install -y --no-install-recommends default-jre-headless procps \
 && rm -rf /var/lib/apt/lists/* \
 && ln -s "$(dirname "$(dirname "$(readlink -f "$(command -v java)")")")" /opt/java
ENV JAVA_HOME=/opt/java

USER airflow
COPY pipeline/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir "apache-airflow==${AIRFLOW_VERSION}" -r /tmp/requirements.txt \
      --constraint "https://raw.githubusercontent.com/apache/airflow/constraints-${AIRFLOW_VERSION}/constraints-${PYTHON_VERSION}.txt" \
 && python -c "import os, pyspark; print(os.path.dirname(pyspark.__file__))" > /tmp/spark_home

# The guidance-index embedding model (ai/loansight_ai/config.py, embedding_model), baked in so
# rag_refresh never downloads it at run time: the daily run is the same offline on every boot.
ENV LOANSIGHT_HF_CACHE_DIR=/opt/airflow/hf_cache
RUN python -c "from fastembed import TextEmbedding; TextEmbedding('BAAI/bge-small-en-v1.5', cache_dir='/opt/airflow/hf_cache')"

# hadoop-aws + AWS SDK jars matching PySpark's Hadoop version (for s3a://).
COPY pipeline/docker/fetch_s3a_jars.py /tmp/fetch_s3a_jars.py
RUN python /tmp/fetch_s3a_jars.py /tmp/s3a-jars

USER root
RUN ln -s "$(cat /tmp/spark_home)" /opt/spark \
 && cp /tmp/s3a-jars/*.jar /opt/spark/jars/ \
 && chmod +x /opt/spark/bin/* \
 && mkdir -p /opt/shared && chown airflow:0 /opt/shared \
 && rm -rf /tmp/s3a-jars /tmp/fetch_s3a_jars.py

ENV SPARK_HOME=/opt/spark \
    PYSPARK_PYTHON=python \
    SPARK_WORKER_DIR=/tmp/spark-work \
    SPARK_LOCAL_DIRS=/tmp/spark-local \
    PYTHONPATH=/opt/airflow/src:/opt/airflow/common:/opt/airflow/ai:/opt/airflow/risk
USER airflow

# The code, last so a code change doesn't rebuild the layers above.
COPY --chown=airflow:0 common/loansight_common /opt/airflow/common/loansight_common
# Only the ai package source: daily_run's rag_refresh imports loansight_ai.rag
# (its LLM modules are never imported here, so their dependencies aren't installed).
COPY --chown=airflow:0 ai/loansight_ai /opt/airflow/ai/loansight_ai
# Only the risk package source: the D7 risk tasks import loansight_risk
# (its analysis/ scripts are never imported here).
COPY --chown=airflow:0 risk/loansight_risk /opt/airflow/risk/loansight_risk
COPY --chown=airflow:0 pipeline/src /opt/airflow/src
COPY --chown=airflow:0 pipeline/spark_jobs /opt/airflow/spark_jobs
COPY --chown=airflow:0 pipeline/dags /opt/airflow/dags
# What a server needs to run the stack: the processing instance copies these out of the image.
COPY pipeline/docker-compose.yaml pipeline/.env.example /opt/loansight-pipeline/
ARG GIT_SHA=unknown
ENV LOANSIGHT_PIPELINE_SHA=${GIT_SHA}
