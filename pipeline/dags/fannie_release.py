"""Fannie Mae release ingestion: detect a new release, download every quarter,
load silver, build the release's gold tables.

The design (proposal 5.3, DAG `fannie_release`): the API offers only the
latest release, and every quarterly zip in it is rewritten at each release, so
a run downloads every acquisition quarter from 2019 Q1 to the newest one.
Silver then keeps only what is new (reconcile_months, inside the Spark job).
After the manifest, the same run builds gold for the release's data-as-of
month (D7, #19), so a new release flows to gold with no one triggering
anything.

Triggered with the `release` param set to a quarter-end month (e.g. 2026-06),
the run skips download and silver and only builds that release's gold tables
(proposal 5.3, "Backfill": steps 2-4 run this way, one release at a time;
D7 adds the risk and export tasks behind the same param). With the param
empty the branch takes the normal watch path.

Tasks
-----
choose_mode      Branch: `release` param set -> build_gold, else detect_release.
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
gold_release_month  Detect runs only: the quarter-end month of the newest
                 quarter the release offers (2026Q2 -> 2026-06), for build_gold.
build_gold       Param runs: spark_jobs/gold_fannie_mae.py for the given
                 release month: gold/loan_snapshots/release=t, and refreshed
                 gold/loan_outcomes for the four releases before t. Its dq_gold
                 recomputes a sample with the common/ functions (docs/data.md).
                 Detect runs run the same job as build_gold_auto, after
                 write_manifest, with the month from gold_release_month.
record_gold      Reads the gold metrics file, fails unless status is ok, and
                 logs the snapshot and outcome counts (record_gold_auto on the
                 detect path).

After gold, the detect path runs the release's risk steps and the export
(D7, #19; loansight/risk_tasks.py, which calls risk/loansight_risk):

rules_and_tiers      gold/loan_flags from the rules.
retrain_model        One retrain.retrain call: the refit, the champion check and
                     the order check share the held-out rows (docs/model.md 9);
                     writes the model_registry row and models/{v}/model.json.
score_trouble_loans  gold/loan_scores: every payment-trouble loan, scored by the
                     model in use.
build_watchlist      gold/watchlist and gold/list_movement.
fairness_report      gold/fairness_report, with the HMDA bands from
                     gold/hmda_context (old metro codes mapped; docs/data.md),
                     for the release and again for the four before it, whose
                     outcomes gold just refreshed.
export_serving       serving/{release}/loansight.duckdb: the ten serving tables,
                     checked against the contract, uploaded, then
                     serving/current.json last; records it under
                     _manifests/serving/.

The param path still ends at gold: backfill steps 3-4 and risk reruns go
through the risk_backfill DAG (oldest release first), not this one.

No schedule: the daily_run controller DAG (D7) triggers it every day and stops
the processing instance afterwards; trigger it by hand for a backfill or a
rerun. One run at a time (max_active_runs=1).
"""

from __future__ import annotations

import json
import logging
import os
from datetime import timedelta
from pathlib import Path

import pendulum
from airflow.providers.apache.spark.operators.spark_submit import SparkSubmitOperator
from airflow.sdk import Asset, Param, dag, get_current_context, task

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
FANNIE_GOLD = Asset(
    f"s3://{cfg.s3_bucket}/{cfg.path(cfg.gold_prefix, 'loan_snapshots')}",
    extra={"layer": "gold", "source": "fannie_mae"},
)
FANNIE_SERVING = Asset(
    f"s3://{cfg.s3_bucket}/{cfg.path('serving')}",
    extra={"layer": "serving", "source": "fannie_mae"},
)
LAYOUTS = f"{SPARK_JOBS_DIR}/layouts.yaml"


def _staging(release_id: str) -> Path:
    return Path(cfg.shared_dir, "staging", "fannie_mae", release_id)


def _metrics_path(release_id: str, quarter: str) -> Path:
    return _staging(release_id) / f"_silver_{quarter}.json"


def _gold_metrics_path(release_month: str) -> Path:
    return Path(cfg.shared_dir, "staging", "fannie_mae", f"_gold_{release_month}.json")


def _gold_conf() -> dict[str, str]:
    """spark_conf with the single-job core cap: gold runs alone, so it may use
    more of the worker than the side-by-side silver jobs (issue #19; unset,
    it keeps SPARK_CORES_MAX and nothing changes)."""
    conf = spark_conf()
    cores = os.getenv("SPARK_GOLD_CORES_MAX", "").strip()
    if cores:
        conf["spark.cores.max"] = cores
    return conf


def _gold_operator(task_id: str, release_month: str) -> SparkSubmitOperator:
    """The gold Spark job for one release month (a literal or a template)."""
    return SparkSubmitOperator(
        task_id=task_id,
        conn_id="spark_default",
        application=f"{SPARK_JOBS_DIR}/gold_fannie_mae.py",
        py_files=f"{SPARK_JOBS_DIR}/common.py",
        name="gold_fannie_mae",
        conf=_gold_conf(),
        retries=1,
        execution_timeout=timedelta(hours=6),
        application_args=[
            "--silver",
            cfg.silver_s3a(),
            "--gold",
            cfg.gold_s3a(),
            "--release",
            release_month,
            "--metrics-out",
            str(_gold_metrics_path(release_month)),
        ],
    )


