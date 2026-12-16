"""Typical values of the payment-trouble list, so the Risk Explainer can compare a loan's drivers with them.

For every numeric column of ``listed_loans`` the typical value is the median and the 25th and 75th
percentile of the loans on the list at one release (``quantile_cont``), with the count the percentiles
are based on. ``get_loan`` attaches the typical value of each driver's feature to the driver, with the
loan's value's position against it and the driver's odds multiplier. Nothing here is a
threshold written in code: every number comes from the serving file at the release the loan is read at.
"""

from __future__ import annotations

import math
from typing import Any

from loansight_common.schemas import LISTED_LOANS, ColType

# Not compared: the tier has its own item in the explanation, and pd_calibrated is the probability itself.
NOT_COMPARED = frozenset({"tier", "pd_calibrated"})
# A percentile of one loan is that loan's value: no typical value below two loans on the list.
MIN_LOANS = 2
NUMERIC = tuple(
    c.name
    for c in LISTED_LOANS.columns
    if c.type in (ColType.INT, ColType.DECIMAL) and c.name not in NOT_COMPARED
)


def typical_sql() -> str:
    """One row per release: for each numeric column, its count and its 25th, 50th and 75th percentile
    over the loans on the list at that release (``release_month`` is the parameter). Column names come
    from ``common/`` only, never from the request."""
    parts = []
    for c in NUMERIC:
        parts.append(
            f"count({c}) AS {c}__n, quantile_cont({c}, 0.25) AS {c}__p25, "
            f"quantile_cont({c}, 0.5) AS {c}__median, quantile_cont({c}, 0.75) AS {c}__p75"
        )
    return f"SELECT {', '.join(parts)} FROM {LISTED_LOANS.name} WHERE release_month = ?"  # noqa: S608


def typical_from_row(row: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """``typical_sql``'s row as {feature: {median, p25, p75, n}}; a column with fewer than ``MIN_LOANS``
    values has no entry."""
    out: dict[str, dict[str, Any]] = {}
    for c in NUMERIC:
        n = row.get(f"{c}__n") or 0
        if n < MIN_LOANS:
            continue
        out[c] = {
            "median": _round(row[f"{c}__median"]),
            "p25": _round(row[f"{c}__p25"]),
            "p75": _round(row[f"{c}__p75"]),
            "n": int(n),
        }
    return out


def position(value: Any, typical: dict[str, Any] | None) -> str | None:
    """Where the loan's value sits against the middle half of the list: below the 25th percentile,
    within the 25th to 75th, or above the 75th. None when there is no value or no typical value."""
    if value is None or typical is None:
        return None
    if value < typical["p25"]:
        return "below_typical"
    if value > typical["p75"]:
        return "above_typical"
    return "within_typical"


def odds_multiplier(contribution: float) -> float:
    """exp(contribution): how many times this term multiplies the odds of default, against a loan at the
    model's average for the feature. A term of 0 gives 1, which leaves the odds unchanged."""
    return round(math.exp(contribution), 2)


def odds_change_pct(contribution: float) -> int:
    """The change in the odds of default this term causes, in whole percent, against a loan at the model's
    average for the feature: (exp(contribution) - 1) x 100. Computed from the unrounded weight, so it is
    exact to the percent; 0 leaves the odds unchanged."""
    return round((math.exp(contribution) - 1) * 100)


# Features whose values are percentages (DTI 49%, LTV 95%): their typical values are shown with a %.
PERCENT_FEATURES = frozenset(
    {"dti", "orig_ltv", "orig_cltv", "mi_pct", "orig_interest_rate", "current_interest_rate"}
)


def display(feature: str, x: float) -> str:
    """A typical value as the explanation shows it: ``36%``, ``38.5``, ``720``."""
    text = str(int(x)) if float(x).is_integer() else f"{x:.2f}".rstrip("0").rstrip(".")
    return f"{text}%" if feature in PERCENT_FEATURES else text


def _round(x: Any) -> float:
    return round(float(x), 2)
