"""Hand-made gold rows for the watchlist, list movement and fairness tests: one row per case."""

from __future__ import annotations

from datetime import date

import duckdb
import pandas as pd

from loansight_common.releases import parse_release
from loansight_common.schemas import Table, check_duckdb

PREV, NOW = "2025-03", "2025-06"


def snap(
    loan_id: str,
    release: str = NOW,
    *,
    dq: int = 0,
    late12: int = 0,
    since: int = 36,
    forb: bool = False,
    forb6: bool = False,
    score: float | None = 700,
    state: str = "CA",
    msa: str = "11111",
    upb: float = 100_000.0,
    servicer: str | None = "Big Bank, N.A.",
) -> dict:
    """The ``gold.loan_snapshots`` columns the rules, the list and the fairness report read."""
    return {
        "servicer": servicer,
        "loan_id": loan_id,
        "release_month": parse_release(release),
        "months_delinquent_now": dq,
        "late_months_12m": max(late12, 1 if dq else 0),
        "months_since_last_late": 0 if dq else since,
        "in_forbearance_now": forb,
        "forbearance_6m": forb or forb6,
        "credit_score": score,
        "property_state": state,
        "msa": msa,
        "current_upb": upb,
    }


def frame(rows: list[dict]) -> pd.DataFrame:
    df = pd.DataFrame(rows)
    df["credit_score"] = df["credit_score"].astype("Float64")
    return df


def outcome(
    loan_id: str,
    release: str = NOW,
    *,
    default_month: date | None = None,
    outcome: str | None = None,
    status: str = "complete",
) -> dict:
    return {
        "loan_id": loan_id,
        "release_month": parse_release(release),
        "default_next_12m": default_month is not None,
        "default_month": default_month,
        "outcome": outcome or ("defaulted" if default_month else "active"),
        "outcome_status": status,
    }


def score(loan_id: str, release: str, rank_in_tier: int, pd_calibrated: float) -> dict:
    return {
        "loan_id": loan_id,
        "release_month": parse_release(release),
        "rank_in_tier": rank_in_tier,
        "pd_calibrated": pd_calibrated,
    }


def schema_problems(table: Table, df: pd.DataFrame) -> list[str]:
    """``check_duckdb`` on ``df`` loaded into an empty table built from the gold schema."""
    con = duckdb.connect()
    con.execute(table.duckdb_ddl())
    con.register("_df", df)
    con.execute(f'INSERT INTO "{table.name}" SELECT * FROM _df')
    return check_duckdb(con, {table.name: table})
