"""Point-in-time features for a release month t (docs/model.md section 4).

The single definition of every loan_snapshots behavior column and of the
origination transforms. All inputs come from months t-35 .. t — never later
(the point-in-time rule, docs/model.md section 3). The Spark gold job mirrors
these for scale; its dq_gold step recomputes a sample of loans with these
functions, using only months up to t, and requires an exact match. That one
check enforces both the point-in-time rule and that the two implementations
agree. Plain Python on purpose: no Spark or pandas, so every component can
import it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from loansight_common.labels import FORBEARANCE_CODE, months_between

LOOKBACK_MONTHS = 36  # behavior windows cover t-35 .. t; "since" counts cap here
LATE_DELINQUENCY = 1  # field 40 >= 1: 30 or more days late


@dataclass(frozen=True)
class BehaviorMonth:
    """One loan-month from silver, as the feature logic sees it."""

    month: date  # silver `period`
    months_delinquent: int | None  # field 40; None in the exit month
    borrower_assistance: str | None  # field 102; "F" = forbearance
    modified: str | None  # field 42; "Y" = modified
    loan_age: int | None  # field 16
    current_interest_rate: float | None  # field 9, %
    current_upb: float | None  # field 12, $


def behavior_features(months: list[BehaviorMonth], t: date, orig_interest_rate: float | None) -> dict:
    """The payment-behavior, assistance and status-at-t columns for one loan.

    `months` may contain the loan's whole history in any order; only
    t-35 .. t is used. The caller must have checked eligibility at t
    (labels.is_eligible), so a row at t exists.
    """
    window = sorted(
        (r for r in months if 0 <= months_between(r.month, t) < LOOKBACK_MONTHS),
        key=lambda r: r.month,
    )
    at_t = window[-1]
    if at_t.month != t:
        raise ValueError(f"no row at t={t}; eligibility must be checked first")

    late = [
        r.month for r in window if r.months_delinquent is not None and r.months_delinquent >= LATE_DELINQUENCY
    ]
    forb = [r.month for r in window if r.borrower_assistance == FORBEARANCE_CODE]

    def since(latest: date | None) -> int:
        return LOOKBACK_MONTHS if latest is None else min(months_between(latest, t), LOOKBACK_MONTHS)

    rate = at_t.current_interest_rate
    return {
        # Payment behavior (months up to t)
        "months_delinquent_now": at_t.months_delinquent or 0,
        "late_months_6m": sum(1 for m in late if months_between(m, t) < 6),
        "late_months_12m": sum(1 for m in late if months_between(m, t) < 12),
        "ever_late_3y": bool(late),
        "months_since_last_late": since(max(late) if late else None),
        # Assistance and changes
        "in_forbearance_now": at_t.borrower_assistance == FORBEARANCE_CODE,
        "forbearance_6m": any(months_between(m, t) < 6 for m in forb),
        "ever_forbearance_3y": bool(forb),
        "months_since_forbearance": since(max(forb) if forb else None),
        "modified": at_t.modified == "Y",
        # Status at t
        "loan_age": at_t.loan_age,
        "current_interest_rate": rate,
        "rate_change": None
        if rate is None or orig_interest_rate is None
        else round(rate - orig_interest_rate, 3),
        "current_upb": at_t.current_upb,
    }


def snapshot_origination(orig: dict) -> dict:
    """The origination columns of a snapshot row, from one silver
    fannie_origination record (docs/model.md section 4.1 and 4.7)."""
    scores = [
        s for s in (orig.get("credit_score_borrower"), orig.get("credit_score_coborrower")) if s is not None
    ]
    return {
        "property_state": orig.get("property_state"),
        "msa": orig.get("msa"),
        "credit_score": min(scores) if scores else None,
        "has_co_borrower": orig.get("credit_score_coborrower") is not None,
        "num_borrowers": orig.get("num_borrowers"),
        "orig_ltv": orig.get("orig_ltv"),
        "orig_cltv": orig.get("orig_cltv"),
        "dti": orig.get("dti"),
        "orig_interest_rate": orig.get("orig_interest_rate"),
        "orig_upb": orig.get("orig_upb"),
        "orig_loan_term": orig.get("orig_loan_term"),
        "loan_purpose": orig.get("loan_purpose"),
        "occupancy_status": orig.get("occupancy_status"),
        "property_type": orig.get("property_type"),
        "num_units": orig.get("num_units"),
        "first_time_homebuyer": orig.get("first_time_homebuyer"),
        "channel": orig.get("channel"),
        "special_eligibility": orig.get("special_eligibility"),
        "mi_pct": orig.get("mi_pct") if orig.get("mi_pct") is not None else 0,  # blank means no MI
        "high_balance": orig.get("high_balance") == "Y",
        # Kept in gold, not model inputs (docs/model.md section 4.7)
        "amortization_type": orig.get("amortization_type"),
        "prepayment_penalty": orig.get("prepayment_penalty"),
    }


# The full loan_snapshots column order (proposal 5.4 gold table design, plus
# docs/model.md 4.7). Moves to schemas.py when issue S2 lands.
SNAPSHOT_COLUMNS = (
    "loan_id",
    "release_month",
    "acquisition_quarter",
    "property_state",
    "msa",
    "credit_score",
    "has_co_borrower",
    "num_borrowers",
    "orig_ltv",
    "orig_cltv",
    "dti",
    "orig_interest_rate",
    "orig_upb",
    "orig_loan_term",
    "loan_purpose",
    "occupancy_status",
    "property_type",
    "num_units",
    "first_time_homebuyer",
    "channel",
    "special_eligibility",
    "mi_pct",
    "high_balance",
    "amortization_type",
    "prepayment_penalty",
    "months_delinquent_now",
    "late_months_6m",
    "late_months_12m",
    "ever_late_3y",
    "months_since_last_late",
    "in_forbearance_now",
    "forbearance_6m",
    "ever_forbearance_3y",
    "months_since_forbearance",
    "modified",
    "loan_age",
    "current_interest_rate",
    "rate_change",
    "current_upb",
)

OUTCOME_COLUMNS = (
    "loan_id",
    "release_month",
    "default_next_12m",
    "default_month",
    "outcome",
    "outcome_month",
    "months_observed",
    "outcome_status",
    "updated_release",
)
