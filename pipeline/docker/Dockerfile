# One image for every service: Airflow (api-server, scheduler, dag-processor)
# and the Spark standalone master/worker. Same Python + same PySpark everywhere,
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
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir "apache-airflow==${AIRFLOW_VERSION}" -r /tmp/requirements.txt \
      --constraint "https://raw.githubusercontent.com/apache/airflow/constraints-${AIRFLOW_VERSION}/constraints-${PYTHON_VERSION}.txt" \
 && python -c "import os, pyspark; print(os.path.dirname(pyspark.__file__))" > /tmp/spark_home

# hadoop-aws + AWS SDK jars matching PySpark's Hadoop version (for s3a://).
COPY docker/fetch_s3a_jars.py /tmp/fetch_s3a_jars.py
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
    PYTHONPATH=/opt/airflow/src
USER airflow
