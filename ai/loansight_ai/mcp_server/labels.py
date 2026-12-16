"""Plain-words labels for a loan's top drivers, for example ``DTI 49%`` (``Driver.label`` in the API spec).

``top_drivers`` in the serving file stores only (feature, contribution); the label is built here from
the feature and the loan's own value, in the wording the fixture uses for ``watchlist.reason``.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

_BOOL = {
    "ever_late_3y": ("Late in the last 3 years", "Not late in the last 3 years"),
    "ever_forbearance_3y": ("Forbearance in the last 3 years", "No forbearance in the last 3 years"),
    "in_forbearance_now": ("In forbearance now", "Not in forbearance now"),
    "forbearance_6m": ("Forbearance in the last 6 months", "No forbearance in the last 6 months"),
    "modified": ("Loan modified", "Loan not modified"),
    "has_co_borrower": ("Has a co-borrower", "No co-borrower"),
    "high_balance": ("High-balance loan", "Not a high-balance loan"),
}

_NUM: dict[str, Callable[[Any], str]] = {
    "credit_score": lambda v: f"Credit score {int(v)}",
    "dti": lambda v: f"DTI {v}%",
    "orig_ltv": lambda v: f"LTV {v}%",
    "orig_cltv": lambda v: f"Combined LTV {v}%",
    "orig_interest_rate": lambda v: f"Rate at origination {v}%",
    "current_interest_rate": lambda v: f"Current rate {v}%",
    "rate_change": lambda v: f"Rate change {round(v, 2)} points",
    "loan_age": lambda v: f"Loan age {v} months",
    "num_borrowers": lambda v: f"Borrowers: {v}",
    "num_units": lambda v: f"Units: {v}",
    "mi_pct": lambda v: f"Mortgage insurance {v}%",
    "orig_upb": lambda v: f"Loan amount ${v:,.0f}",
    "current_upb": lambda v: f"Unpaid balance ${v:,.0f}",
    "orig_loan_term": lambda v: f"Term {v} months",
    "months_delinquent_now": lambda v: (
        "Not delinquent now" if v == 0 else f"{v} month{'' if v == 1 else 's'} delinquent now"
    ),
    "late_months_6m": lambda v: f"Late {v} of the last 6 months",
    "late_months_12m": lambda v: f"Late {v} of the last 12 months",
    "months_since_last_late": lambda v: _last_late(v),
    "months_since_forbearance": lambda v: f"Last forbearance {v} months ago",
    # Inputs of the payment-trouble model L_trouble_v2 (docs/model.md 4.2.1) that appear as drivers
    "tier": lambda v: f"Tier {v} ({TIER_RULE[int(v)]})",
    "consec_late": lambda v: f"Late {v} months in a row",
    "worst_dq_12m": lambda v: (
        f"{v} or more payments behind in the last 12 months"
        if v == 6
        else f"Up to {v} payments behind in the last 12 months"
    ),
    "cures_36m": lambda v: f"Caught up {v} times in the last 3 years",
    "forb_months_12m": lambda v: f"Forbearance {v} of the last 12 months",
}


# What each tier means, in the words the payment rule uses (docs/model.md 6.1); shown next to the tier.
TIER_RULE: dict[int, str] = {
    1: "60+ days late now",
    2: "30 days late now",
    3: "in forbearance now or in the last 6 months",
    4: "current now, late in the last 12 months",
}


def _last_late(months: Any) -> str:
    """``Last late payment: this month``, ``Last late payment: 5 months ago``."""
    m = int(months)
    if m == 0:
        return "Last late payment: this month"
    if m == 1:
        return "Last late payment: 1 month ago"
    return f"Last late payment: {m} months ago"


def driver_label(feature: str, value: Any, code_text: str | None = None) -> str:
    """``DTI 49%``, ``Late in the last 3 years``, ``Loan purpose: Cash-out refinance``."""
    name = feature.replace("_", " ").capitalize()
    if value is None:
        return f"{name} not reported"
    if feature in _BOOL:
        yes, no = _BOOL[feature]
        return yes if value else no
    if feature in _NUM:
        try:
            return _NUM[feature](value)
        except (TypeError, ValueError):
            return f"{name} {value}"
    return f"{name}: {code_text or value}"