def _check_gold(t: str) -> dict:
    """Read the gold job's metrics file and fail unless its checks passed."""
    metrics = json.loads(_gold_metrics_path(t).read_text())
    if metrics.get("status") != "ok":
        raise RuntimeError(f"gold checks failed for {t}: {metrics}")
    log.info(
        "gold %s: %s snapshot rows; outcomes refreshed for %s",
        t, metrics["snapshot_rows"], ", ".join(metrics["outcome_releases"]) or "no earlier release",
    )  # fmt: skip
    return metrics


@dag(
    dag_id=DAG_ID,
    schedule=None,  # the daily_run controller triggers it (D7); by hand for backfills
    start_date=pendulum.datetime(2026, 12, 1, tz="America/New_York"),
    catchup=False,
    max_active_runs=1,
    default_args=DEFAULT_ARGS,
    tags=["loansight", "bronze", "silver", "fannie_mae"],
    doc_md=__doc__,
    params={
        "release": Param(
            "",
            type="string",
            description="Quarter-end month (e.g. 2026-06): skip download and silver, "
            "build only this release's gold tables (backfill steps 2-4).",
        )
    },
)
def fannie_release():
    @task.branch
    def choose_mode() -> str:
        ctx = get_current_context()
        return "build_gold" if ctx["params"]["release"] else "detect_release"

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

    @task
    def gold_release_month(detected: dict) -> str:
        return release.release_month(detected)

    @task(outlets=[FANNIE_GOLD])
    def record_gold() -> dict:
        ctx = get_current_context()
        return _check_gold(ctx["params"]["release"])

    @task(outlets=[FANNIE_GOLD])
    def record_gold_auto(month: str) -> dict:
        return _check_gold(month)

    # Risk steps and the export (D7, #19). Each is one loansight.risk_tasks call;
    # the imports stay inside so parsing the DAG needs none of risk/'s dependencies.

    @task(retries=1, execution_timeout=timedelta(hours=1))
    def rules_and_tiers(month: str) -> dict:
        from loansight import risk_tasks

        return risk_tasks.run_rules(month, cfg)

    @task(retries=1, execution_timeout=timedelta(hours=3))
    def retrain_model(month: str) -> dict:
        # The champion and order checks run inside the same retrain.retrain call
        # (docs/model.md 9): the three share the held-out release's rows and models.
        from loansight import risk_tasks

        return risk_tasks.run_retrain(month, cfg)

    @task(retries=1, execution_timeout=timedelta(hours=2))
    def score_trouble_loans(month: str) -> dict:
        from loansight import risk_tasks

        return risk_tasks.run_scores(month, cfg)

    @task(retries=1, execution_timeout=timedelta(hours=2))
    def build_watchlist(month: str) -> dict:
        # Also writes gold/list_movement (docs/model.md 9).
        from loansight import risk_tasks

        return risk_tasks.run_watchlist(month, cfg)

    @task(retries=1, execution_timeout=timedelta(hours=2))
    def fairness_report(month: str) -> dict:
        # The month's report, then the four before it again: gold just refreshed
        # their loan_outcomes, so their precision, recall and actual_rate fill in
        # as each outcome window completes (#19).
        from loansight import risk_tasks

        report = risk_tasks.run_fairness(month, cfg)
        report["refreshed"] = risk_tasks.refresh_previous_fairness(month, cfg)
        return report

    @task(retries=1, execution_timeout=timedelta(hours=3), outlets=[FANNIE_SERVING])
    def export_serving(month: str) -> dict:
        from loansight import manifest, risk_tasks

        pointer = risk_tasks.run_export(month, cfg)
        manifest.write(cfg, "serving", month, version=pointer["sha256"][:16], body=pointer)
        return pointer

    mode = choose_mode()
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

    # Detect path: gold follows the manifest, so a new release flows to gold by
    # itself (D7). The month comes from the detected files, not the release
    # label, which can be an opaque source version string.
    month = gold_release_month(detected)
    gold_auto = _gold_operator("build_gold_auto", "{{ ti.xcom_pull(task_ids='gold_release_month') }}")
    recorded_auto = record_gold_auto(month)
    manifest >> gold_auto
    month >> gold_auto >> recorded_auto

    # After gold: the release's risk tables, then the serving file (D7, #19).
    rules_t = rules_and_tiers(month)
    retrain_t = retrain_model(month)
    scores_t = score_trouble_loans(month)
    watchlist_t = build_watchlist(month)
    fairness_t = fairness_report(month)
    export_t = export_serving(month)
    recorded_auto >> rules_t >> retrain_t >> scores_t >> watchlist_t >> fairness_t >> export_t

    # Param path: one release by hand (backfill steps 2-4, reruns, corrections).
    gold = _gold_operator("build_gold", "{{ params.release }}")
    mode >> detected
    mode >> gold >> record_gold()


fannie_release()
