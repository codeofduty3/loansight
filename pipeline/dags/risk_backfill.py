"""Backfill steps 3-4: risk tables for every served release, then one export (D7, #19).

Walk-forward order matters: release R's retrain numbers its model version from the registry
and its order check reads the latest four checks, so releases run strictly oldest first
(docs/model.md 7.2). One task loops the releases in order - each starts the moment the one
before it finishes, nobody triggers anything in between (the AWS backfill left the instance
idle 4 h 26 min between steps that waited for a human; #19).

The loop resumes: a release whose gold/fairness_report partition already exists is skipped
whole, and run_retrain skips itself when the registry already has the release's row, so a
failed run is rerun with the same params and continues where it stopped. Every other write
replaces its partition.

Params
------
start_release  First release to run, YYYY-MM. Default 2022-03 (FIRST_SERVED_RELEASE).
end_release    Last release, YYYY-MM. Empty: the newest gold/loan_snapshots release.

Trigger it by hand (backfill, reruns after a correction, or a single release with
start = end). The daily path needs none of this: fannie_release runs the same steps for
the release it detects.
"""

from __future__ import annotations

import logging
from datetime import timedelta

import pendulum
from airflow.sdk import Param, dag, get_current_context, task

from loansight.airflow_common import DEFAULT_ARGS
from loansight.config import get_settings

log = logging.getLogger(__name__)
cfg = get_settings()


@dag(
    dag_id="risk_backfill",
    description="Risk tables for every served release (oldest first), then one serving export",
    schedule=None,
    start_date=pendulum.datetime(2026, 12, 1, tz="America/New_York"),
    catchup=False,
    max_active_runs=1,
    dagrun_timeout=timedelta(hours=8),
    default_args=DEFAULT_ARGS,
    params={
        "start_release": Param("2022-03", type="string", description="First release, YYYY-MM"),
        "end_release": Param("", type="string", description="Last release, YYYY-MM; empty = newest in gold"),
    },
    tags=["loansight", "fannie_mae", "backfill"],
)
def risk_backfill():
    @task
    def list_releases() -> list[str]:
        from loansight import risk_tasks
        from loansight_common.releases import parse_release, previous_release

        params = get_current_context()["params"]
        start = params["start_release"]
        end = params["end_release"]
        if not end:
            end = risk_tasks.latest_gold_release(cfg)
        releases: list[str] = []
        r = end
        while parse_release(r) >= parse_release(start):
            releases.append(r)
            r = previous_release(r)
        releases.reverse()
        if not releases:
            raise ValueError(f"no releases between {start} and {end}")
        log.info("backfilling %s releases: %s .. %s", len(releases), releases[0], releases[-1])
        return releases

    @task(execution_timeout=timedelta(hours=7))
    def run_risk_steps(releases: list[str]) -> dict:
        from loansight import risk_tasks, storage

        done, ran = [], []
        for release in releases:
            marker = f"{cfg.path(cfg.gold_prefix, 'fairness_report')}/release={release}/"
            if any(True for _ in storage.list_keys(cfg, marker)):
                log.info("%s already has fairness_report: skipping", release)
                done.append(release)
                continue
            log.info("=== %s ===", release)
            log.info("rules_and_tiers: %s", risk_tasks.run_rules(release, cfg))
            log.info("retrain_model: %s", risk_tasks.run_retrain(release, cfg))
            log.info("score_trouble_loans: %s", risk_tasks.run_scores(release, cfg))
            log.info("build_watchlist: %s", risk_tasks.run_watchlist(release, cfg))
            log.info("fairness_report: %s", risk_tasks.run_fairness(release, cfg))
            ran.append(release)
        return {"ran": ran, "skipped": done}

    @task(execution_timeout=timedelta(hours=3))
    def export_serving(releases: list[str]) -> dict:
        from loansight import manifest, risk_tasks

        pointer = risk_tasks.run_export(releases[-1], cfg)
        manifest.write(cfg, "serving", releases[-1], version=pointer["sha256"][:16], body=pointer)
        return pointer

    releases = list_releases()
    run_risk_steps(releases) >> export_serving(releases)


risk_backfill()
