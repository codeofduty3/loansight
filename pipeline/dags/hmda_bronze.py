"""HMDA (CFPB Data Browser API) -> S3 bronze.

How it watches for new data
---------------------------
Daily run; the first task is a sensor in reschedule mode that checks every
HMDA_POLL_MINUTES:
  * each year in HMDA_YEARS: has the published dataset changed? (fingerprint of
    the nationwide aggregation counts/sums vs. the version in the S3 manifest)
  * if HMDA_WATCH_NEW_YEARS: has a newer year been published? (filers endpoint)
As soon as anything is new or changed, the run continues; afterwards the DAG
triggers itself to resume watching.

Then:
  1. download_state   one mapped task per (year, state): stream the CSV, check it is
                      HMDA CSV, upload it to S3 unchanged (4 downloads at a time)
  2. spark_bronze     one Spark job per year: CSV parse check, required columns,
                      year check, raw Parquet to S3 partitioned by state_code
  3. write_manifests  row counts per state, checksums -> S3 manifest; clean local files

S3 layout:
  bronze/hmda/csv/year=2019/version=<v>/state=MA.csv
  bronze/hmda/raw_parquet/year=2019/version=<v>/state_code=MA/part-*.parquet
  bronze/_manifests/hmda/2019.json  (+ history/)
"""

from __future__ import annotations

import json
import logging
from datetime import timedelta
from pathlib import Path

import pendulum
from airflow.providers.apache.spark.operators.spark_submit import SparkSubmitOperator
from airflow.providers.standard.operators.trigger_dagrun import TriggerDagRunOperator
from airflow.sdk import Asset, PokeReturnValue, dag, get_current_context, task

from loansight import files, manifest, storage
from loansight.airflow_common import DEFAULT_ARGS, SPARK_JOBS_DIR, spark_conf
from loansight.config import get_settings
from loansight.hmda_api import HmdaClient

log = logging.getLogger(__name__)
cfg = get_settings()
DAG_ID = "hmda_bronze"
HMDA_BRONZE = Asset(cfg.s3_uri("hmda"), extra={"layer": "bronze", "source": "hmda"})


def _year_dir(year: int, version: str) -> Path:
    return Path(cfg.shared_dir, "staging", "hmda", f"year={year}", f"version={version}")


@dag(
    dag_id=DAG_ID,
    schedule="@daily",
    start_date=pendulum.datetime(2026, 12, 1, tz="America/New_York"),
    catchup=False,
    max_active_runs=1,
    default_args=DEFAULT_ARGS,
    tags=["loansight", "bronze", "hmda"],
    doc_md=__doc__,
)
def hmda_bronze():

    @task.sensor(
        poke_interval=cfg.hmda_poll_seconds,
        timeout=int(timedelta(hours=23).total_seconds()),
        mode="reschedule",
        soft_fail=True,
        retries=0,
    )
    def wait_for_new_hmda() -> PokeReturnValue:
        storage.check_bucket(cfg)
        api = HmdaClient(cfg)
        candidates = list(cfg.hmda_years)
        if cfg.hmda_watch_new_years:
            candidates += range(max(cfg.hmda_years) + 1, cfg.latest_hmda_candidate_year + 1)
        todo = []
        for year in candidates:
            if not api.year_available(year):
                log.info("HMDA %s not published yet", year)
                continue
            version = api.fingerprint(year)[:16]
            latest = manifest.read_latest(cfg, "hmda", str(year))
            if latest and latest.get("version") == version and latest.get("status") == "ok":
                continue
            todo.append({"year": year, "version": version})
        log.info("HMDA years to load: %s", todo)
        return PokeReturnValue(is_done=bool(todo), xcom_value=todo)

    @task
    def plan_downloads(years: list[dict]) -> list[dict]:
        return [{**y, "state": s} for y in years for s in cfg.hmda_states]

    @task(max_active_tis_per_dag=4, execution_timeout=timedelta(hours=1))
    def download_state(item: dict) -> dict:
        year, version, state = item["year"], item["version"], item["state"]
        dest = _year_dir(year, version) / f"state={state}.csv"
        meta = HmdaClient(cfg).download_state(year, state, dest)
        key = cfg.key("hmda", "csv", f"year={year}", f"version={version}", f"state={state}.csv")
        storage.upload_file(
            cfg, str(dest), key, metadata={"sha256": meta["sha256"], "filters": cfg.hmda_filters}
        )
        return {**item, **meta, "s3_uri": f"s3://{cfg.s3_bucket}/{key}"}

    @task
    def spark_args(years: list[dict]) -> list[list[str]]:
        return [
            [
                "--input-dir",
                str(_year_dir(y["year"], y["version"])),
                "--year",
                str(y["year"]),
                "--version",
                y["version"],
                "--output",
                cfg.s3a_uri("hmda", "raw_parquet", f"year={y['year']}", f"version={y['version']}"),
                "--metrics-out",
                str(_year_dir(y["year"], y["version"]).parent / f"_metrics_{y['version']}.json"),
            ]
            for y in years
        ]

    @task(outlets=[HMDA_BRONZE])
    def write_manifests(years: list[dict], downloads: list[dict]) -> list[str]:
        ctx = get_current_context()
        written = []
        for y in years:
            year, version = y["year"], y["version"]
            metrics_path = _year_dir(year, version).parent / f"_metrics_{version}.json"
            metrics = json.loads(metrics_path.read_text())
            if metrics.get("status") != "ok":
                raise RuntimeError(f"Spark checks failed for HMDA {year}: {metrics}")
            files_for_year = sorted((d for d in downloads if d["year"] == year), key=lambda d: d["state"])
            body = {
                "year": year,
                "filters": cfg.hmda_filters,
                "status": "ok",
                "row_count": metrics["row_count"],
                "column_count": metrics["column_count"],
                "rows_by_state": metrics["rows_by_state"],
                "files": [
                    {k: d[k] for k in ("state", "s3_uri", "size_bytes", "sha256")} for d in files_for_year
                ],
                "raw_parquet_s3_uri": cfg.s3_uri("hmda", "raw_parquet", f"year={year}", f"version={version}"),
                "dag_run_id": ctx["run_id"],
            }
            written.append(manifest.write(cfg, "hmda", str(year), version, body))
            if not cfg.keep_local_files:
                files.remove(_year_dir(year, version))
                files.remove(metrics_path)
        return written

    years = wait_for_new_hmda()
    downloads = download_state.expand(item=plan_downloads(years))
    bronze = SparkSubmitOperator.partial(
        task_id="spark_bronze",
        conn_id="spark_default",
        application=f"{SPARK_JOBS_DIR}/bronze_hmda.py",
        py_files=f"{SPARK_JOBS_DIR}/common.py",
        name="bronze_hmda",
        conf=spark_conf(),
        execution_timeout=timedelta(hours=2),
        retries=1,
    ).expand(application_args=spark_args(years))
    downloads >> bronze
    done = write_manifests(years, downloads)
    (
        bronze
        >> done
        >> TriggerDagRunOperator(task_id="resume_watching", trigger_dag_id=DAG_ID, wait_for_completion=False)
    )


hmda_bronze()
