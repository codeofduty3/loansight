"""Contract test: the fixture passes the same check as the real serving file.

The .duckdb is real Fannie Mae loans, so it lives in the DVC remote, not in Git: `make fixture-pull`.
Without it these tests skip, unless LOANSIGHT_REQUIRE_FIXTURE is set (CI sets it once it can pull).
"""

import os
from pathlib import Path

import duckdb
import pytest

from loansight_common.schemas import ServingPointer, check_serving

FIXTURES = Path(__file__).resolve().parents[2] / "tests" / "fixtures"
POINTER = FIXTURES / "serving" / "current.json"
FIXTURE_FILE = FIXTURES / ServingPointer.model_validate_json(POINTER.read_text()).path

if not FIXTURE_FILE.exists():
    message = f"{FIXTURE_FILE.name} not pulled: run `make fixture-pull` (needs AWS access to the DVC remote)"
    if os.environ.get("LOANSIGHT_REQUIRE_FIXTURE"):
        raise RuntimeError(message)
    pytest.skip(message, allow_module_level=True)


@pytest.fixture(scope="module")
def con():
    pointer = ServingPointer.model_validate_json(POINTER.read_text())
    c = duckdb.connect(str(FIXTURES / pointer.path), read_only=True)
    yield c
    c.close()


def test_fixture_passes_the_contract():
    assert check_serving(POINTER) == []


def test_fixture_has_complete_open_and_live_releases(con):
    statuses = dict(
        con.execute(
            "SELECT strftime(release_month, '%Y-%m'), min(outcome_status) FROM listed_loans GROUP BY 1"
        ).fetchall()
    )
    assert statuses == {"2025-06": "complete", "2025-12": "so_far", "2026-06": "so_far"}
    live_outcomes = con.execute(
        "SELECT count(default_next_12m) FROM listed_loans WHERE release_month = DATE '2026-06-01'"
    ).fetchone()[0]
    assert live_outcomes == 0


def test_fixture_has_every_tier_with_a_full_review_queue_and_both_order_sources(con):
    rows = con.execute("""
        SELECT strftime(release_month, '%Y-%m'), tier, count(*), min(rank_in_tier), max(rank_in_tier),
               count(DISTINCT order_source)
        FROM watchlist GROUP BY 1, 2
    """).fetchall()
    by = {(r, t): (n, lo, hi, sources) for r, t, n, lo, hi, sources in rows}
    for release in ("2025-06", "2025-12", "2026-06"):
        for tier in (1, 2, 3, 4):
            n, lo, hi, sources = by[(release, tier)]
            assert n >= 50, (release, tier, n)  # the 50-loan review queue can fill
            assert (lo, hi) == (1, n)
            assert sources == 1  # one order per tier
    sources = {r[0] for r in con.execute("SELECT DISTINCT order_source FROM watchlist").fetchall()}
    assert sources == {"rule", "model"}


def test_fixture_ranks_follow_tier_then_rank_in_tier(con):
    bad = con.execute("""
        SELECT count(*) FROM (
            SELECT rank,
                   row_number() OVER (PARTITION BY release_month ORDER BY tier, rank_in_tier) AS expected
            FROM watchlist
        ) WHERE rank <> expected
    """).fetchone()[0]
    assert bad == 0


def test_fixture_covers_find_a_loan_cases(con):
    outcomes = {r[0] for r in con.execute("SELECT DISTINCT final_outcome FROM loan_index").fetchall()}
    assert {"active", "defaulted", "prepaid"} <= outcomes


def test_check_serving_catches_a_changed_file(tmp_path):
    (tmp_path / "serving").mkdir()
    pointer = ServingPointer.model_validate_json(POINTER.read_text())
    (tmp_path / pointer.path).write_bytes((FIXTURES / pointer.path).read_bytes() + b"x")
    (tmp_path / "serving" / "current.json").write_text(POINTER.read_text())
    problems = check_serving(tmp_path / "serving" / "current.json")
    assert any("SHA-256" in p for p in problems)


def test_check_serving_reports_a_missing_file(tmp_path):
    (tmp_path / "serving").mkdir()
    (tmp_path / "serving" / "current.json").write_text(POINTER.read_text())
    assert check_serving(tmp_path / "serving" / "current.json")[0].endswith("serving file missing")


def test_fixture_has_hmda_bands_for_every_release(con):
    rows = con.execute("""
        SELECT strftime(release_month, '%Y-%m'), group_type,
               min(hmda_year), max(hmda_year), count(DISTINCT group_value)
        FROM fairness_report WHERE group_type <> 'state' GROUP BY 1, 2
    """).fetchall()
    years = {"2025-06": 2024, "2025-12": 2024, "2026-06": 2025}
    assert len(rows) == 6
    for release, _, lo, hi, bands in rows:
        assert lo == hi == years[release]
        assert bands == 2  # above_median and at_or_below_median
