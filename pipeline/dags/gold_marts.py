"""Gold: business-ready marts built from the silver train_stack.

Data-aware DAG: it has no cron schedule — it runs automatically whenever the
train_stack DAG updates the TRAIN_STACK asset (the silver parquet folder),
the same pattern the bronze DAGs use. It can also be triggered by hand.

One Spark job (spark_gold_marts) reads the silver file and writes ONE final,
business-ready parquet file under <shared>/samples/gold/: codes decoded to
glossary text ('P' -> 'Purchase'), plain-English column names (orig_upb ->
loan_amount), and engineered credit/LTV/DTI buckets. Read it with DuckDB:
read_parquet('.../samples/gold/*.parquet').
"""

from __future__ import annotations

import json
import logging
from datetime import timedelta
from pathlib import Path

import pendulum
from airflow.providers.apache.spark.operators.spark_submit import SparkSubmitOperator
from airflow.sdk import Asset, dag, task

from loansight.airflow_common import DEFAULT_ARGS, SPARK_JOBS_DIR, spark_conf
from loansight.config import get_settings

log = logging.getLogger(__name__)
cfg = get_settings()
DAG_ID = "gold_marts"

SAMPLES = Path(cfg.shared_dir, "samples")
# Must match the outlet declared in dags/train_stack.py.
TRAIN_STACK_ASSET = Asset("file:///opt/shared/samples/train_stack_spark")


@dag(
    dag_id=DAG_ID,
    schedule=[TRAIN_STACK_ASSET],  # runs whenever train_stack publishes new silver data
    start_date=pendulum.datetime(2026, 12, 1, tz="America/New_York"),
    catchup=False,
    max_active_runs=1,
    default_args=DEFAULT_ARGS,
    tags=["loansight", "gold", "marts"],
    doc_md=__doc__,
)
def gold_marts():

    build = SparkSubmitOperator(
        task_id="spark_gold_marts",
        conn_id="spark_default",
        application=f"{SPARK_JOBS_DIR}/gold_marts.py",
        py_files=f"{SPARK_JOBS_DIR}/common.py",
        name="gold_marts",
        conf=spark_conf(),
        application_args=[
            "--input",
            str(SAMPLES / "train_stack_spark"),
            "--output",
            str(SAMPLES / "gold"),
            "--metrics-out",
            str(SAMPLES / "_gold_metrics.json"),
        ],
        execution_timeout=timedelta(hours=1),
        retries=1,
    )

    @task
    def report() -> dict:
        metrics = json.loads((SAMPLES / "_gold_metrics.json").read_text())
        if metrics.get("status") != "ok":
            raise RuntimeError(f"gold_marts failed: {metrics}")
        log.info("gold file: %s rows", metrics["row_count"])
        return metrics

    @task
    def publish_to_s3(metrics: dict) -> dict:
        from loansight import storage

        uris = storage.sync_dir(cfg, str(SAMPLES / "gold"), cfg.path("gold/loans"))
        manifest = storage.put_json(cfg, cfg.path("gold/_manifests/loans.json"), metrics)
        log.info("published gold file + %s", manifest)
        return {"files": uris, "manifest": manifest}

    build >> publish_to_s3(report())


gold_marts()
