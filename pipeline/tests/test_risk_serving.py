"""Unit tests for the D7 risk wiring: the model-in-use walk and the DAG shapes.

No network, no AWS. The DAG-shape tests skip themselves when Airflow is absent
(CI does not install it)."""

from __future__ import annotations

import itertools
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src")]

from loansight.risk_tasks import model_in_use  # noqa: E402

pd = pytest.importorskip("pandas")


def _registry(rows):
    return pd.DataFrame(rows, columns=["trained_at", "model_version", "promoted", "artifact_path"])


def test_model_in_use_none_without_a_registry():
    assert model_in_use(None) is None
    assert model_in_use(_registry([])) is None


def test_model_in_use_keeps_the_champion_through_failed_refits():
    registry = _registry(
        [
            ("2026-01-01", "2025-06_r1", True, "s3://b/models/2025-06_r1/"),
            ("2026-02-01", "2025-09_r1", False, "s3://b/models/2025-09_r1/"),
            ("2026-03-01", "2025-12_r1", False, "s3://b/models/2025-12_r1/"),
        ]
    )
    assert model_in_use(registry) == ("2025-06_r1", "s3://b/models/2025-06_r1/")


def test_model_in_use_takes_the_latest_promotion_by_trained_at():
    registry = _registry(
        [
            # Out of order on purpose: the walk sorts by trained_at.
            ("2026-03-01", "2025-12_r1", True, "s3://b/models/2025-12_r1/"),
            ("2026-01-01", "2025-06_r1", True, "s3://b/models/2025-06_r1/"),
        ]
    )
    assert model_in_use(registry) == ("2025-12_r1", "s3://b/models/2025-12_r1/")


def test_model_in_use_first_row_counts_even_unpromoted():
    # The very first retrain's refit is the model in use even if its row says
    # kept_current (there was nothing to keep).
    registry = _registry([("2026-01-01", "2025-06_r1", False, "s3://b/models/2025-06_r1/")])
    assert model_in_use(registry) == ("2025-06_r1", "s3://b/models/2025-06_r1/")


# ------------------------------------------------------------------- DAG shapes --


def test_fannie_release_runs_risk_steps_after_gold():
    pytest.importorskip("airflow")
    sys.path.insert(0, str(ROOT / "dags"))
    import fannie_release as dag_module

    dag = dag_module.fannie_release()
    order = [
        "record_gold_auto",
        "rules_and_tiers",
        "retrain_model",
        "score_trouble_loans",
        "build_watchlist",
        "fairness_report",
        "export_serving",
    ]
    for upstream, downstream in itertools.pairwise(order):
        assert upstream in dag.get_task(downstream).upstream_task_ids, (upstream, downstream)
    # The param path still ends at gold.
    assert dag.get_task("record_gold").downstream_task_ids == set()


def test_risk_backfill_shape():
    pytest.importorskip("airflow")
    sys.path.insert(0, str(ROOT / "dags"))
    import risk_backfill as dag_module

    dag = dag_module.risk_backfill()
    assert dag.timetable.summary in ("None", "Never, external triggers only")
    assert dag.dagrun_timeout is not None
    assert dag.dagrun_timeout.total_seconds() == 8 * 3600
    assert set(dag.params) >= {"start_release", "end_release"}
    export = dag.get_task("export_serving")
    assert "run_risk_steps" in export.upstream_task_ids
