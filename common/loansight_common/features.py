"""Point-in-time features for a release month t (docs/model.md section 4).

The single definition of every loan_snapshots behavior column and of the
origination transforms. All inputs come from months t-35 .. t — never later
(the point-in-time rule, docs/model.md section 3). The one exception looks one
month further back: `cures_36m` counts a cure in month t-35 when month t-36 was
late, as tested in issue #22. The Spark gold job mirrors
these for scale; its dq_gold step recomputes a sample of loans with these
functions, using only months up to t, and requires an exact match. That one
check enforces both the point-in-time rule and that the two implementations
agree. Plain Python on purpose: no Spark or pandas, so every component can
import it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from itertools import pairwise

from loansight_common.labels import FORBEARANCE_CODE, months_between
from loansight_common.schemas import GOLD_TABLES

LOOKBACK_MONTHS = 36  # behavior windows cover t-35 .. t; "since" counts cap here
LATE_DELINQUENCY = 1  # field 40 >= 1: 30 or more days late
WORST_DQ_CAP = 6  # worst_dq_12m stops at 6 months behind, as tested (issue #22)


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
    servicer: str | None = None  # field 6, silver `servicer_name`


def behavior_features(months: list[BehaviorMonth], t: date, orig_interest_rate: float | None) -> dict:
    """The payment-behavior, assistance and status-at-t columns for one loan.

    `months` may contain the loan's whole history in any order; only
    t-35 .. t is used (and t-36, as the month before a cure in t-35). The
    caller must have checked eligibility at t
    (labels.is_eligible), so a row at t exists.
    """
    # One month more than the window, so a cure in month t-35 can see month t-36.
    reach = sorted(
        (r for r in months if 0 <= months_between(r.month, t) <= LOOKBACK_MONTHS),
        key=lambda r: r.month,
    )
    window = [r for r in reach if months_between(r.month, t) < LOOKBACK_MONTHS]
    at_t = window[-1]
    if at_t.month != t:
        raise ValueError(f"no row at t={t}; eligibility must be checked first")

    late = [
        r.month for r in window if r.months_delinquent is not None and r.months_delinquent >= LATE_DELINQUENCY
    ]
    forb = [r.month for r in window if r.borrower_assistance == FORBEARANCE_CODE]

    def since(latest: date | None) -> int:
        return LOOKBACK_MONTHS if latest is None else min(months_between(latest, t), LOOKBACK_MONTHS)

    def dq(r: BehaviorMonth) -> int:
        return r.months_delinquent or 0

    dq_now = dq(at_t)
    current = [r.month for r in window if dq(r) == 0]
    last_12 = [r for r in window if months_between(r.month, t) < 12]
    # A cure: a current month whose previous record was 30+ days late.
    cures = sum(
        1
        for prev, r in pairwise(reach)
        if months_between(r.month, t) < LOOKBACK_MONTHS
        and dq(r) == 0
        and prev.months_delinquent is not None
        and prev.months_delinquent >= LATE_DELINQUENCY
    )

    rate = at_t.current_interest_rate
    return {
        # Payment behavior (months up to t)
        "months_delinquent_now": dq_now,
        "late_months_6m": sum(1 for m in late if months_between(m, t) < 6),
        "late_months_12m": sum(1 for m in late if months_between(m, t) < 12),
        "ever_late_3y": bool(late),
        "months_since_last_late": since(max(late) if late else None),
        # L_trouble_v2 inputs (docs/model.md 4.2.1)
        "consec_late": (since(max(current) if current else None) if dq_now >= LATE_DELINQUENCY else 0),
        "worst_dq_12m": min(max((dq(r) for r in last_12), default=0), WORST_DQ_CAP),
        "cures_36m": cures,
        # Assistance and changes
        "in_forbearance_now": at_t.borrower_assistance == FORBEARANCE_CODE,
        "forbearance_6m": any(months_between(m, t) < 6 for m in forb),
        "ever_forbearance_3y": bool(forb),
        "months_since_forbearance": since(max(forb) if forb else None),
        "forb_months_12m": sum(1 for m in forb if months_between(m, t) < 12),
        "modified": at_t.modified == "Y",
        # Status at t
        "loan_age": at_t.loan_age,
        "current_interest_rate": rate,
        "rate_change": None
        if rate is None or orig_interest_rate is None
        else round(rate - orig_interest_rate, 3),
        "current_upb": at_t.current_upb,
        "servicer": at_t.servicer,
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


# The gold column order, from the table definitions in schemas.py (S2). The pipeline selects
# these, so the gold tables and the contract can't drift apart.
SNAPSHOT_COLUMNS = tuple(GOLD_TABLES["loan_snapshots"].names)

OUTCOME_COLUMNS = tuple(GOLD_TABLES["loan_outcomes"].names)
