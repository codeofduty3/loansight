"""The default definition and the 12-month outcome (docs/model.md sections 2 and 5).

This module is the single definition of "default", eligibility and the
outcome label. The Spark gold job mirrors these rules for scale, and its
dq_gold step recomputes a sample of loans with these functions and requires
an exact match, so the two cannot drift apart (AGENTS.md: contracts live in
common/). Plain Python on purpose: no Spark, pandas or Airflow, so notebooks,
the API and tests can all import it.

A "month row" here is one silver fannie_performance record, reduced to the
fields the label needs.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

# Zero-balance codes (field 44). 01 = prepaid in full. 02/03/09/15 are the
# default outcomes (third-party sale, short sale, deed-in-lieu, note sale).
# Anything else non-blank (e.g. 06 repurchase, 16/96 servicing transfers) is
# an exit that is neither a default nor a prepayment.
PREPAY_ZB_CODE = "01"
DEFAULT_ZB_CODES = frozenset({"02", "03", "09", "15"})

# Borrower assistance plan (field 102): F = forbearance. Delinquency during
# an approved forbearance is not a default (docs/model.md section 2).
FORBEARANCE_CODE = "F"

# A loan is 90+ days delinquent when field 40 >= 3.
DEFAULT_DELINQUENCY = 3

OUTCOME_WINDOW_MONTHS = 12


@dataclass(frozen=True)
class MonthRow:
    """One loan-month from silver, as the label logic sees it."""

    month: date  # silver `period` (first day of the reporting month)
    months_delinquent: int | None  # field 40; None in the exit month ("XX")
    borrower_assistance: str | None  # field 102; "F" = forbearance
    zero_balance_code: str | None  # field 44; None while the loan is active


def is_default_month(row: MonthRow) -> bool:
    """90+ days delinquent in a month not under forbearance, or a default
    zero-balance code. Same definition as notebook 03 and docs/model.md."""
    if row.zero_balance_code in DEFAULT_ZB_CODES:
        return True
    return (
        row.months_delinquent is not None
        and row.months_delinquent >= DEFAULT_DELINQUENCY
        and row.borrower_assistance != FORBEARANCE_CODE
    )


def is_eligible(row_at_t: MonthRow | None) -> bool:
    """Eligible for a snapshot at month t: has a record at t, has not exited
    (field 44 blank at t), and is not in default at t. A loan that defaulted
    earlier and cured is eligible again (docs/model.md section 2)."""
    if row_at_t is None:
        return False
    return row_at_t.zero_balance_code is None and not is_default_month(row_at_t)


def add_months(month: date, n: int) -> date:
    y, m = divmod((month.year * 12 + month.month - 1) + n, 12)
    return date(y, m + 1, 1)


def months_between(earlier: date, later: date) -> int:
    return (later.year - earlier.year) * 12 + (later.month - earlier.month)


def outcome_for_loan(months: list[MonthRow], t: date, data_through: date) -> dict:
    """The loan_outcomes row for one eligible loan snapshotted at month t.

    `months` is every silver month for the loan (any order); only months in
    the window t+1 .. t+12 are used. `data_through` is the last month the
    current release has data for: it decides how much of the window can be
    seen. The window is observed up to min(data_through, t+12) whether or not
    the loan still reports (an exited loan stops sending rows, but its window
    still closes with the data). While the window is open, `default_next_12m`
    is True only if the loan has already defaulted (docs/model.md: `so_far`).
    """
    window_end = add_months(t, OUTCOME_WINDOW_MONTHS)
    window = sorted((r for r in months if t < r.month <= window_end), key=lambda r: r.month)

    default_month = next((r.month for r in window if is_default_month(r)), None)
    exit_row = next((r for r in window if r.zero_balance_code is not None), None)

    if default_month is not None:
        outcome, outcome_month = "defaulted", default_month
    elif exit_row is not None:
        outcome = "prepaid" if exit_row.zero_balance_code == PREPAY_ZB_CODE else "other_exit"
        outcome_month = exit_row.month
    else:
        outcome, outcome_month = "active", None

    months_observed = max(0, min(months_between(t, data_through), OUTCOME_WINDOW_MONTHS))
    return {
        "default_next_12m": default_month is not None,
        "default_month": default_month,
        "outcome": outcome,
        "outcome_month": outcome_month,
        "months_observed": months_observed,
        "outcome_status": "complete" if months_observed >= OUTCOME_WINDOW_MONTHS else "so_far",
    }
