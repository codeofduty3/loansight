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

from loansight_common.serving_sql import TYPICAL_FEATURES, TYPICAL_MIN_LOANS

# Kept under the names the explainer and its tests use; the definitions live in common/.
NUMERIC = TYPICAL_FEATURES
MIN_LOANS = TYPICAL_MIN_LOANS

TYPICAL_ROWS_SQL = "SELECT feature, n, p25, median, p75 FROM typical_values WHERE release_month = ?"


def typical_from_rows(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """``typical_values`` rows for one release as {feature: {median, p25, p75, n}}. A feature with fewer
    than ``MIN_LOANS`` values has no row in the table, so it has no entry here."""
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        n = r["n"] or 0
        if r["feature"] not in NUMERIC or n < MIN_LOANS:
            continue
        out[r["feature"]] = {
            "median": _round(r["median"]),
            "p25": _round(r["p25"]),
            "p75": _round(r["p75"]),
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
