"""Synthetic raw samples in the Fannie Mae layout (f1..f114, all VARCHAR).

Used for unit/integration tests and for developing downstream components before the real
20% samples are downloaded. Defaults are drawn from a known logistic ground truth, so a
correct training pipeline must recover the sign of each effect (credit score down, DTI/LTV/rate up).

Usage:
    python -m loansight_ai.data.synthetic --quarters 2019Q1 2020Q1 --loans 4000 --out var/raw_synth
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from loansight_ai.contracts import RAW, RAW_FIELDS_PER_ROW

STATES = ["CA", "TX", "FL", "NY", "IL", "PA", "OH", "GA", "NC", "MI", "WA", "AZ"]
MSAS = [
    "31080",
    "26420",
    "33100",
    "35620",
    "16980",
    "37980",
    "17460",
    "12060",
    "16740",
    "19820",
    "42660",
    "38060",
    "00000",
]


def _mmyyyy(month_index: np.ndarray) -> np.ndarray:
    """month_index = year*12 + (month-1) -> 'MMYYYY'."""
    y, m = np.divmod(month_index, 12)
    return np.char.add(np.char.zfill((m + 1).astype(str), 2), y.astype(str))


def true_logit(df: pd.DataFrame) -> np.ndarray:
    """Ground-truth log-odds used to simulate defaults."""
    return (
        -3.6
        - 0.018 * (df.credit_score - 740)
        + 0.035 * (df.dti - 35)
        + 0.025 * (df.orig_ltv - 75)
        + 0.60 * (df.orig_interest_rate - 4.0)
        + 0.35 * (df.loan_purpose == "C")
        + 0.30 * (df.occupancy_status == "I")
        + 0.20 * (df.channel == "B")
    ).to_numpy()


def make_loans(quarter: str, n: int, rng: np.random.Generator, id_offset: int = 0) -> pd.DataFrame:
    year, q = int(quarter[:4]), int(quarter[-1])
    base_rate = {2019: 4.3, 2020: 3.3, 2021: 3.0}.get(year, 4.0)
    df = pd.DataFrame(
        {
            "loan_id": [f"{100000000000 + id_offset + i:012d}" for i in range(n)],
            "credit_score": np.clip(rng.normal(752, 45, n), 600, 832).round().astype(int),
            "dti": np.clip(rng.normal(35, 9, n), 5, 50).round(),
            "orig_ltv": np.clip(rng.normal(76, 15, n), 15, 97).round(),
            "orig_interest_rate": np.clip(rng.normal(base_rate, 0.45, n), 2.0, 7.5).round(3),
            "orig_upb": (np.clip(rng.lognormal(12.4, 0.5, n), 30_000, 1_200_000) // 1000 * 1000),
            "orig_loan_term": rng.choice([180, 240, 360], n, p=[0.15, 0.05, 0.80]),
            "num_units": rng.choice([1, 2, 3, 4], n, p=[0.96, 0.03, 0.005, 0.005]),
            "first_time_homebuyer": rng.choice(["Y", "N"], n, p=[0.25, 0.75]),
            "loan_purpose": rng.choice(["P", "C", "R"], n, p=[0.45, 0.25, 0.30]),
            "property_type": rng.choice(["SF", "PU", "CO", "MH"], n, p=[0.65, 0.25, 0.08, 0.02]),
            "occupancy_status": rng.choice(["P", "S", "I"], n, p=[0.90, 0.04, 0.06]),
            "channel": rng.choice(["R", "C", "B"], n, p=[0.50, 0.38, 0.12]),
            "amortization_type": "FRM",
            "prepayment_penalty": "N",
            "special_eligibility_program": rng.choice(["7", "H", "F"], n, p=[0.92, 0.06, 0.02]),
            "property_state": rng.choice(STATES, n),
            "msa": rng.choice(MSAS, n),
        }
    )
    df["mi_pct"] = np.where(df.orig_ltv > 80, rng.choice([12, 25, 30], n), 0)
    # Origination in the quarter before acquisition; first payment two months later.
    acq_month0 = year * 12 + (q - 1) * 3
    df["orig_m"] = acq_month0 - rng.integers(1, 4, n)
    df["fp_m"] = df.orig_m + 2
    return df


def simulate_raw(
    quarter: str, n: int, seed: int = 0, id_offset: int = 0, forbearance_share: float = 0.05
) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    loans = make_loans(quarter, n, rng, id_offset)
    pd_true = 1 / (1 + np.exp(-true_logit(loans)))

    rows = []
    for i, ln in enumerate(loans.itertuples(index=False)):
        defaults = rng.random() < pd_true[i]
        default_age = int(rng.integers(6, 37)) if defaults else None
        prepay_age = int(rng.integers(4, 40)) if rng.random() < 0.45 else None
        forb = rng.random() < forbearance_share
        last_age = 42
        if prepay_age and (default_age is None or prepay_age < default_age):
            last_age = prepay_age
        elif default_age:
            last_age = default_age + 1
        for age in range(1, last_age + 1):
            dq, zb, bap = "0", "", ""
            if forb and 10 <= age <= 15:  # forbearance delinquency: must NOT count
                dq, bap = str(min(age - 9, 6)), "F"
            if default_age and age >= default_age - 2:
                dq = str(age - default_age + 3)  # reaches 3 at default_age
            if age == last_age and prepay_age == last_age:
                zb, dq = "01", "0"
            rows.append((ln.loan_id, ln.fp_m + age - 1, dq, zb, bap))

    perf = pd.DataFrame(rows, columns=["loan_id", "period_m", "dq", "zb", "bap"])
    perf = perf.merge(loans, on="loan_id")
    raw = pd.DataFrame(
        {f"f{k}": pd.Series([""] * len(perf), dtype="string") for k in range(1, RAW_FIELDS_PER_ROW + 1)}
    )
    put = {
        "loan_id": perf.loan_id,
        "reporting_period": _mmyyyy(perf.period_m.to_numpy()),
        "origination_date": _mmyyyy(perf.orig_m.to_numpy()),
        "first_payment_date": _mmyyyy(perf.fp_m.to_numpy()),
        "delinquency_status": perf.dq,
        "zero_balance_code": perf.zb,
        "borrower_assistance_plan": perf.bap,
    }
    for col in [
        "channel",
        "orig_interest_rate",
        "orig_upb",
        "orig_loan_term",
        "orig_ltv",
        "dti",
        "credit_score",
        "first_time_homebuyer",
        "loan_purpose",
        "property_type",
        "num_units",
        "occupancy_status",
        "property_state",
        "msa",
        "mi_pct",
        "amortization_type",
        "prepayment_penalty",
        "special_eligibility_program",
    ]:
        put[col] = perf[col].astype(str)
    for name, values in put.items():
        raw[RAW[name]] = pd.Series(np.asarray(values), dtype="string")
    return raw


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--quarters", nargs="+", required=True)
    p.add_argument("--loans", type=int, default=4000)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args(argv)
    a.out.mkdir(parents=True, exist_ok=True)
    for k, quarter in enumerate(a.quarters):
        raw = simulate_raw(quarter, a.loans, seed=k, id_offset=k * 10_000_000)
        raw.to_parquet(a.out / f"{quarter}_sample.parquet", index=False)
        print(f"{quarter}: {raw.f2.nunique():,} loans, {len(raw):,} loan-months -> {a.out}")


if __name__ == "__main__":
    main()
