"""Silver: model-ready train_stack from the 20% Fannie Mae samples + HMDA MSA join.

Manual-trigger DAG (schedule=None). Three steps:
  1. sample_quarters      loads each target quarter via the Fannie Mae API;
                          FANNIE_SAMPLE_PCT in .env keeps a percentage of loans
                          (default 100 = all loans; set 20 for fast local tests);
                          skips quarters already loaded, deletes the full files after.
  2. fetch_hmda_rates     prior-year denial rate per (msa, state, orig-year) from the
                          CFPB aggregation API (parent > divisions > state fallback),
                          cached; writes one small rates CSV.
  3. spark_train_stack    Spark job: origination features + 36-month default label
                          + HMDA join, trimmed to TRAIN_STACK_COLUMNS; writes the
                          train_stack parquet and a metrics JSON.

After the report, publish_to_s3 copies the silver parquet + metrics to
s3://<bucket>/<S3_ROOT>/silver/train_stack/ so teammates can read it from the bucket.

Settings (in .env): TRAIN_STACK_QUARTERS, TRAIN_STACK_COLUMNS.
Output: <shared>/samples/train_stack_spark/*.parquet (read it with DuckDB:
read_parquet('.../train_stack_spark/*.parquet')).

On success it updates the TRAIN_STACK asset, which triggers the gold_marts DAG.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import timedelta
from pathlib import Path

import pendulum
from airflow.providers.apache.spark.operators.spark_submit import SparkSubmitOperator
from airflow.sdk import Asset, dag, task

from loansight.airflow_common import DEFAULT_ARGS, SPARK_JOBS_DIR, spark_conf
from loansight.config import expand_quarters, get_settings

log = logging.getLogger(__name__)
cfg = get_settings()
DAG_ID = "train_stack"

QUARTERS = expand_quarters(os.getenv("TRAIN_STACK_QUARTERS", "2019Q1,2019Q2,2020Q1,2021Q1"))
# 100 = keep every loan (the real project); lower it (e.g. 20) for fast local tests.
SAMPLE_PCT = int(os.getenv("FANNIE_SAMPLE_PCT", "100"))
# Only columns the model uses (the prototype's model_oot.py feature lists);
# vintage/in_pop/y are always kept for the split and label.
COLUMNS = os.getenv(
    "TRAIN_STACK_COLUMNS",
    "loan_id,orig_rate,orig_upb,term,credit_score,co_credit_score,n_borrowers,"
    "ltv,ocltv,dti,units,mi_pct,"
    "fthb,purpose,ptype,occ,channel,amort,prepay_pen,special,"
    "state,hmda_denial_rate,hmda_source",
)
SAMPLES = Path(cfg.shared_dir, "samples")
# Updated when a new silver file lands; the gold_marts DAG is scheduled on it.
TRAIN_STACK_ASSET = Asset(
    "file:///opt/shared/samples/train_stack_spark", extra={"layer": "silver", "source": "train_stack"}
)


@dag(
    dag_id=DAG_ID,
    schedule=None,  # run on demand: samples and the stack are rebuilt only when asked
    start_date=pendulum.datetime(2026, 12, 1, tz="America/New_York"),
    catchup=False,
    max_active_runs=1,
    default_args=DEFAULT_ARGS,
    tags=["loansight", "silver", "train"],
    doc_md=__doc__,
)
def train_stack():

    @task(execution_timeout=timedelta(hours=3))
    def sample_quarters() -> str:
        from loansight import sample_fannie
        from loansight.fannie_api import FannieMaeApiSource

        out_dir = SAMPLES / "fannie_mae"
        out_dir.mkdir(parents=True, exist_ok=True)
        work = Path(cfg.shared_dir, "staging", "fannie_sample")
        api = None
        for q in QUARTERS:
            if (out_dir / f"{q}_sample.parquet").exists():
                log.info("%s: sample exists, skipping", q)
                continue
            api = api or FannieMaeApiSource(cfg)
            row = sample_fannie.sample_quarter(api, q, out_dir, work, pct=SAMPLE_PCT)
            if row:
                sample_fannie.append_manifest(out_dir, row)
        return str(out_dir)

    @task(execution_timeout=timedelta(hours=2))
    def fetch_hmda_rates(samples_dir: str) -> str:
        import duckdb

        from loansight.hmda_aggregates import write_rates_csv

        triples = (
            duckdb.connect()
            # S608: samples_dir is a local path from the upstream task, never user input.
            .execute(
                f"""
            SELECT DISTINCT lpad(trim(f32), 5, '0') AS msa, f31 AS state,
                   try_cast(substr(f14, 3, 4) AS INT) AS oy
            FROM read_parquet('{samples_dir}/*_sample.parquet')"""  # noqa: S608
            )
            .fetchall()
        )
        out_csv = SAMPLES / "hmda_raw" / "hmda_rates.csv"
        n = write_rates_csv(
            SAMPLES / "hmda_raw" / "hmda_aggregates.jsonl",
            [(m or "00000", s, o) for m, s, o in triples],
            out_csv,
        )
        log.info("wrote %d (msa, state, oy) rate rows -> %s", n, out_csv)
        return str(out_csv)

    @task(outlets=[TRAIN_STACK_ASSET])
    def report() -> dict:
        metrics = json.loads((SAMPLES / "_train_stack_metrics.json").read_text())
        if metrics.get("status") != "ok":
            raise RuntimeError(f"train_stack failed: {metrics}")
        log.info("train_stack: %s loans; by vintage: %s", metrics["row_count"], metrics["by_vintage"])
        return metrics

    @task
    def publish_to_s3(metrics: dict) -> dict:
        from loansight import storage

        uris = storage.sync_dir(cfg, str(SAMPLES / "train_stack_spark"), cfg.path("silver/train_stack"))
        manifest = storage.put_json(cfg, cfg.path("silver/_manifests/train_stack.json"), metrics)
        log.info("published %d silver files + %s", len(uris), manifest)
        return {"files": uris, "manifest": manifest}

    samples_dir = sample_quarters()
    rates_csv = fetch_hmda_rates(samples_dir)
    build = SparkSubmitOperator(
        task_id="spark_train_stack",
        conn_id="spark_default",
        application=f"{SPARK_JOBS_DIR}/train_stack.py",
        py_files=f"{SPARK_JOBS_DIR}/common.py",
        name="train_stack",
        conf=spark_conf(),
        application_args=[
            "--samples-dir",
            str(SAMPLES / "fannie_mae"),
            "--rates-csv",
            str(SAMPLES / "hmda_raw" / "hmda_rates.csv"),
            "--output",
            str(SAMPLES / "train_stack_spark"),
            "--metrics-out",
            str(SAMPLES / "_train_stack_metrics.json"),
            "--columns",
            COLUMNS,
        ],
        execution_timeout=timedelta(hours=2),
        retries=1,
    )
    rates_csv >> build >> publish_to_s3(report())


train_stack()
