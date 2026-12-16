"""Settings shared by the DAGs: retries, Spark submit config, failure alert."""

from __future__ import annotations

import logging
import os
from datetime import timedelta

log = logging.getLogger(__name__)

SPARK_JOBS_DIR = os.getenv("SPARK_JOBS_DIR", "/opt/airflow/spark_jobs")


def on_failure_alert(context) -> None:
    """Hook for alerts. Logs loudly; add Slack/email here if the team wants it."""
    ti = context.get("task_instance")
    log.error(
        "LOANSIGHT INGESTION FAILURE: dag=%s task=%s run=%s try=%s",
        getattr(ti, "dag_id", "?"),
        getattr(ti, "task_id", "?"),
        getattr(ti, "run_id", "?"),
        getattr(ti, "try_number", "?"),
    )


DEFAULT_ARGS = {
    "owner": "julio",
    "retries": 3,
    "retry_delay": timedelta(minutes=5),
    "retry_exponential_backoff": True,
    "max_retry_delay": timedelta(minutes=45),
    "on_failure_callback": on_failure_alert,
}


def spark_conf() -> dict[str, str]:
    """Client-mode submit from the Airflow scheduler container to the standalone cluster."""
    return {
        "spark.driver.host": os.getenv("SPARK_DRIVER_HOST", "airflow-scheduler"),
        # S104: binds inside the Docker compose network only, not a public interface.
        "spark.driver.bindAddress": "0.0.0.0",  # noqa: S104
        "spark.driver.memory": os.getenv("SPARK_DRIVER_MEMORY", "2g"),
        "spark.executor.memory": os.getenv("SPARK_EXECUTOR_MEMORY", "3g"),
        "spark.executor.cores": os.getenv("SPARK_EXECUTOR_CORES", "2"),
        # Cap each job so two quarters can run side by side on the worker.
        "spark.cores.max": os.getenv("SPARK_CORES_MAX", "2"),
        "spark.sql.files.maxPartitionBytes": "128m",
        "spark.sql.shuffle.partitions": os.getenv("SPARK_SHUFFLE_PARTITIONS", "64"),
    }
