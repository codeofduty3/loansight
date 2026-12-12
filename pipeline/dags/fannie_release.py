"""Fannie Mae release ingestion: detect a new release, download every quarter,
load silver.

The design (proposal 5.3, DAG `fannie_release`): the API offers only the
latest release, and every quarterly zip in it is rewritten at each release, so
a run downloads every acquisition quarter from 2019 Q1 to the newest one.
Silver then keeps only what is new (reconcile_months, inside the Spark job).
Later issues add the gold tasks between silver and manifest.

Tasks
-----
detect_release   ShortCircuitOperator. Asks the source what release is live and
                 compares it with manifests/latest.json. Same release -> the run
                 ends here (about 12 weeks in 13).
list_quarters    Orders the quarters 2019Q1 ... newest and fails on a hole.
download_zip     Mapped per quarter, at most two at a time. Each try asks the
                 API for a fresh signed link (links expire in about an hour),
                 streams the zip to the shared volume, counts rows, and uploads
                 it to bronze/fannie_mae/zip/{release}/{yyyyQq}.zip. The local
                 zip stays for the silver job; cleanup_local removes it.
gate_layout      Mapped per quarter. Streams the zip's first lines (no extract)
                 and picks the layout from layouts.yaml by field count. A count
                 with no match fails the quarter with "new layout: map it in
                 layouts.yaml" before anything is loaded.
spark_to_silver  Mapped per quarter, at most two at a time (one unzipped
                 quarter can be ~26 GB, see docs/operations.md). Extracts the
                 zip, types the fields, runs reconcile_months and dq_silver,
                 and moves the quarter into silver/fannie_performance and
                 silver/fannie_origination only after the checks pass.
write_manifest   manifests/{release}.json (per quarter: file, size, SHA-256,
                 row count, and the silver job's results), then points
                 manifests/latest.json at it.
cleanup_local    Mapped per quarter, runs whatever happened (all_done), so the
                 disk does not fill with zips and extracted files.

Runs daily until the weekly_run controller DAG exists to trigger it; the
short circuit makes the idle runs free. One run at a time (max_active_runs=1).
"""

from __future__ import annotations

import json
import logging
from datetime import timedelta
from pathlib import Path

import pendulum
from airflow.providers.apache.spark.operators.spark_submit import SparkSubmitOperator
from airflow.sdk import Asset, dag, get_current_context, task

from loansight import files, layout_gate, release, storage
from loansight.airflow_common import DEFAULT_ARGS, SPARK_JOBS_DIR, spark_conf
from loansight.config import get_settings
from loansight.fannie_api import get_source

log = logging.getLogger(__name__)
cfg = get_settings()
DAG_ID = "fannie_release"
FANNIE_BRONZE = Asset(cfg.s3_uri("fannie_mae"), extra={"layer": "bronze", "source": "fannie_mae"})
FANNIE_SILVER = Asset(
    f"s3://{cfg.s3_bucket}/{cfg.path(cfg.silver_prefix, 'fannie_performance')}",
    extra={"layer": "silver", "source": "fannie_mae"},
)
LAYOUTS = f"{SPARK_JOBS_DIR}/layouts.yaml"


def _staging(release_id: str) -> Path:
    return Path(cfg.shared_dir, "staging", "fannie_mae", release_id)


def _metrics_path(release_id: str, quarter: str) -> Path:
    return _staging(release_id) / f"_silver_{quarter}.json"


@dag(
    dag_id=DAG_ID,
    schedule="@daily",
    start_date=pendulum.datetime(2026, 12, 1, tz="America/New_York"),
    catchup=False,
    max_active_runs=1,
    default_args=DEFAULT_ARGS,
    tags=["loansight", "bronze", "silver", "fannie_mae"],
    doc_md=__doc__,
)
def fannie_release():
    @task.short_circuit
    def detect_release() -> dict | None:
        storage.check_bucket(cfg)
        return release.detect(cfg, get_source(cfg))

    @task
    def list_quarters(detected: dict) -> list[dict]:
        return release.plan_quarters(cfg, detected)

    @task(max_active_tis_per_dag=2, execution_timeout=timedelta(hours=3))
    def download_zip(remote: dict, detected: dict) -> dict:
        return release.ingest_quarter(cfg, get_source(cfg), remote, detected["release"], keep_local=True)

    @task
    def gate_layout(record: dict, detected: dict) -> list[str]:
        picked = layout_gate.gate(record["local_zip"], LAYOUTS)
        quarter, release_id = record["quarter"], detected["release"]
        log.info("%s: layout %s", quarter, picked["version"])
        return [
            "--zip", record["local_zip"],
            "--quarter", quarter,
            "--release", release_id,
            "--layouts", LAYOUTS,
            "--layout-version", picked["version"],
            "--silver", cfg.silver_s3a(),
            "--work-dir", str(_staging(release_id) / quarter),
            "--metrics-out", str(_metrics_path(release_id, quarter)),
        ]  # fmt: skip

    @task(outlets=[FANNIE_BRONZE, FANNIE_SILVER])
    def write_manifest(detected: dict, records: list[dict]) -> dict:
        ctx = get_current_context()
        release_id = detected["release"]
        kept = (
            "layout_version", "mode", "row_count", "new_months",
            "changed_months", "changed_row_pct", "dq", "status",
        )  # fmt: skip
        silver = {}
        for r in records:
            metrics = json.loads(_metrics_path(release_id, r["quarter"]).read_text())
            if metrics.get("status") != "ok":
                raise RuntimeError(f"silver checks failed for {r['quarter']}: {metrics}")
            silver[r["quarter"]] = {k: metrics[k] for k in kept if k in metrics}
        return release.write_manifest(cfg, release_id, list(records), run_id=ctx["run_id"], silver=silver)

    @task(trigger_rule="all_done")
    def cleanup_local(record: dict, detected: dict) -> None:
        files.remove(Path(record["local_zip"]))
        files.remove(_staging(detected["release"]) / record["quarter"])

    detected = detect_release()
    quarters = list_quarters(detected)
    records = download_zip.partial(detected=detected).expand(remote=quarters)
    spark_args = gate_layout.partial(detected=detected).expand(record=records)
    silver = SparkSubmitOperator.partial(
        task_id="spark_to_silver",
        conn_id="spark_default",
        application=f"{SPARK_JOBS_DIR}/silver_fannie_mae.py",
        py_files=f"{SPARK_JOBS_DIR}/common.py",
        name="silver_fannie_mae",
        conf=spark_conf(),
        retries=1,
        max_active_tis_per_dag=2,
        execution_timeout=timedelta(hours=6),
    ).expand(application_args=spark_args)
    manifest = write_manifest(detected, records)
    silver >> manifest >> cleanup_local.partial(detected=detected).expand(record=records)


fannie_release()
