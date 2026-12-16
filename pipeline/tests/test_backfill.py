"""The fannie_backfill DAG (D7, #19): its month plan in loansight.backfill, the
daily stop's backfill check in loansight.instance, and the DAG shape. No
network, no AWS; the DAG tests skip themselves when Airflow is absent (CI does
not install it)."""

from __future__ import annotations

import sys
from itertools import pairwise
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src")]

from loansight import backfill, instance, storage  # noqa: E402
from loansight.config import get_settings  # noqa: E402
from loansight.release import LATEST_KEY  # noqa: E402


@pytest.fixture
def cfg(monkeypatch):
    monkeypatch.setenv("S3_BUCKET", "loansight-test")
    monkeypatch.delenv("S3_ROOT", raising=False)
    monkeypatch.setenv("FANNIE_QUARTERS", "2019Q1-2020Q4")
    return get_settings()


@pytest.fixture
def ingested(monkeypatch, cfg):
    """An S3 stand-in holding a release whose newest quarter is 2020Q2."""
    box = {
        cfg.path(LATEST_KEY): {"release": "r-2020Q2", "manifest": "manifests/r-2020Q2.json"},
        cfg.path("manifests/r-2020Q2.json"): {
            "quarters": [{"quarter": q} for q in ("2019Q1", "2019Q2", "2019Q3", "2019Q4", "2020Q1", "2020Q2")]
        },
    }
    monkeypatch.setattr(storage, "get_json", lambda cfg, key: box.get(key))
    return box


# ------------------------------------------------------------- backfill.py --


def test_quarter_ends_are_oldest_first():
    assert backfill.quarter_ends(["2019Q3", "2019Q1", "2020Q4"]) == ["2019-03", "2019-09", "2020-12"]


def test_newest_ingested_month_reads_the_live_manifest(cfg, ingested):
    assert backfill.newest_ingested_month(cfg) == "2020-06"


def test_plan_defaults_to_every_month_up_to_silver(cfg, ingested):
    planned = backfill.plan(cfg)
    assert planned["months"] == ["2019-03", "2019-06", "2019-09", "2019-12", "2020-03", "2020-06"]
    assert (planned["from_month"], planned["to_month"]) == ("2019-03", "2020-06")


def test_plan_takes_a_range(cfg, ingested):
    assert backfill.plan(cfg, "2019-09", "2020-03")["months"] == ["2019-09", "2019-12", "2020-03"]
    assert backfill.plan(cfg, " 2020-06 ", "")["months"] == ["2020-06"]


@pytest.mark.parametrize(
    ("from_month", "to_month", "match"),
    [
        ("2019-04", "", "quarter-end"),
        ("", "2020-12", "past the newest month in silver"),
        ("2020-03", "2019-12", "after to_month"),
    ],
)
def test_plan_rejects_bad_ranges(cfg, ingested, from_month, to_month, match):
    with pytest.raises(ValueError, match=match):
        backfill.plan(cfg, from_month, to_month)


def test_plan_needs_silver_loaded(cfg, monkeypatch):
    monkeypatch.setattr(storage, "get_json", lambda cfg, key: None)
    with pytest.raises(RuntimeError, match="load silver first"):
        backfill.plan(cfg)


# ------------------------------------------------------------- instance.py --


def test_dag_running_counts_that_dags_running_runs(monkeypatch):
    calls = []

    def fake_count(kind, dag_id, states):
        calls.append((kind, dag_id, states))
        return 1

    monkeypatch.setattr(instance, "_sdk_count", fake_count)
    assert instance.dag_running("fannie_backfill")
    assert calls == [("dr", "fannie_backfill", ["running"])]


def test_dag_running_is_false_with_no_runs_or_a_failed_count(monkeypatch):
    monkeypatch.setattr(instance, "_sdk_count", lambda *args: 0)
    assert not instance.dag_running("fannie_backfill")
    monkeypatch.undo()
    assert not instance.dag_running("fannie_backfill")  # no task supervisor: the count fails


# -------------------------------------------------------------- DAG shape --


def _dag(monkeypatch):
    pytest.importorskip("airflow")
    monkeypatch.setenv("FANNIE_QUARTERS", "2019Q1-2020Q4")
    sys.path.insert(0, str(ROOT / "dags"))
    sys.modules.pop("fannie_backfill", None)
    import fannie_backfill as dag_module

    return dag_module, dag_module.fannie_backfill()


