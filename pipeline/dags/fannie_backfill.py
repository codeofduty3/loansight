"""fannie_backfill: the whole backfill from one trigger (D7, #19).

Before this DAG, the backfill (docs/operations.md, "Backfill") was one
`fannie_release` trigger for silver and then one trigger per past release
month, each typed by hand after the one before succeeded: 31 triggers for
r-2026Q2, and on Dec 13 2026 the instance sat idle 4 h 26 min between step 1
and step 2 and 18 min after the last gold build. This DAG runs the same
`fannie_release` runs back to back, then risk_backfill, and stops the instance
at the end.

  load_silver     Triggers fannie_release with no param and waits: step 1,
                  download every quarter and load silver. When the live
                  release is already loaded, its detect ends the run in about
                  a minute. To load the whole history again, delete
                  manifests/latest.json first (docs/operations.md). Skipped
                  when the load_silver param is false.
  plan_months     The release months to replay, oldest first, from the
                  from_month / to_month params (defaults: 2019-03 to the
                  newest month in silver). loansight.backfill.plan.
  release_<t>     One task per quarter-end month t, in a chain, oldest first:
                  triggers fannie_release with {"release": t} and waits. That
                  run builds t's gold tables (backfill step 2). A month
                  outside the plan is skipped. A failed month stops the
                  chain: later months refresh its outcome windows, so they
                  must not run without it.
  risk_steps      Triggers risk_backfill and waits: backfill steps 3-4, the
                  risk tables for every planned month from 2022-03
                  (FIRST_SERVED_RELEASE) oldest first, then one serving
                  export. It starts the moment the last gold month succeeds.
                  The risk tasks are not on fannie_release's param path
                  because model versions build walk-forward in one loop
                  (risk_backfill's docstring). Skipped when the risk_steps
                  param is false or the plan ends before 2022-03.
  stop_instance   trigger_rule all_done: waits for other work to go quiet,
                  then stops the instance, as daily_run does. Skipped work
                  never keeps it on. Off AWS it logs and does nothing.
  fail_run        trigger_rule one_failed, downstream of every task above but
                  stop_instance: marks the run failed when a task failed.
                  Without it the run would show success, because its state
                  comes from its last task and stop_instance always succeeds.

Rerun from a failed month: clear its release_<t> task with "Downstream"
ticked. The clear triggers a fresh fannie_release run for t, then the chain
continues. Clearing load_silver triggers a new detect run, which ends at once
when the release is already loaded. Clearing risk_steps triggers a new
risk_backfill run, which skips every release that already has its fairness
report and so resumes where the failed one stopped.

No schedule and no dagrun_timeout: a full backfill took about 10.5 hours on
Dec 13 2026 and grows with each release. daily_run's stop_instance leaves
the instance on while a fannie_backfill run is running, so the daily stop
never cuts a backfill short.
"""

from __future__ import annotations

import logging
import os
from datetime import timedelta

import pendulum
from airflow.exceptions import AirflowFailException, AirflowSkipException
from airflow.providers.standard.operators.trigger_dagrun import TriggerDagRunOperator
from airflow.sdk import Param, dag, get_current_context, task

from loansight import backfill
from loansight.airflow_common import DEFAULT_ARGS
from loansight.config import get_settings

log = logging.getLogger(__name__)
cfg = get_settings()
DAG_ID = "fannie_backfill"
RELEASE_DAG_ID = "fannie_release"
RISK_DAG_ID = "risk_backfill"


def release_task_id(month: str) -> str:
    """release_2019_03 for 2019-03."""
    return "release_" + month.replace("-", "_")


class RiskTrigger(TriggerDagRunOperator):
    """Trigger risk_backfill over the plan's served months and wait, or skip
    when the risk_steps param is false or no planned month is served."""

    def execute(self, context):
        if not context["params"]["risk_steps"]:
            raise AirflowSkipException("risk_steps is false")
        planned = context["ti"].xcom_pull(task_ids="plan_months")
        span = backfill.risk_range(planned)
        if span is None:
            end = planned["to_month"]
            raise AirflowSkipException(f"the plan ends at {end}, before the first served release")
        # This DAG stops the instance itself once everything is done.
        self.conf = {**span, "stop_instance": False}
        return super().execute(context)


class ReleaseTrigger(TriggerDagRunOperator):
    """Trigger one fannie_release run and wait for it, or skip when this task's
    month is not in the run's plan (release_month set) or silver loading is
    turned off (release_month None)."""

    def __init__(self, *, release_month: str | None = None, **kwargs) -> None:
        super().__init__(**kwargs)
        self.release_month = release_month

    def execute(self, context):
        if self.release_month is None:
            if not context["params"]["load_silver"]:
                raise AirflowSkipException("load_silver is false")
        else:
            months = context["ti"].xcom_pull(task_ids="plan_months")["months"]
            if self.release_month not in months:
                raise AirflowSkipException(f"{self.release_month} is outside this run's months")
        return super().execute(context)


