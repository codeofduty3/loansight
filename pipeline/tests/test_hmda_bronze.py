"""Unit tests for the hmda_bronze DAG's quiet-day path.

When wait_for_new_hmda times out with nothing to load (soft_fail), every
planning task skips — but write_manifests and write_context_manifests run
anyway (trigger_rule none_failed) and receive None instead of their upstream
lists. They must skip, not crash: on the stop-start deployment the 23-hour
timeout is processed at the next boot, so this is the normal end of a quiet
day, not an edge case. Seen crashing with TypeError on the cloud run
scheduled__2026-12-16 (4 attempts each). Like the DAG-shape tests in
test_daily_run.py, these skip themselves when Airflow is absent."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src")]


def _dag():
    pytest.importorskip("airflow")
    sys.path.insert(0, str(ROOT / "dags"))
    import hmda_bronze as dag_module

    return dag_module.hmda_bronze()


def test_write_manifests_skips_when_nothing_was_loaded():
    task = _dag().get_task("write_manifests")
    from airflow.exceptions import AirflowSkipException

    assert task.trigger_rule == "none_failed"  # why None can reach it at all
    for years, downloads in ((None, None), ([], [])):
        with pytest.raises(AirflowSkipException):
            task.python_callable(years, downloads)


def test_write_context_manifests_skips_when_nothing_was_loaded():
    task = _dag().get_task("write_context_manifests")
    from airflow.exceptions import AirflowSkipException

    assert task.trigger_rule == "none_failed"
    for years in (None, []):
        with pytest.raises(AirflowSkipException):
            task.python_callable(years)
