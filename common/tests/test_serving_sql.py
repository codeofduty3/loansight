"""The serving-only tables' SQL (serving_sql.py) on a small synthetic world.

Two served releases: 2025-06 (complete outcomes) and 2025-09 (live). Loans:
L1 listed at both, L2 active and never listed, L3 listed at the live release only,
L4 prepaid before the live release, L5 defaulted on the book (no zero-balance code).
"""

from __future__ import annotations

from datetime import date

import duckdb
import pytest

from loansight_common import serving_sql as sv

LIVE = "DATE '2025-09-01'"


@pytest.fixture
def con() -> duckdb.DuckDBPyConnection:
    c = duckdb.connect()
    c.execute("""
        CREATE TABLE served AS SELECT unnest([DATE '2025-06-01', DATE '2025-09-01']) AS release_month;
        CREATE TABLE snapshots (
            loan_id VARCHAR, release_month DATE, acquisition_quarter VARCHAR,
            property_state VARCHAR, msa VARCHAR, current_upb DOUBLE
        );
        INSERT INTO snapshots VALUES
            ('L1', DATE '2025-06-01', '2023Q1', 'RI', '39300', 200000),
            ('L1', DATE '2025-09-01', '2023Q1', 'RI', '39300', 198000),
            ('L2', DATE '2025-06-01', '2023Q1', 'RI', '39300', 150000),
            ('L2', DATE '2025-09-01', '2023Q1', 'RI', '39300', 149000),
            ('L3', DATE '2025-09-01', '2024Q2', 'VT', '00000', 300000),
            ('L4', DATE '2025-06-01', '2023Q1', 'RI', '39300', 120000),
            ('L5', DATE '2025-06-01', '2023Q1', 'VT', '00000', 180000);
        -- servicer (field 6) is null for every loan unless a test sets it
        ALTER TABLE snapshots ADD COLUMN servicer VARCHAR;
        CREATE TABLE flags AS
        SELECT loan_id, release_month,
               loan_id IN ('L1', 'L3') AS r1_30dpd, false AS r2_60dpd,
               false AS r3_late_12m, false AS r4_forbearance_6m,
               loan_id IN ('L1', 'L3') AS payment_trouble,
               CASE WHEN loan_id IN ('L1', 'L3') THEN 1 END AS tier,
               CASE WHEN loan_id IN ('L1', 'L3') THEN 'late' END AS tier_reason
        FROM snapshots;
        CREATE TABLE outcomes AS
        SELECT loan_id, release_month,
               loan_id = 'L5' AS default_next_12m,
               CASE WHEN loan_id = 'L5' THEN 'defaulted' ELSE 'active' END AS outcome,
               'complete' AS outcome_status
        -- Like gold: loan_outcomes has no partition for the live release (gold_fannie_mae.py writes
        -- the four releases before t). risk-backfill rehearsal, Dec 15 2026: an inner join dropped
        -- every live-release row from listed_loans and portfolio_summary.
        FROM snapshots WHERE release_month < DATE '2025-09-01';
        CREATE TABLE scores AS
        SELECT loan_id, release_month, 0.12 AS pd_calibrated, '[]' AS top_drivers
        FROM snapshots WHERE loan_id IN ('L1', 'L3');
        CREATE TABLE watchlist AS
        SELECT loan_id, release_month, 1 AS rank, 1 AS tier, 1 AS rank_in_tier
        FROM snapshots WHERE loan_id IN ('L1', 'L3');
        CREATE TABLE performance (
            loan_id VARCHAR, month DATE, months_delinquent INT, in_forbearance BOOLEAN,
            modified BOOLEAN, current_upb DOUBLE, current_interest_rate DOUBLE,
            zero_balance_code VARCHAR, zero_balance_date DATE, acquisition_quarter VARCHAR
        );
        INSERT INTO performance VALUES
            -- L1: one row too old for loan_history (37 months before first listing), one inside.
            ('L1', DATE '2022-05-01', 0, false, false, 210000, 6.5, NULL, NULL, '2023Q1'),
            ('L1', DATE '2025-09-01', 1, false, false, 198000, 6.5, NULL, NULL, '2023Q1'),
            ('L4', DATE '2025-06-01', 0, false, false, 120000, 6.0, NULL, NULL, '2023Q1'),
            ('L4', DATE '2025-08-01', NULL, false, false, 0, NULL, '01', DATE '2025-08-01', '2023Q1'),
            -- L5: ok in June, then a default spell with no zero-balance code.
            ('L5', DATE '2025-06-01', 0, false, false, 180000, 7.0, NULL, NULL, '2023Q1'),
            ('L5', DATE '2025-07-01', 3, false, false, 180000, 7.0, NULL, NULL, '2023Q1'),
            ('L5', DATE '2025-08-01', 4, false, false, 180000, 7.0, NULL, NULL, '2023Q1');
    """)
    return c


