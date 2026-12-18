"""Integration tests for the HMDA silver and gold jobs (D6, issue #18).

Runs the real jobs (local[2], file:// through the same Hadoop FileSystem moves
as s3a) over a small synthetic LAR year whose metro counts, shares and bands
are computed by hand below: three metros with distinct shares so the thirds
split is exactly low / middle / high, one metro crossing two states (its
states' counts must add up), applications outside any metro (99999, left out
of gold), an application with no age (8888, out of ``age_known``) and one with
age ``NA``, and rows the silver filters must drop (FHA, home improvement,
purchased loans).
"""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

import pytest

pyspark = pytest.importorskip("pyspark")

ROOT = Path(__file__).resolve().parents[1]  # pipeline/
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "spark_jobs")]

import bronze_hmda  # noqa: E402
import gold_hmda  # noqa: E402
import silver_hmda  # noqa: E402
from test_silver_fannie import spark_up  # noqa: E402

YEAR = 2024
VERSION = "testv1"
HEADER = [
    "activity_year",
    "lei",
    "state_code",
    "county_code",
    "derived_msa-md",
    "action_taken",
    "loan_type",
    "loan_purpose",
    "derived_race",
    "derived_ethnicity",
    "applicant_age_above_62",
]

NOT_HISP = "Not Hispanic or Latino"


def row(state, msa, action, race="White", eth=NOT_HISP, age="No", loan_type="1", purpose="1"):
    return [str(YEAR), "LEI000TEST", state, "44001", msa, action, loan_type, purpose, race, eth, age]


# Metro 10001 crosses RI and MA. Kept applications and their hand-computed facts:
#   10001: 6 apps (4 RI + 2 MA), 4 originations, 1 denial; race_known 5 (one
#          'Race Not Available'), minority 1 -> share 0.2; age_known 6, age62 1 -> 1/6
#   20002: 5 apps, 2 originations, 1 denial; race_known 4 — the Hispanic
#          application with no race is in neither count (minority is read only
#          off applications whose race is known, so the share stays within 1);
#          minority 2 of 4 known (one by ethnicity) -> 0.5; one age 8888 ->
#          age_known 4, age62 1 -> 1/4
#   30003: 4 apps, 3 originations, 1 denial; minority 3 of 4 -> 0.75; one age
#          'NA' -> age_known 3, age62 2 -> 2/3
#   99999: 2 apps outside any metro
# Shares 0.2 / 0.5 / 0.75 and 1/6 / 1/3 / 2/3 are distinct, so the tertile cut
# makes the three metros exactly low / middle / high on both dimensions.
RI_ROWS = [
    row("RI", "10001", "1", race="Black or African American", age="Yes"),
    row("RI", "10001", "1"),
    row("RI", "10001", "3"),
    row("RI", "10001", "2", race="Race Not Available"),
    row("RI", "20002", "1", eth="Hispanic or Latino", age="Yes"),
    row("RI", "20002", "3"),
    row("RI", "20002", "1", race="Asian", age="8888"),
    row("RI", "20002", "5"),
    row("RI", "20002", "2", race="Race Not Available", eth="Hispanic or Latino"),
    row("RI", "99999", "1"),
    row("RI", "99999", "1"),
    # dropped by the silver filters:
    row("RI", "10001", "1", loan_type="2"),  # FHA, not conventional
    row("RI", "10001", "1", purpose="2"),  # home improvement
    row("RI", "10001", "6"),  # purchased loan, no application outcome
]
MA_ROWS = [
    row("MA", "10001", "1"),
    row("MA", "10001", "1"),
    row("MA", "30003", "1", race="Black or African American", age="Yes"),
    row("MA", "30003", "1", race="Joint", age="Yes"),
    row("MA", "30003", "3", race="Asian"),
    row("MA", "30003", "1", age="NA"),
    # dropped by the silver filters:
    row("MA", "20002", "7", purpose="31"),  # preapproval, no application outcome
]
N_BRONZE = len(RI_ROWS) + len(MA_ROWS)  # 21
N_KEPT = 17


def write_csvs(input_dir: Path, rows_by_state: dict[str, list[list[str]]]) -> None:
    input_dir.mkdir(parents=True, exist_ok=True)
    for state, rows in rows_by_state.items():
        with (input_dir / f"state={state}.csv").open("w", newline="") as f:
            w = csv.writer(f)
            w.writerow(HEADER)
            w.writerows(rows)


def run_json(path: Path) -> dict:
    return json.loads(path.read_text())


def run_bronze(root: Path) -> int:
    spark_up()
    argv = [
        "--input-dir", str(root / "in"),
        "--year", str(YEAR),
        "--version", VERSION,
        "--output", (root / "bronze").as_uri(),
        "--metrics-out", str(root / "_bronze.json"),
    ]  # fmt: skip
    return bronze_hmda.main(argv)


def run_silver(root: Path) -> int:
    spark_up()
    argv = [
        "--bronze", (root / "bronze").as_uri(),
        "--year", str(YEAR),
        "--version", VERSION,
        "--silver", (root / "silver").as_uri(),
        "--metrics-out", str(root / "_silver.json"),
    ]  # fmt: skip
    return silver_hmda.main(argv)


def run_gold(root: Path) -> int:
    spark_up()
    argv = [
        "--silver", (root / "silver").as_uri(),
        "--gold", (root / "gold").as_uri(),
        "--year", str(YEAR),
        "--version", VERSION,
        "--metrics-out", str(root / "_gold.json"),
    ]  # fmt: skip
    return gold_hmda.main(argv)


