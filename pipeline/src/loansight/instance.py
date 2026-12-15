"""Stop the processing instance from inside it (daily_run's stop_instance, D7).

The instance role may stop only its own instance (infra/processing.tf,
StopOnlyItself), and the containers reach instance metadata because IMDSv2
runs with a hop limit of 2. Off AWS (the dev stack) there is no metadata
service, so stop_self() logs that and does nothing.

Before stopping, wait_until_quiet() gives other work a chance to finish: a
manual gold run, an HMDA load. It asks the Spark master for active
applications and the API server (through the Task SDK) for task instances at
work in the other DAGs; a sensor waiting in reschedule mode holds nothing and
does not count. If the checks themselves
fail, the wait ends rather than keeping the instance on forever: a stop only
pauses work (tasks retry when the instance next boots), while a missed stop
costs money until someone notices.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable

import requests

log = logging.getLogger(__name__)

IMDS = "http://169.254.169.254/latest"
# A task in one of these states is doing (or about to do) real work. A sensor
# between pokes is up_for_reschedule: idle, not busy.
BUSY_STATES = {"running", "queued", "restarting", "deferred"}


def instance_id(timeout: float = 2.0) -> str | None:
    """This instance's ID from IMDSv2, or None when not on EC2."""
    try:
        token = requests.put(
            f"{IMDS}/api/token",
            headers={"X-aws-ec2-metadata-token-ttl-seconds": "60"},
            timeout=timeout,
        )
        token.raise_for_status()
        resp = requests.get(
            f"{IMDS}/meta-data/instance-id",
            headers={"X-aws-ec2-metadata-token": token.text},
            timeout=timeout,
        )
        resp.raise_for_status()
        return resp.text.strip()
    except requests.RequestException:
        return None


# Every DAG in pipeline/dags/. Add a new DAG here so the quiet wait sees it.
PIPELINE_DAGS = (
    "daily_run",
    "fannie_backfill",
    "fannie_release",
    "gold_marts",
    "hmda_bronze",
    "risk_backfill",
    "train_stack",
)

# The long runs that stop the instance themselves when they end. daily_run's
# stop leaves the instance on while one of them is running: they outlast its wait.
SELF_STOPPING_DAGS = ("fannie_backfill", "risk_backfill")


def _sdk_count(kind: str, dag_id: str, states: list[str]) -> int:
    """Count a DAG's runs (kind "dr") or task instances (kind "ti") in the given
    states through the Task SDK, which asks the API server. A task can't use
    the Airflow CLI or the database for this: Airflow 3 points every task
    process at a dummy database URL. Returns 0 when the call fails (outside a
    running task, or the API server is down), so the caller treats it as quiet."""
    try:
        from airflow.sdk.execution_time.task_runner import RuntimeTaskInstance

        count = RuntimeTaskInstance.get_dr_count if kind == "dr" else RuntimeTaskInstance.get_ti_count
        return int(count(dag_id=dag_id, states=states))
    except Exception as err:  # any failure here means "can't tell"
        log.warning("Couldn't count %s %s %s (%s); treating it as quiet", dag_id, kind, states, err)
        return 0


def spark_busy(master_url: str = "http://spark-master:8081", timeout: float = 5.0) -> bool:
    """True while the Spark master reports an active application."""
    try:
        apps = requests.get(f"{master_url}/json/", timeout=timeout).json().get("activeapps", [])
    except (requests.RequestException, ValueError) as err:
        log.warning("Spark master unreachable (%s); treating it as quiet", err)
        return False
    if apps:
        log.info("Spark is busy: %s", ", ".join(a.get("name", "?") for a in apps))
    return bool(apps)


def airflow_busy(own_dag_id: str, dag_ids: tuple[str, ...] = PIPELINE_DAGS) -> bool:
    """True while another DAG has a task actively working. A rescheduled sensor
    (up_for_reschedule) counts as idle, so hmda_bronze watching for new data
    never keeps the instance on."""
    for dag_id in dag_ids:
        if dag_id == own_dag_id:
            continue
        busy = _sdk_count("ti", dag_id, sorted(BUSY_STATES))
        if busy:
            log.info("%s is busy: %d task(s) in %s", dag_id, busy, ", ".join(sorted(BUSY_STATES)))
            return True
    return False


def dag_running(dag_id: str) -> bool:
    """True while the DAG has a run in the running state. daily_run asks this
    about fannie_backfill: a backfill runs longer than daily_run waits, and
    stops the instance itself when it ends. If the count fails this says
    False, as the busy checks above do: a missed stop costs money until
    someone notices."""
    running = _sdk_count("dr", dag_id, ["running"])
    if running:
        log.info("%s has %d running run(s)", dag_id, running)
    return bool(running)


def wait_until_quiet(
    own_dag_id: str,
    max_wait_minutes: int = 60,
    poll_seconds: int = 60,
    checks: tuple[Callable[[], bool], ...] | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> bool:
    """Wait until no other work runs, up to max_wait_minutes. Returns True when
    quiet, False when the wait ran out (the caller stops anyway, and says so)."""
    checks = checks if checks is not None else (spark_busy, lambda: airflow_busy(own_dag_id))
    deadline = time.monotonic() + max_wait_minutes * 60
    while any(check() for check in checks):
        if time.monotonic() >= deadline:
            return False
        sleep(poll_seconds)
    return True


def stop_self(region: str) -> dict:
    """Stop this instance; on the dev stack (no IMDS), log and do nothing."""
    target = instance_id()
    if not target:
        log.info("No instance metadata: not on EC2, nothing to stop")
        return {"stopped": False, "reason": "not on EC2"}
    import boto3

    state = boto3.client("ec2", region_name=region).stop_instances(InstanceIds=[target])["StoppingInstances"][
        0
    ]["CurrentState"]["Name"]
    log.info("Stopping %s: %s", target, state)
    return {"stopped": True, "instance_id": target, "state": state}
