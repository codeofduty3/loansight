"""Payment-trouble rules R1–R4 and R9, tiers 1–4, and the order within a tier (docs/model.md 6.1).

Rules and order are DuckDB SQL over ``gold.loan_snapshots`` columns, so the same definition runs on
the gold Parquet files in the pipeline, on a pandas DataFrame in a notebook, and on the fixture in
tests (``tests/fixtures/build_fixture.py`` builds the fixture's flags and ranks from this SQL).
``loan_flags`` returns rows in the ``gold.loan_flags`` column order; ``trouble_ranks`` gives
each payment-trouble loan its ``rank`` in the list.

Rules (field numbers are the Fannie Mae layout):

- R1: 30+ days late now (field 40 >= 1).
- R2: 60+ days late now (field 40 >= 2).
- R3: 30+ days late in any of the last 12 months, including now.
- R4: in forbearance now or in any of the last 6 months (field 102 = F).
- R9 = R1 or R3 or R4: the loan goes on the payment-trouble list. Otherwise it has a clean payment
  record and the model scores it.

Each loan gets the first tier it meets: 1 = R2, 2 = R1, 3 = R4, 4 = R3. Within a tier
(docs/model.md 6.1.1): tier 1 puts the most months behind first; tier 2 puts loans in forbearance
first, then the most late months in the last 12; tier 4 puts the most late months in the last 12
first; then every tier sorts by most recent late payment, then lowest credit score, then loan ID
so the order is fixed. Most recent late payment only orders tiers 3 and 4: a loan late now (tiers
1 and 2) was last late this month.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import duckdb

from loansight_common.schemas import LOAN_FLAGS

if TYPE_CHECKING:  # pandas only for type hints, so the fixture build can import this without it
    import pandas as pd

# Bump when a rule, tier, tier_reason text or the order within a tier changes.
RULES_VERSION = "r2-2026-12-11"

# Columns of gold.loan_snapshots the rules read.
INPUT_COLUMNS = (
    "loan_id",
    "release_month",
    "months_delinquent_now",
    "late_months_12m",
    "months_since_last_late",
    "in_forbearance_now",
    "forbearance_6m",
    "credit_score",
)

R1 = "months_delinquent_now >= 1"
R2 = "months_delinquent_now >= 2"
R3 = "late_months_12m >= 1"
R4 = "(in_forbearance_now OR forbearance_6m)"
R9 = f"({R1} OR {R3} OR {R4})"

TIER = f"""CASE WHEN {R2} THEN 1 WHEN {R1} THEN 2 WHEN {R4} THEN 3 WHEN {R3} THEN 4 END"""

_LATE_12M = "' of the last 12 months'"
TIER_REASON = f"""CASE
    WHEN {R2} THEN (months_delinquent_now * 30) || ' days late now'
                   || CASE WHEN in_forbearance_now THEN ', in forbearance' ELSE '' END
    WHEN {R1} THEN '30 days late now'
                   || CASE WHEN in_forbearance_now THEN ', in forbearance' ELSE '' END
                   || '; late ' || late_months_12m || {_LATE_12M}
    WHEN {R4} AND in_forbearance_now THEN 'In forbearance now'
    WHEN {R4} THEN 'In forbearance in the last 6 months'
    WHEN {R3} THEN 'Current now; late ' || late_months_12m || {_LATE_12M}
END"""

# Order within the payment-trouble list. Reads `tier` and the snapshot columns.
TROUBLE_ORDER_BY = """tier,
    CASE WHEN tier = 1 THEN -months_delinquent_now END,
    CASE WHEN tier = 2 THEN NOT in_forbearance_now END,
    CASE WHEN tier IN (2, 4) THEN -late_months_12m END,
    months_since_last_late,
    credit_score NULLS LAST,
    loan_id"""


def _connect(con: duckdb.DuckDBPyConnection | None) -> duckdb.DuckDBPyConnection:
    return con if con is not None else duckdb.connect()


def _source(snapshots: pd.DataFrame | str, con: duckdb.DuckDBPyConnection) -> str:
    """A FROM clause for the snapshots: a table or view name, or a DataFrame registered on ``con``."""
    if isinstance(snapshots, str):
        return snapshots
    missing = sorted(set(INPUT_COLUMNS) - set(snapshots.columns))
    if missing:
        raise ValueError(f"snapshots lack columns the rules need: {missing}")
    con.register("_rules_snapshots", snapshots)
    return "_rules_snapshots"


def loan_flags_sql(source: str) -> str:
    """SELECT for gold.loan_flags from a table or view of loan_snapshots rows."""
    return f"""
        SELECT loan_id, release_month,
               coalesce({R1}, false) AS r1_30dpd,
               coalesce({R2}, false) AS r2_60dpd,
               coalesce({R3}, false) AS r3_late_12m,
               coalesce({R4}, false) AS r4_forbearance_6m,
               coalesce({R9}, false) AS payment_trouble,
               {TIER} AS tier,
               {TIER_REASON} AS tier_reason,
               '{RULES_VERSION}' AS rules_version
        FROM {source}"""  # noqa: S608 - source is a table name or the registered DataFrame


def loan_flags(snapshots: pd.DataFrame | str, con: duckdb.DuckDBPyConnection | None = None) -> pd.DataFrame:
    """R1–R4, R9, the tier and its reason for every snapshot row, in ``gold.loan_flags`` column order."""
    con = _connect(con)
    df = con.execute(loan_flags_sql(_source(snapshots, con))).df()
    return df[list(LOAN_FLAGS.names)]


def trouble_ranks_sql(source: str) -> str:
    """SELECT of (loan_id, release_month, tier, rank) for the payment-trouble loans in each release."""
    return f"""
        WITH t AS (SELECT *, {TIER} AS tier FROM {source} WHERE coalesce({R9}, false))
        SELECT loan_id, release_month, tier,
               row_number() OVER (PARTITION BY release_month ORDER BY {TROUBLE_ORDER_BY}) AS rank
        FROM t"""  # noqa: S608 - source is a table name or the registered DataFrame


def trouble_ranks(
    snapshots: pd.DataFrame | str, con: duckdb.DuckDBPyConnection | None = None
) -> pd.DataFrame:
    """Rank in the payment-trouble list (1 = first) for every R9 loan, each release ranked on its own."""
    con = _connect(con)
    return con.execute(trouble_ranks_sql(_source(snapshots, con)) + " ORDER BY release_month, rank").df()
