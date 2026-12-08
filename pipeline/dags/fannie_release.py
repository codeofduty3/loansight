"""Fannie Mae release ingestion: detect a new release, download every quarter.

The design (proposal 5.3, DAG `fannie_release`): the API offers only the latest
release, and every quarterly zip in it is rewritten at each release, so a run
downloads every acquisition quarter from 2019 Q1 to the newest one. Later
issues add the silver and gold tasks between download and manifest; this DAG is
the ingestion front half.

Tasks
-----
detect_release   ShortCircuitOperator. Asks the source what release is live and
                 compares it with manifests/latest.json. Same release -> the run
                 ends here (about 12 weeks in 13).
list_quarters    Orders the quarters 2019Q1 ... newest and fails on a hole.
download_zip     Mapped per quarter, at most two at a time. Each try asks the
                 API for a fresh signed link (links expire in about an hour),
                 streams the zip to the shared volume, counts rows, and uploads
                 it to bronze/fannie_mae/zip/{release}/{yyyyQq}.zip.
write_manifest   manifests/{release}.json (file, size, SHA-256, row count per
                 quarter), then points manifests/latest.json at it.

Runs daily until the weekly_run controller DAG exists to trigger it; the
short circuit makes the idle runs free. One run at a time (max_active_runs=1).
"""

from __future__ import annotations

import logging
from datetime import timedelta

import pendulum
from airflow.sdk import Asset, dag, get_current_context, task

from loansight import release, storage
from loansight.airflow_common import DEFAULT_ARGS
from loansight.config import get_settings
from loansight.fannie_api import get_source

log = logging.getLogger(__name__)
cfg = get_settings()
DAG_ID = "fannie_release"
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
        return release.ingest_quarter(cfg, get_source(cfg), remote, detected["release"])

    @task(outlets=[FANNIE_BRONZE])
    def write_manifest(detected: dict, records: list[dict]) -> dict:
        ctx = get_current_context()
        return release.write_manifest(cfg, detected["release"], list(records), run_id=ctx["run_id"])

    detected = detect_release()
    quarters = list_quarters(detected)
    records = download_zip.partial(detected=detected).expand(remote=quarters)
    write_manifest(detected, records)


fannie_release()