def test_backfill_chains_every_month_oldest_first(monkeypatch):
    mod, dag = _dag(monkeypatch)
    months = ["2019-03", "2019-06", "2019-09", "2019-12", "2020-03", "2020-06", "2020-09", "2020-12"]
    releases = [mod.release_task_id(m) for m in months]
    chain = ["load_silver", "plan_months", *releases, "risk_steps", "stop_instance"]
    for upstream, downstream in pairwise(chain):
        assert dag.get_task(downstream).upstream_task_ids == {upstream}
    assert dag.schedule is None or dag.timetable.summary in ("None", "Never")
    assert dag.max_active_runs == 1
    assert dag.dagrun_timeout is None


def test_backfill_triggers_wait_and_never_retry(monkeypatch):
    _, dag = _dag(monkeypatch)
    for task_id in ("load_silver", "release_2019_03"):
        trigger = dag.get_task(task_id)
        assert trigger.trigger_dag_id == "fannie_release"
        assert trigger.wait_for_completion
        assert trigger.retries == 0
        assert trigger.trigger_rule == "none_failed"
    assert dag.get_task("load_silver").conf == {}
    assert dag.get_task("release_2019_03").conf == {"release": "2019-03"}
    risk = dag.get_task("risk_steps")
    assert risk.trigger_dag_id == "risk_backfill"
    assert risk.wait_for_completion
    assert risk.retries == 0
    assert risk.trigger_rule == "none_failed"
    assert dag.get_task("stop_instance").trigger_rule == "all_done"
    fail_run = dag.get_task("fail_run")
    assert fail_run.trigger_rule == "one_failed"
    assert fail_run.upstream_task_ids == {t for t in dag.task_ids if t not in ("fail_run", "stop_instance")}
    # Airflow reserves run ids starting "backfill__" for its own backfills.
    assert not dag.get_task("release_2019_03").trigger_run_id.startswith("backfill__")


class _Ti:
    def __init__(self, months):
        self.months = months

    def xcom_pull(self, task_ids):
        assert task_ids == "plan_months"
        return {"months": self.months}


def test_a_month_outside_the_plan_skips(monkeypatch):
    _, dag = _dag(monkeypatch)
    from airflow.exceptions import AirflowSkipException

    with pytest.raises(AirflowSkipException, match="outside"):
        dag.get_task("release_2020_12").execute({"ti": _Ti(["2019-03"]), "params": {}})
    with pytest.raises(AirflowSkipException, match="load_silver is false"):
        dag.get_task("load_silver").execute({"ti": _Ti([]), "params": {"load_silver": False}})


class _PlanTi:
    def __init__(self, planned):
        self.planned = planned

    def xcom_pull(self, task_ids):
        assert task_ids == "plan_months"
        return self.planned


def test_risk_range_starts_at_the_first_served_release():
    assert backfill.risk_range({"from_month": "2019-03", "to_month": "2026-06"}) == {
        "start_release": "2022-03",
        "end_release": "2026-06",
    }
    assert backfill.risk_range({"from_month": "2024-06", "to_month": "2026-06"})["start_release"] == "2024-06"
    assert backfill.risk_range({"from_month": "2019-03", "to_month": "2021-12"}) is None


def test_risk_steps_skips_when_off_or_nothing_is_served(monkeypatch):
    _, dag = _dag(monkeypatch)
    from airflow.exceptions import AirflowSkipException

    risk = dag.get_task("risk_steps")
    early = _PlanTi({"from_month": "2019-03", "to_month": "2020-12", "months": []})
    with pytest.raises(AirflowSkipException, match="risk_steps is false"):
        risk.execute({"ti": early, "params": {"risk_steps": False}})
    with pytest.raises(AirflowSkipException, match="before the first served release"):
        risk.execute({"ti": early, "params": {"risk_steps": True}})


def test_risk_steps_passes_the_served_range_and_keeps_the_instance_on(monkeypatch):
    mod, dag = _dag(monkeypatch)
    sent = {}
    monkeypatch.setattr(mod.TriggerDagRunOperator, "execute", lambda self, ctx: sent.update(self.conf))
    planned = {"from_month": "2019-03", "to_month": "2026-06", "months": []}
    dag.get_task("risk_steps").execute({"ti": _PlanTi(planned), "params": {"risk_steps": True}})
    assert sent == {"start_release": "2022-03", "end_release": "2026-06", "stop_instance": False}
