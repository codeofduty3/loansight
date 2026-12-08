"""Fannie Mae Single-Family Loan Performance -> S3 bronze.

How it watches for new data
---------------------------
The run starts daily. Its first task is a sensor (reschedule mode, so it holds no
worker slot between checks) that asks the source every FANNIE_POLL_MINUTES which
quarterly files exist and what version each has, and compares them with the
manifests in S3. As soon as a target quarter has a version that is not loaded
yet (a new release, or a quarter that was never loaded), the run continues.
After loading, the DAG triggers itself so watching resumes at once. If nothing
new appears all day, the sensor ends as "skipped" and the next daily run takes
over.

Per quarter (a mapped task group, so quarters run in parallel and one bad
quarter does not block the others):
  1. land_quarter      ask for a fresh signed link, download the zip, upload it to S3
                       exactly as downloaded, unzip to the shared volume
  2. spark_bronze      Spark: 114-field layout gate, row count, raw Parquet to S3
  3. write_manifest    size, checksum, row counts -> S3 manifest; clean local files

S3 layout (bucket and prefix from .env):
  bronze/fannie_mae/zip/release=<release>/2019Q1.zip
  bronze/fannie_mae/raw_parquet/release=<release>/quarter=2019Q1/part-*.parquet
  bronze/_manifests/fannie_mae/2019Q1.json  (+ history/)
"""

from __future__ import annotations

import json
import logging
from datetime import timedelta
from pathlib import Path

import pendulum
from airflow.providers.apache.spark.operators.spark_submit import SparkSubmitOperator
from airflow.providers.standard.operators.trigger_dagrun import TriggerDagRunOperator
from airflow.sdk import Asset, PokeReturnValue, dag, get_current_context, task, task_group

from loansight import files, manifest, storage
from loansight.airflow_common import DEFAULT_ARGS, SPARK_JOBS_DIR, spark_conf
from loansight.config import get_settings
from loansight.fannie_api import RemoteFile, get_source

log = logging.getLogger(__name__)
cfg = get_settings()
DAG_ID = "fannie_mae_bronze"
FANNIE_BRONZE = Asset(cfg.s3_uri("fannie_mae"), extra={"layer": "bronze", "source": "fannie_mae"})


