"""Integration tests for the gold job (D4, issue #16).

Loads silver from the committed fixture, then replays three releases the way
the backfill will (2019-03, 2019-06, 2019-09). Every run's dq_gold already
recomputes every loan with the common/ functions on months <= t only — the
point-in-time check — so a run that returns 0 has proven the Spark mirror
matches the shared definition. The asserts below pin the hand-computed facts
of the fixture on top of that.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

pyspark = pytest.importorskip("pyspark")

ROOT = Path(__file__).resolve().parents[1]  # pipeline/
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "spark_jobs"), str(ROOT.parent / "common")]

import gold_fannie_mae  # noqa: E402
import silver_fannie_mae  # noqa: E402
from test_silver_fannie import FIXTURES, LAYOUT_VERSION, LAYOUTS, Q, spark_up  # noqa: E402


@pytest.fixture(scope="module")
def lake(tmp_path_factory):
    """Silver loaded once from the r2 fixture (months 2019-01 .. 2019-09)."""
    root = tmp_path_factory.mktemp("lake")
    silver, _gold = root / "silver", root / "gold"
    spark_up()
    code = silver_fannie_mae.main(
        [
            "--input-dir",
            str(FIXTURES / "r2"),
            "--quarter",
            Q,
            "--release",
            "r-gold-test",
            "--layouts",
            str(LAYOUTS),
            "--layout-version",
            LAYOUT_VERSION,
            "--silver",
            silver.as_uri(),
            "--metrics-out",
            str(root / "silver_metrics.json"),
        ]
    )
    assert code == 0
    return root


def run_gold(lake_root: Path, release: str) -> tuple[int, dict]:
    spark_up()
    metrics = lake_root / f"gold_metrics_{release}.json"
    code = gold_fannie_mae.main(
        [
            "--silver",
            (lake_root / "silver").as_uri(),
            "--gold",
            (lake_root / "gold").as_uri(),
            "--release",
            release,
            "--metrics-out",
            str(metrics),
        ]
    )
    return code, json.loads(metrics.read_text())


def read(lake_root: Path, table: str):
    return spark_up().read.parquet((lake_root / "gold" / table).as_uri())


def loan(i: int) -> str:
    return f"1000000{i:05d}"


def test_three_release_replay(lake):
    # 2019-03: every loan has a row and none is in default yet.
    code, m = run_gold(lake, "2019-03")
    assert code == 0, m
    assert m["snapshot_rows"] == 40
    assert m["outcome_releases"] == []  # nothing before the first release
    assert m["dq"]["mismatches"] == 0

    # 2019-06: loan 05 prepaid in April, loan 06 is 90+ days delinquent.
    code, m = run_gold(lake, "2019-06")
    assert code == 0, m
    assert m["snapshot_rows"] == 38
    assert m["outcome_releases"] == ["2019-03"]

    # 2019-09: loan 08 exits with a default code at t.
    code, m = run_gold(lake, "2019-09")
    assert code == 0, m
    assert m["snapshot_rows"] == 37
    assert m["outcome_releases"] == ["2019-03", "2019-06"]
    assert m["dq"]["sample_size"] == 37  # every snapshot loan recomputed with common/
    # The cache holds the window only: t-36 is before the fixture's first month,
    # so every fixture row up to t is in it (months 2019-01 .. 2019-09).
    assert m["window_start"] == "2016-09-01"
    assert m["window_rows"] > 0

    snaps = read(lake, "loan_snapshots")
    assert {r["release"] for r in snaps.select("release").distinct().collect()} == {
        "2019-03",
        "2019-06",
        "2019-09",
    }

    march = snaps.filter("release = '2019-03'")
    row6 = march.filter(f"loan_id = '{loan(6)}'").collect()[0]
    assert row6["months_delinquent_now"] == 1  # 30 days late at t
    assert row6["late_months_6m"] == 1
    assert row6["months_since_last_late"] == 0
    assert row6["ever_late_3y"] is True

    sept = snaps.filter("release = '2019-09'")
    assert sept.filter(f"loan_id = '{loan(5)}'").count() == 0  # prepaid: gone
    assert sept.filter(f"loan_id = '{loan(6)}'").count() == 0  # in default: not eligible
    assert sept.filter(f"loan_id = '{loan(8)}'").count() == 0  # exited at t
    row7 = sept.filter(f"loan_id = '{loan(7)}'").collect()[0]
    assert row7["in_forbearance_now"] is True
    assert row7["forbearance_6m"] is True
    assert row7["months_since_forbearance"] == 0
    assert row7["late_months_12m"] == 0
    row0 = sept.filter(f"loan_id = '{loan(0)}'").collect()[0]
    assert row0["credit_score"] == 640  # lower of 640 and 650
    assert row0["has_co_borrower"] is True
    assert float(row0["rate_change"]) == 0.0


def test_trouble_v2_columns(lake):
    """The five L_trouble_v2 inputs (docs/model.md 4.2.1), written by the replay above."""
    snaps = read(lake, "loan_snapshots")
    march = {r["loan_id"]: r for r in snaps.filter("release = '2019-03'").collect()}
    sept = {r["loan_id"]: r for r in snaps.filter("release = '2019-09'").collect()}

    late = march[loan(6)]  # current in February, 30 days late in March
    assert (late["consec_late"], late["worst_dq_12m"], late["cures_36m"]) == (1, 1, 0)
    cured = march[loan(10)]  # 30 days late in February, current in March
    assert (cured["consec_late"], cured["worst_dq_12m"], cured["cures_36m"]) == (0, 1, 1)
    assert sept[loan(10)]["cures_36m"] == 1
    assert sept[loan(7)]["forb_months_12m"] == 6  # April to September
    assert march[loan(0)]["forb_months_12m"] == 0

    assert march[loan(11)]["servicer"] == "Mortgage Servicing LLC"
    assert sept[loan(11)]["servicer"] == "Big Bank, N.A."  # moved in July: the servicer at t
    assert sept[loan(9)]["servicer"] is None  # field 6 blank


def test_outcomes_refresh_as_windows_grow(lake):
    outcomes = read(lake, "loan_outcomes")

    march = {r["loan_id"]: r for r in outcomes.filter("release = '2019-03'").collect()}
    assert len(march) == 40
    # Refreshed by the 2019-09 run: six window months observed now.
    assert all(r["months_observed"] == 6 and r["outcome_status"] == "so_far" for r in march.values())
    assert all(str(r["updated_release"]) == "2019-09-01" for r in march.values())
    assert march[loan(5)]["outcome"] == "prepaid"
    assert march[loan(5)]["default_next_12m"] is False  # prepaid is a clean zero
    assert str(march[loan(5)]["outcome_month"]) == "2019-04-01"
    assert march[loan(6)]["outcome"] == "defaulted"
    assert str(march[loan(6)]["default_month"]) == "2019-05-01"  # 90 days late in May
    assert march[loan(8)]["outcome"] == "defaulted"
    assert str(march[loan(8)]["default_month"]) == "2019-09-01"
    assert march[loan(0)]["outcome"] == "active"

    june = {r["loan_id"]: r for r in outcomes.filter("release = '2019-06'").collect()}
    assert len(june) == 38
    assert june[loan(8)]["outcome"] == "defaulted"
    assert all(r["months_observed"] == 3 for r in june.values())


def test_dag_wires_the_gold_branch():
    """Triggered with the release param, the DAG skips the watch path and runs
    build_gold -> record_gold; scheduled runs (param empty) take the watch path."""
    pytest.importorskip("airflow")
    sys.path.insert(0, str(ROOT / "dags"))
    import fannie_release as dag_module

    dag = dag_module.fannie_release()
    assert dag.params["release"] == ""  # scheduled runs default to the watch path
    gold = dag.get_task("build_gold")
    assert gold.application.endswith("gold_fannie_mae.py")
    assert "--release" in gold.application_args
    assert {t.task_id for t in gold.upstream_list} == {"choose_mode"}
    assert {t.task_id for t in gold.downstream_list} == {"record_gold"}
    assert "choose_mode" in {t.task_id for t in dag.get_task("detect_release").upstream_list}


def test_window_start_is_the_snapshot_reach_or_an_older_outcome_window():
    from datetime import date

    t = date(2026, 6, 1)
    four_back = gold_fannie_mae.outcome_releases(t, [])
    assert gold_fannie_mae.window_start(t, four_back) == date(2023, 6, 1)  # t-36
    # A corrected release far back reaches past the snapshot's 36 months.
    corrected = gold_fannie_mae.outcome_releases(t, ["2021-03"])
    assert gold_fannie_mae.window_start(t, corrected) == date(2021, 4, 1)
