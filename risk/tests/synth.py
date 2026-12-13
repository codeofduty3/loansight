"""Synthetic gold rows for the model and retrain tests: every ``gold.loan_snapshots`` column.

Defaults depend on payment history and credit score, so a model has something to learn.
"""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd

from loansight_common.schemas import LOAN_OUTCOMES, LOAN_SNAPSHOTS

STATES = ["CA", "TX", "FL", "NY", "MA"]
SERVICERS = ["Big Bank", "Other", "Small Servicer"]


def snapshots(n: int, release: date, *, seed: int = 0, prefix: str = "L") -> pd.DataFrame:
    """``n`` loan_snapshots rows for one release; about half have payment trouble."""
    rng = np.random.default_rng(seed)
    dq = rng.choice([0, 0, 0, 1, 2, 3, 6], n)
    forb = rng.random(n) < 0.08
    late12 = np.where(dq > 0, np.maximum(dq, rng.integers(1, 7, n)), rng.choice([0, 0, 1, 2, 4], n))
    late6 = np.minimum(late12, rng.integers(0, 7, n))
    since = np.where(dq > 0, 0, np.where(late12 > 0, rng.integers(1, 12, n), 36))
    score = rng.integers(580, 820, n).astype(float)
    score[rng.random(n) < 0.02] = np.nan
    df = pd.DataFrame(
        {
            "loan_id": [f"{prefix}{i:06d}" for i in range(n)],
            "release_month": release,
            "acquisition_quarter": "2019Q1",
            "property_state": rng.choice(STATES, n),
            "msa": "00000",
            "credit_score": pd.array(score, dtype="Int64"),
            "has_co_borrower": rng.random(n) < 0.4,
            "num_borrowers": rng.integers(1, 3, n),
            "orig_ltv": rng.integers(50, 97, n),
            "orig_cltv": rng.integers(50, 97, n),
            "dti": rng.integers(10, 50, n),
            "orig_interest_rate": rng.uniform(2.5, 7.5, n).round(3),
            "orig_upb": rng.uniform(80_000, 700_000, n).round(0),
            "orig_loan_term": rng.choice([180, 360], n),
            "loan_purpose": rng.choice(["P", "C", "R"], n),
            "occupancy_status": rng.choice(["P", "S", "I"], n),
            "property_type": rng.choice(["SF", "CO", "PU"], n),
            "num_units": 1,
            "first_time_homebuyer": rng.choice(["Y", "N"], n),
            "channel": rng.choice(["R", "B", "C"], n),
            "special_eligibility": rng.choice(["7", "H", "9"], n),
            "mi_pct": rng.choice([0.0, 25.0, 30.0], n),
            "high_balance": rng.random(n) < 0.05,
            "amortization_type": "FRM",
            "prepayment_penalty": "N",
            "months_delinquent_now": dq,
            "late_months_6m": late6,
            "late_months_12m": late12,
            "ever_late_3y": late12 > 0,
            "months_since_last_late": since,
            "in_forbearance_now": forb,
            "forbearance_6m": forb | (rng.random(n) < 0.03),
            "ever_forbearance_3y": forb | (rng.random(n) < 0.1),
            "months_since_forbearance": np.where(forb, 0, 36),
            "modified": rng.random(n) < 0.03,
            "loan_age": rng.integers(6, 80, n),
            "current_interest_rate": 5.0,
            "rate_change": 0.0,
            "current_upb": 200_000.0,
            "consec_late": dq,
            "worst_dq_12m": np.minimum(np.maximum(dq, (late12 > 0).astype(int)), 6),
            "cures_36m": rng.integers(0, 4, n),
            "forb_months_12m": np.where(forb, rng.integers(1, 12, n), 0),
            "servicer": rng.choice(SERVICERS, n),
        }
    )
    assert list(df.columns) == list(LOAN_SNAPSHOTS.names)
    return df


def outcomes(snaps: pd.DataFrame, *, seed: int = 0, status: str = "complete") -> pd.DataFrame:
    """loan_outcomes rows: default more likely when behind, often late, or with a low score."""
    rng = np.random.default_rng(seed + 1000)
    score = pd.to_numeric(snaps.credit_score, errors="coerce").fillna(700).to_numpy()
    z = (
        -4.0
        + 0.9 * snaps.months_delinquent_now.to_numpy()
        + 0.25 * snaps.late_months_12m.to_numpy()
        - 0.012 * (score - 700)
        + 0.6 * snaps.in_forbearance_now.to_numpy()
    )
    y = rng.random(len(snaps)) < 1 / (1 + np.exp(-z))
    df = pd.DataFrame(
        {
            "loan_id": snaps.loan_id,
            "release_month": snaps.release_month,
            "default_next_12m": y,
            "default_month": None,
            "outcome": np.where(y, "defaulted", "active"),
            "outcome_month": None,
            "months_observed": 12,
            "outcome_status": status,
            "updated_release": snaps.release_month,
        }
    )
    assert list(df.columns) == list(LOAN_OUTCOMES.names)
    return df


def trouble_frame(n: int, *, seed: int = 0) -> pd.DataFrame:
    """Payment-trouble rows with ``tier``, ``rule_rank`` and ``y``, as ``retrain.trouble_rows`` gives them."""
    from loansight_risk import retrain

    snaps = snapshots(n * 2 + 20, date(2023, 3, 1), seed=seed)
    rows = retrain.trouble_rows(snaps, ["2023-03"], outcomes=outcomes(snaps, seed=seed))
    return rows.head(n).reset_index(drop=True)