@dag(
    dag_id=DAG_ID,
    schedule="@daily",
    start_date=pendulum.datetime(2026, 12, 1, tz="America/New_York"),
    catchup=False,
    max_active_runs=1,
    default_args=DEFAULT_ARGS,
    tags=["loansight", "bronze", "fannie_mae"],
    doc_md=__doc__,
)
def fannie_mae_bronze():

    @task.sensor(
        poke_interval=cfg.fannie_poll_seconds,
        timeout=int(timedelta(hours=23).total_seconds()),
        mode="reschedule",
        soft_fail=True,
        retries=0,
    )
    def wait_for_new_files() -> PokeReturnValue:
        storage.check_bucket(cfg)
        available = {f.quarter: f for f in get_source(cfg).list_files()}
        missing = [q for q in cfg.fannie_quarters if q not in available]
        if missing:
            log.info("Not offered by the source yet: %s", ", ".join(missing))
        todo = []
        for q in cfg.fannie_quarters:
            f = available.get(q)
            if not f:
                continue
            latest = manifest.read_latest(cfg, "fannie_mae", q)
            if latest and latest.get("source_version") == f.version and latest.get("status") == "ok":
                continue
            todo.append(f.to_dict())
        log.info("%d quarter(s) to load: %s", len(todo), [t["quarter"] for t in todo])
        return PokeReturnValue(is_done=bool(todo), xcom_value=todo)

    @task_group(group_id="ingest_quarter")
    def ingest_quarter(remote: dict):

        @task(max_active_tis_per_dag=2, execution_timeout=timedelta(hours=3))
        def land_quarter(remote: dict) -> dict:
            f = RemoteFile(**remote)
            release = files.safe_label(f.version)
            landing = Path(cfg.shared_dir, "landing", "fannie_mae", release, f.name)
            meta = get_source(cfg).fetch(f, landing)
            if f.size_bytes and meta["size_bytes"] != f.size_bytes:
                raise RuntimeError(f"{f.name}: got {meta['size_bytes']} bytes, source listed {f.size_bytes}")
            zip_key = cfg.key("fannie_mae", "zip", f"release={release}", f.name)
            storage.upload_file(
                cfg, str(landing), zip_key, metadata={"sha256": meta["sha256"], "source-version": f.version}
            )
            staging = Path(cfg.shared_dir, "staging", "fannie_mae", release, f.quarter)
            members = files.unzip(landing, staging)
            return {
                "quarter": f.quarter,
                "release": release,
                "source_version": f.version,
                "file_name": f.name,
                "zip_s3_uri": f"s3://{cfg.s3_bucket}/{zip_key}",
                "zip_size_bytes": meta["size_bytes"],
                "zip_sha256": meta["sha256"],
                "landing_path": str(landing),
                "staging_dir": str(staging),
                "members": [Path(m).name for m in members],
                "parquet_s3a_uri": cfg.s3a_uri(
                    "fannie_mae", "raw_parquet", f"release={release}", f"quarter={f.quarter}"
                ),
                "metrics_path": str(staging.parent / f"_metrics_{f.quarter}.json"),
            }

        @task
        def spark_args(landed: dict) -> list[str]:
            return [
                "--input-dir",
                landed["staging_dir"],
                "--quarter",
                landed["quarter"],
                "--release",
                landed["release"],
                "--output",
                landed["parquet_s3a_uri"],
                "--metrics-out",
                landed["metrics_path"],
                "--expected-fields",
                str(cfg.fannie_expected_fields),
            ]

        @task(outlets=[FANNIE_BRONZE])
        def write_manifest(landed: dict) -> dict:
            metrics = json.loads(Path(landed["metrics_path"]).read_text())
            if metrics.get("status") != "ok":
                raise RuntimeError(f"Spark checks failed for {landed['quarter']}: {metrics}")
            ctx = get_current_context()
            body = {
                **{
                    k: landed[k]
                    for k in (
                        "quarter",
                        "release",
                        "source_version",
                        "file_name",
                        "zip_s3_uri",
                        "zip_size_bytes",
                        "zip_sha256",
                        "members",
                    )
                },
                "raw_parquet_s3_uri": landed["parquet_s3a_uri"].replace("s3a://", "s3://", 1),
                "row_count": metrics["row_count"],
                "field_count": metrics["expected_fields"],
                "field_count_profile": metrics["field_count_profile"],
                "status": "ok",
                "dag_run_id": ctx["run_id"],
            }
            uri = manifest.write(cfg, "fannie_mae", landed["quarter"], landed["release"], body)
            if not cfg.keep_local_files:
                for p in (landed["landing_path"], landed["staging_dir"], landed["metrics_path"]):
                    files.remove(p)
            log.info("Manifest written: %s", uri)
            return body

        landed = land_quarter(remote)
        bronze = SparkSubmitOperator(
            task_id="spark_bronze",
            conn_id="spark_default",
            application=f"{SPARK_JOBS_DIR}/bronze_fannie_mae.py",
            py_files=f"{SPARK_JOBS_DIR}/common.py",
            name="bronze_fannie_mae",
            conf=spark_conf(),
            application_args=spark_args(landed),
            execution_timeout=timedelta(hours=3),
            retries=1,  # a failed layout gate will not fix itself; one retry covers cluster hiccups
        )
        bronze >> write_manifest(landed)

    new_files = wait_for_new_files()
    loaded = ingest_quarter.expand(remote=new_files)

    # Go straight back to watching after a successful load.
    loaded >> TriggerDagRunOperator(
        task_id="resume_watching", trigger_dag_id=DAG_ID, wait_for_completion=False
    )


fannie_mae_bronze()
