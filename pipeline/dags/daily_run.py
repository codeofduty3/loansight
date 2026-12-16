"""daily_run: the controller that makes the pipeline hands-free (D7, #19).

EventBridge starts the processing instance every day at 06:00 UTC (I2, #39);
the stack boots with it, and this DAG does the day's work and turns the
instance off:

  run_fannie_release  Triggers fannie_release and waits. No new release (about
                      12 weeks in 13): its detect short-circuits and the run
                      succeeds in about a minute. A new release: download,
                      silver and gold run inside that one triggered run.
  rag_refresh         Refreshes the guidance index (docs/agents.md): downloads
                      the two Fannie Mae guides again, re-embeds only changed
                      passages, and syncs the index to S3 for the API. Runs
                      beside run_fannie_release, not after it.
  stop_instance       trigger_rule all_done: runs whatever happened above, so
                      the instance never stays on (the Dec 13 2026 backfill
                      left it idle 4.7 of 15.2 hours). It first waits (up to
                      STOP_WAIT_MINUTES, default 60) for other work to go
                      quiet: a manual gold run, an HMDA load. A rescheduled
                      sensor counts as idle. Off AWS it logs and does nothing.
                      While a fannie_backfill or risk_backfill run is
                      running it leaves the instance on: those outlast the
                      wait and stop the instance themselves when they end.

The proposal's weekly_run became daily_run when the team moved to a daily
check for a new release. hmda_bronze stays on its own daily schedule: its
sensor checks the CFPB API when the stack boots, and stop_instance's quiet
wait covers the rare day it is loading. watch_glossary is not built: the
glossary's site answers scripts with HTTP 403, so a new edition is uploaded
to S3 by hand and rag_refresh picks it up (docs/agents.md).

dagrun_timeout is 8 hours; the task timeouts below fit inside it so
stop_instance always gets its turn. If a run ever outlives the timeout, the
instance stays on until the next day's run stops it.
"""

from __future__ import annotations

import logging
import os
from datetime import timedelta

import pendulum
from airflow.providers.standard.operators.trigger_dagrun import TriggerDagRunOperator
from airflow.sdk import dag, task

from loansight.airflow_common import DEFAULT_ARGS
from loansight.config import get_settings

log = logging.getLogger(__name__)
cfg = get_settings()
DAG_ID = "daily_run"


@dag(
    dag_id=DAG_ID,
    schedule="@daily",
    start_date=pendulum.datetime(2026, 12, 1, tz="America/New_York"),
    catchup=False,
    max_active_runs=1,
    dagrun_timeout=timedelta(hours=8),
    default_args=DEFAULT_ARGS,
    tags=["loansight", "controller"],
    doc_md=__doc__,
)
def daily_run():
    release_run = TriggerDagRunOperator(
        task_id="run_fannie_release",
        trigger_dag_id="fannie_release",
        wait_for_completion=True,
        poke_interval=60,
        allowed_states=["success"],
        failed_states=["failed"],
        retries=0,  # a retry would trigger a second fannie_release run
        execution_timeout=timedelta(hours=7),
    )

    @task(execution_timeout=timedelta(minutes=45), retries=1)
    def rag_refresh() -> dict:
        from loansight.rag_sync import refresh_and_sync

        return refresh_and_sync(cfg)

    @task(trigger_rule="all_done", retries=0, execution_timeout=timedelta(minutes=90))
    def stop_instance() -> dict:
        from loansight.instance import SELF_STOPPING_DAGS, dag_running, stop_self, wait_until_quiet

        for long_dag in SELF_STOPPING_DAGS:
            if dag_running(long_dag):
                log.info("%s is running and stops the instance when it ends; leaving it on", long_dag)
                return {"stopped": False, "reason": f"{long_dag} running"}
        wait_minutes = int(os.getenv("STOP_WAIT_MINUTES", "60"))
        if not wait_until_quiet(DAG_ID, max_wait_minutes=wait_minutes):
            log.warning("Still busy after %d min; stopping anyway (work retries on next boot)", wait_minutes)
        return stop_self(cfg.aws_region)

    [release_run, rag_refresh()] >> stop_instance()


daily_run()
