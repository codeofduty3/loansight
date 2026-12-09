from __future__ import annotations

import pandas as pd
import pytest

from loansight_ai.contracts import RAW, RAW_FIELDS_PER_ROW

STATIC = {
    "channel": "R",
    "orig_interest_rate": "3.75",
    "orig_upb": "250000",
    "orig_loan_term": "360",
    "origination_date": "122019",
    "first_payment_date": "022020",
    "orig_ltv": "80",
    "dti": "36",
    "credit_score": "740",
    "first_time_homebuyer": "N",
    "loan_purpose": "P",
    "property_type": "SF",
    "num_units": "1",
    "occupancy_status": "P",
    "property_state": "CA",
    "msa": "31080",
    "mi_pct": "",
    "amortization_type": "FRM",
    "prepayment_penalty": "N",
    "special_eligibility_program": "7",
}


def raw_loan(loan_id: str, months: int, events: dict[int, dict] | None = None, **static) -> list[dict]:
    """Raw rows for one loan: ages 1..months, first payment Feb 2020.

    ``events`` maps loan age -> overrides, e.g. {12: {"dq": "3"}, 20: {"zb": "01"}}.
    """
    events = events or {}
    s = {**STATIC, **static}
    fp_index = 2020 * 12 + 1  # Feb 2020 as year*12 + (month-1)
    rows = []
    for age in range(1, months + 1):
        y, m = divmod(fp_index + age - 1, 12)
        e = events.get(age, {})
        row = {f"f{k}": "" for k in range(1, RAW_FIELDS_PER_ROW + 1)}
        row[RAW["loan_id"]] = loan_id
        row[RAW["reporting_period"]] = f"{m + 1:02d}{y}"
        row[RAW["delinquency_status"]] = e.get("dq", "0")
        row[RAW["zero_balance_code"]] = e.get("zb", "")
        row[RAW["borrower_assistance_plan"]] = e.get("bap", "")
        for k, v in s.items():
            row[RAW[k]] = v
        rows.append(row)
    return rows


@pytest.fixture
def raw_frame():
    def build(*loans: list[dict]) -> pd.DataFrame:
        return pd.DataFrame([r for loan in loans for r in loan]).astype("string")

    return build