def _listed(con):
    con.execute(
        "CREATE OR REPLACE TEMP TABLE listed AS "
        + sv.listed_loans_sql("watchlist", "snapshots", "flags", "outcomes", "scores", "served", LIVE)
    )
    return con


def test_listed_loans_nulls_outcomes_at_the_live_release(con):
    rows = (
        _listed(con)
        .execute("SELECT release_month, default_next_12m FROM listed WHERE loan_id = 'L1' ORDER BY 1")
        .fetchall()
    )
    assert [r[1] for r in rows] == [False, None]
    assert con.execute("SELECT count(*) FROM listed").fetchone()[0] == 3  # L1 twice, L3 once
    live = con.execute(
        "SELECT DISTINCT outcome, outcome_status FROM listed WHERE release_month = DATE '2025-09-01'"
    ).fetchall()
    assert live == [("active", "so_far")]


def test_loan_history_window_starts_36_months_before_first_listing(con):
    _listed(con)
    months = con.execute(
        "SELECT month FROM (" + sv.loan_history_sql("listed", "performance") + ") "
        "WHERE loan_id = 'L1' ORDER BY 1"
    ).fetchall()
    # First listed 2025-06: the 2022-05 row is outside the 36-month window.
    assert [m[0].isoformat() for m in months] == ["2025-09-01"]


def test_portfolio_summary_counts_and_live_nulls(con):
    sql = sv.portfolio_summary_sql("snapshots", "flags", "outcomes", "scores", "watchlist", "served", LIVE)
    june_ri = con.execute(
        f"SELECT active_loans, trouble_loans FROM ({sql}) "
        "WHERE release_month = DATE '2025-06-01' AND property_state = 'RI'"
    ).fetchone()
    assert june_ri == (3, 1)  # L1, L2, L4 active; L1 in trouble
    live_rows = con.execute(
        f"SELECT defaults_next_12m, default_rate FROM ({sql}) WHERE release_month = DATE '2025-09-01'"
    ).fetchall()
    assert live_rows
    assert all(r == (None, None) for r in live_rows)
    live_ri = con.execute(
        f"SELECT active_loans, trouble_loans, outcome_status FROM ({sql}) "
        "WHERE release_month = DATE '2025-09-01' AND property_state = 'RI'"
    ).fetchone()
    assert live_ri == (2, 1, "so_far")  # L1 and L2 active at the live release; L1 in trouble


def test_portfolio_summary_splits_by_servicer_and_names_blanks(con):
    """A blank field 6 (null servicer) is its own group, 'Not reported', so the groups add up."""
    con.execute(
        "UPDATE snapshots SET servicer = CASE loan_id WHEN 'L1' THEN 'Alpha Servicer' "
        "WHEN 'L2' THEN 'Beta Servicer' ELSE NULL END"  # L4 is blank
    )
    sql = sv.portfolio_summary_sql("snapshots", "flags", "outcomes", "scores", "watchlist", "served", LIVE)
    rows = con.execute(
        f"SELECT servicer, active_loans, trouble_loans FROM ({sql}) "
        "WHERE release_month = DATE '2025-06-01' AND property_state = 'RI' ORDER BY servicer"
    ).fetchall()
    assert rows == [("Alpha Servicer", 1, 1), ("Beta Servicer", 1, 0), ("Not reported", 1, 0)]
    assert sum(r[1] for r in rows) == 3  # the RI total is unchanged


def test_loan_index_outcomes_and_spell_dating(con):
    idx = con.execute(
        "SELECT loan_id, final_outcome, outcome_month FROM ("
        + sv.loan_index_sql("snapshots", "performance")
        + ") ORDER BY loan_id"
    ).fetchall()
    by_loan = {r[0]: (r[1], r[2].isoformat() if r[2] else None) for r in idx}
    assert by_loan["L4"] == ("prepaid", "2025-08-01")
    # L5 left the snapshots by defaulting with no zero-balance code: dated at the
    # first month of the final delinquency spell.
    assert by_loan["L5"] == ("defaulted", "2025-07-01")
    assert by_loan["L1"][0] == "active"
    # L2 was snapshotted but has no performance rows here: not in the index.
    assert "L2" not in by_loan