def _trigger(task_id: str, conf: dict, release_month: str | None, timeout: timedelta) -> ReleaseTrigger:
    return ReleaseTrigger(
        task_id=task_id,
        release_month=release_month,
        trigger_dag_id=RELEASE_DAG_ID,
        # Readable in the fannie_release run list, and new on every try, so
        # clearing a task to rerun it never collides with the run it made before.
        # Not "backfill__...": Airflow reserves that prefix for its own backfills.
        trigger_run_id=f"fannie_backfill-{task_id}-{{{{ run_id }}}}-try{{{{ ti.try_number }}}}",
        conf=conf,
        wait_for_completion=True,
        # How often the task checks its fannie_release run. Each check can
        # leave the instance idle until the next, once per month replayed.
        poke_interval=30,
        allowed_states=["success"],
        failed_states=["failed"],
        retries=0,  # a retry would trigger a second fannie_release run
        execution_timeout=timeout,
        trigger_rule="none_failed",  # a skipped month passes the chain on; a failed one stops it
    )


@dag(
    dag_id=DAG_ID,
    schedule=None,
    start_date=pendulum.datetime(2026, 12, 1, tz="America/New_York"),
    catchup=False,
    max_active_runs=1,
    default_args=DEFAULT_ARGS,
    tags=["loansight", "controller", "fannie_mae"],
    doc_md=__doc__,
    params={
        "load_silver": Param(
            True,
            type="boolean",
            description="Step 1 first: trigger fannie_release with no param (download every quarter, "
            "load silver). It ends in about a minute when the live release is already loaded.",
        ),
        "from_month": Param(
            "",
            type="string",
            description="First release month to replay (e.g. 2019-03). Empty: the first quarter-end.",
        ),
        "risk_steps": Param(
            True,
            type="boolean",
            description="After the gold months, trigger risk_backfill (risk tables from 2022-03, "
            "then one serving export) and wait.",
        ),
        "to_month": Param(
            "",
            type="string",
            description="Last release month to replay (e.g. 2026-06). Empty: the newest month in silver.",
        ),
    },
)
def fannie_backfill():
    load_silver = _trigger("load_silver", {}, None, timedelta(hours=10))

    @task(trigger_rule="none_failed")
    def plan_months() -> dict:
        params = get_current_context()["params"]
        planned = backfill.plan(cfg, params["from_month"], params["to_month"])
        first, last = planned["from_month"], planned["to_month"]
        log.info("Replaying %d releases, %s to %s", len(planned["months"]), first, last)
        return planned

    @task(trigger_rule="all_done", retries=0, execution_timeout=timedelta(minutes=90))
    def stop_instance() -> dict:
        from loansight.instance import stop_self, wait_until_quiet

        wait_minutes = int(os.getenv("STOP_WAIT_MINUTES", "60"))
        if not wait_until_quiet(DAG_ID, max_wait_minutes=wait_minutes):
            log.warning("Still busy after %d min; stopping anyway (work retries on next boot)", wait_minutes)
        return stop_self(cfg.aws_region)

    @task(trigger_rule="one_failed", retries=0)
    def fail_run() -> None:
        raise AirflowFailException("A backfill task failed (see the red task); the instance was stopped")

    planned = plan_months()
    steps = [load_silver, planned]
    load_silver >> planned
    for month in backfill.quarter_ends(cfg.fannie_quarters):
        step = _trigger(release_task_id(month), {"release": month}, month, timedelta(hours=6))
        steps[-1] >> step
        steps.append(step)
    risk = RiskTrigger(
        task_id="risk_steps",
        trigger_dag_id=RISK_DAG_ID,
        trigger_run_id="fannie_backfill-risk_steps-{{ run_id }}-try{{ ti.try_number }}",
        wait_for_completion=True,
        poke_interval=60,
        allowed_states=["success"],
        failed_states=["failed"],
        retries=0,
        execution_timeout=timedelta(hours=9),  # risk_backfill's own dagrun_timeout is 8 h
        trigger_rule="none_failed",
    )
    steps[-1] >> risk
    steps.append(risk)
    steps[-1] >> stop_instance()
    # stop_instance runs and succeeds whatever happened, and a run's state
    # comes from its last tasks, so without this a failed backfill would show
    # success. fail_run runs only when a task failed; otherwise it is skipped.
    steps >> fail_run()


fannie_backfill()
