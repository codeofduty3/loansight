"""Stop the processing instance from inside it (daily_run's stop_instance, D7).

The instance role may stop only its own instance (infra/processing.tf,
StopOnlyItself), and the containers reach instance metadata because IMDSv2
runs with a hop limit of 2. Off AWS (the dev stack) there is no metadata
service, so stop_self() logs that and does nothing.

Before stopping, wait_until_quiet() gives other work a chance to finish: a
manual gold run, an HMDA load. It asks the Spark master for active
applications and the Airflow CLI for running task instances; a sensor waiting
in reschedule mode holds nothing and does not count. If the checks themselves
fail, the wait ends rather than keeping the instance on forever: a stop only
pauses work (tasks retry when the instance next boots), while a missed stop
costs money until someone notices.
"""

from __future__ import annotations

import json
import logging
import subprocess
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


def _airflow_cli(*args: str) -> list | dict | None:
    """Run an airflow CLI command (the scheduler container has the CLI and the
    database) and parse its JSON output; None when it fails."""
    cmd = ["airflow", *args, "--output", "json"]
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=120, check=True)  # noqa: S603
        return json.loads(done.stdout)
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError) as err:
        log.warning("airflow CLI %s failed (%s); treating it as quiet", " ".join(args), err)
        return None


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


def airflow_busy(own_dag_id: str) -> bool:
    """True while another DAG's run has a task actively working. A rescheduled
    sensor (up_for_reschedule) counts as idle, so hmda_bronze watching for new
    data never keeps the instance on."""
    runs = _airflow_cli("dags", "list-runs", "--state", "running") or []
    for run in runs:
        dag_id, run_id = run.get("dag_id"), run.get("run_id")
        if not dag_id or dag_id == own_dag_id:
            continue
        states = _airflow_cli("tasks", "states-for-dag-run", dag_id, run_id) or []
        busy = [t for t in states if str(t.get("state")).lower() in BUSY_STATES]
        if busy:
            log.info(
                "%s %s is busy: %s",
                dag_id, run_id, ", ".join(f"{t.get('task_id')}={t.get('state')}" for t in busy),
            )  # fmt: skip
            return True
    return False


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