@pytest.fixture(scope="module")
def lake(tmp_path_factory):
    """Bronze then silver, built once: bronze/, silver/, and the metrics."""
    root = tmp_path_factory.mktemp("hmda_lake")
    write_csvs(root / "in", {"RI": RI_ROWS, "MA": MA_ROWS})
    assert run_bronze(root) == 0
    assert run_silver(root) == 0, run_json(root / "_silver.json")
    return root


def test_silver_keeps_the_studied_universe(lake):
    m = run_json(lake / "_silver.json")
    assert m["status"] == "ok"
    assert m["bronze_row_count"] == N_BRONZE
    assert m["row_count"] == N_KEPT == m["parquet_row_count"]
    spark = spark_up()
    clean = spark.read.parquet((lake / "silver" / "hmda_clean").as_uri())
    rows = clean.collect()
    assert len(rows) == N_KEPT
    assert {r["hmda_year"] for r in rows} == {YEAR}
    # the filters really dropped the FHA / home-improvement / no-outcome rows
    assert all(r["loan_purpose"] in ("1", "31", "32") for r in rows)
    assert all(r["action_taken"] in ("1", "2", "3", "4", "5") for r in rows)
    # applicant_age_above_62 is kept exactly as HMDA reports it
    assert sorted({r["applicant_age_above_62"] for r in rows}) == ["8888", "NA", "No", "Yes"]
    spark.stop()


@pytest.fixture(scope="module")
def context(lake):
    assert run_gold(lake) == 0, run_json(lake / "_gold.json")
    spark = spark_up()
    rows = {
        r["msa"]: r.asDict() for r in spark.read.parquet((lake / "gold" / "hmda_context").as_uri()).collect()
    }
    spark.stop()
    return rows, run_json(lake / "_gold.json")


def test_context_counts_and_cross_state_metro(context):
    rows, m = context
    assert m["status"] == "ok"
    assert set(rows) == {"10001", "20002", "30003"}  # 99999 left out
    assert m["outside_metro_applications"] == 2
    assert m["applications"] == 15
    ten = rows["10001"]  # 4 RI + 2 MA applications added together
    assert ten["applications"] == 6
    assert ten["originations"] == 4
    assert ten["denials"] == 1
    assert ten["denial_rate"] == pytest.approx(1 / 6)
    assert {r["hmda_year"] for r in rows.values()} == {YEAR}


def test_minority_share_and_bands(context):
    rows, _ = context
    assert rows["10001"]["race_known"] == 5  # 'Race Not Available' left out
    assert rows["10001"]["minority_share"] == pytest.approx(0.2)
    # the Hispanic application with no race joins neither count: the share is
    # read only off applications whose race is known, so it can never pass 1
    assert rows["20002"]["race_known"] == 4
    assert rows["20002"]["minority"] == 2
    assert rows["20002"]["minority_share"] == pytest.approx(0.5)  # one by ethnicity
    assert rows["30003"]["minority_share"] == pytest.approx(0.75)  # 'Joint' counts
    assert [rows[m]["minority_band"] for m in ("10001", "20002", "30003")] == ["low", "middle", "high"]


def test_denial_rates_for_minority_and_62_plus_applicants(context):
    rows, _ = context
    # 10001: the one minority application (Black, approved) and the one 62+ application (approved)
    assert (rows["10001"]["minority_denials"], rows["10001"]["minority"]) == (0, 1)
    assert rows["10001"]["minority_denial_rate"] == pytest.approx(0.0)
    assert (rows["10001"]["age62_denials"], rows["10001"]["age62"]) == (0, 1)
    assert rows["10001"]["age62_denial_rate"] == pytest.approx(0.0)
    # 30003: three minority applications, one of them (Asian) denied; two 62+ applications, both approved
    assert (rows["30003"]["minority_denials"], rows["30003"]["minority"]) == (1, 3)
    assert rows["30003"]["minority_denial_rate"] == pytest.approx(1 / 3)
    assert (rows["30003"]["age62_denials"], rows["30003"]["age62"]) == (0, 2)
    assert rows["30003"]["age62_denial_rate"] == pytest.approx(0.0)


def test_age62_share_leaves_out_unknown_ages(context):
    rows, _ = context
    assert rows["20002"]["age_known"] == 4  # the 8888 application is left out
    assert rows["20002"]["age62_share"] == pytest.approx(1 / 4)
    assert rows["30003"]["age_known"] == 3  # the 'NA' application is left out
    assert rows["30003"]["age62_share"] == pytest.approx(2 / 3)
    assert rows["10001"]["age62_share"] == pytest.approx(1 / 6)
    assert [rows[m]["age62_band"] for m in ("10001", "20002", "30003")] == ["low", "middle", "high"]


def test_silver_fails_when_nothing_is_left(tmp_path):
    """A year with no conventional purchase/refi applications must stop, not
    write an empty silver partition."""
    write_csvs(tmp_path / "in", {"RI": [row("RI", "10001", "1", loan_type="2")]})
    assert run_bronze(tmp_path) == 0
    assert run_silver(tmp_path) == silver_hmda.EXIT_DQ
    m = run_json(tmp_path / "_silver.json")
    assert m["status"] == "failed_dq"
    assert not (tmp_path / "silver" / "hmda_clean").exists()