def test_code_labels_rows_are_unique_and_nonempty(con):
    rows = con.execute(sv.code_labels_sql()).fetchall()
    assert len(rows) == len(sv.CODE_LABEL_ROWS) > 20
    assert len({(f, c) for f, c, _ in rows}) == len(rows)


def test_queue_results_counts_each_order_and_marks_complete_releases():
    """Tier 1 in 2025-06: the chosen order and the rule's first 2 catch one default each, the
    model's first 2 both. 2025-09 is open and unscored: no model count, not complete."""
    c = duckdb.connect()
    c.execute("""
        CREATE TABLE wl (loan_id VARCHAR, release_month DATE, tier INT, order_source VARCHAR,
                         rank_in_tier INT, rule_rank_in_tier INT, pd_calibrated DOUBLE);
        CREATE TABLE ll (loan_id VARCHAR, release_month DATE, default_next_12m BOOLEAN,
                         outcome_status VARCHAR);
        INSERT INTO wl VALUES
            ('A', DATE '2025-06-01', 1, 'rule', 1, 1, 0.1),
            ('B', DATE '2025-06-01', 1, 'rule', 2, 3, 0.9),
            ('C', DATE '2025-06-01', 1, 'rule', 3, 2, 0.5),
            ('D', DATE '2025-09-01', 1, 'rule', 1, 1, NULL);
        INSERT INTO ll VALUES
            ('A', DATE '2025-06-01', false, 'complete'),
            ('B', DATE '2025-06-01', true, 'complete'),
            ('C', DATE '2025-06-01', true, 'complete'),
            ('D', DATE '2025-09-01', NULL, 'so_far');
    """)
    rows = c.execute(sv.queue_results_sql("wl", "ll", queue_size=2) + " ORDER BY release_month").fetchall()
    assert rows == [
        (date(2025, 6, 1), 1, "rule", 3, 2, 1, 1, 2, True),
        (date(2025, 9, 1), 1, "rule", 1, 0, 0, 0, None, False),
    ]


# ------------------------------------------------------------------ typical_values (Risk Explainer)
def test_typical_values_has_percentiles_per_release_and_feature_with_two_loans():
    """Only features with at least two loans on the list at a release get a row; the rest are left out."""
    c = duckdb.connect()
    cols = ", ".join(f'"{f}" DOUBLE' for f in sv.TYPICAL_FEATURES)
    c.execute(f"CREATE TABLE lst (release_month DATE, {cols})")
    nulls = ", ".join("NULL" for _ in sv.TYPICAL_FEATURES)
    # dti: three loans at 2025-06 (30, 36, 40); a single loan at 2025-09 (no typical value)
    c.execute(f"INSERT INTO lst VALUES (DATE '2025-06-01', {nulls})")
    c.execute(f"INSERT INTO lst VALUES (DATE '2025-06-01', {nulls})")
    c.execute(f"INSERT INTO lst VALUES (DATE '2025-06-01', {nulls})")
    c.execute(f"INSERT INTO lst VALUES (DATE '2025-09-01', {nulls})")
    c.execute(
        "UPDATE lst SET dti = CASE WHEN release_month = DATE '2025-06-01' THEN "
        "CASE WHEN rowid = 0 THEN 30 WHEN rowid = 1 THEN 36 ELSE 40 END ELSE 22 END"
    )
    rows = c.execute(
        f"SELECT release_month, feature, n, p25, median, p75 FROM ({sv.typical_values_sql('lst')}) "
        "ORDER BY 1, 2"
    ).fetchall()
    assert rows == [(date(2025, 6, 1), "dti", 3, 33.0, 36.0, 38.0)]


def test_typical_values_features_are_numeric_listed_loans_columns_only():
    from loansight_common.schemas import LISTED_LOANS

    names = set(LISTED_LOANS.names)
    assert set(sv.TYPICAL_FEATURES) <= names
    assert {"tier", "pd_calibrated"}.isdisjoint(sv.TYPICAL_FEATURES)
