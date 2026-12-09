"""Shared data contracts.

C1  gold ``loan_features`` schema (Julio's pipeline must produce exactly these columns).
    The PoC builder in ``loansight_ai.data.build_gold`` produces the same schema from the raw
    20% samples, so switching to the production pipeline changes nothing downstream.
Model feature specification (independent / dependent variables), used by training, scoring,
    the API's request validation and the agents' explanations.
Raw field map: Fannie Mae Single-Family Loan Performance positions (1-based, Nov 2026 glossary)
    used by the PoC builder. These match ``research/data-prototyping/scripts/build_stack.py``.
"""

from __future__ import annotations

from dataclasses import dataclass

# --------------------------------------------------------------------------------------
# C1: gold.loan_features  (one row per loan)
# --------------------------------------------------------------------------------------
# name -> (DuckDB type, description). Order is the physical column order.
GOLD_LOAN_FEATURES: dict[str, tuple[str, str]] = {
    "loan_id": ("VARCHAR", "Fannie Mae loan identifier (primary key)"),
    "acquisition_quarter": ("VARCHAR", "Acquisition quarter of the source file, e.g. '2020Q1'"),
    "acquisition_year": ("INTEGER", "Acquisition year, e.g. 2020"),
    "origination_date": ("DATE", "First day of the origination month"),
    "first_payment_date": ("DATE", "First day of the first scheduled payment month"),
    "property_state": ("VARCHAR", "Two-letter property state"),
    "msa": ("VARCHAR", "5-digit metropolitan statistical area code; '00000' = non-metro"),
    "credit_score": ("INTEGER", "Borrower credit score at origination (300-850); NULL if missing"),
    "orig_ltv": ("DOUBLE", "Original loan-to-value ratio, percent"),
    "dti": ("DOUBLE", "Debt-to-income ratio at origination, percent"),
    "orig_interest_rate": ("DOUBLE", "Original note rate, percent"),
    "orig_upb": ("DOUBLE", "Original unpaid principal balance, USD"),
    "orig_loan_term": ("INTEGER", "Original loan term, months"),
    "num_units": ("INTEGER", "Number of units in the property (1-4)"),
    "mi_pct": ("DOUBLE", "Mortgage insurance coverage percent; 0 = no MI"),
    "first_time_homebuyer": ("VARCHAR", "First-time homebuyer flag: Y, N"),
    "loan_purpose": (
        "VARCHAR",
        "P = purchase, C = cash-out refinance, R = no-cash-out refinance, U = refinance not specified",
    ),
    "property_type": (
        "VARCHAR",
        "SF = single-family, PU = PUD, CO = condo, CP = co-op, MH = manufactured housing",
    ),
    "occupancy_status": ("VARCHAR", "P = principal residence, S = second home, I = investor"),
    "channel": ("VARCHAR", "R = retail, C = correspondent, B = broker"),
    "amortization_type": ("VARCHAR", "FRM = fixed rate, ARM = adjustable rate"),
    "prepayment_penalty": ("VARCHAR", "Prepayment penalty flag: Y, N"),
    "special_eligibility_program": (
        "VARCHAR",
        "F = HFA Preferred, H = HomeReady, R = RefiNow, 7 = not available, 9 = not applicable",
    ),
    "default_flag": (
        "BOOLEAN",
        (
            "Default within 36 months of first payment: 90+ days delinquent "
            "outside forbearance, or a default zero-balance code (02, 03, 09, 15)"
        ),
    ),
    "months_to_default": (
        "INTEGER",
        "Loan age (months since first payment + 1) at first default event; NULL if no default",
    ),
    "outcome": (
        "VARCHAR",
        (
            "36-month outcome: default, prepaid, non_default_exit, censored, "
            "performing_36m, performing_short (observed < 36 months)"
        ),
    ),
    "in_conditional_pop": (
        "BOOLEAN",
        (
            "In the primary modeling population: defaults plus loans "
            "observed 36 months without prepaying or exiting"
        ),
    ),
    "max_loan_age": ("INTEGER", "Last observed loan age, months"),
}

# --------------------------------------------------------------------------------------
# Model specification (answers "what are the independent and dependent variables?")
# --------------------------------------------------------------------------------------
TARGET = "default_flag"
POPULATION_FLAG = "in_conditional_pop"

NUMERIC_FEATURES: list[str] = [
    "orig_interest_rate",
    "orig_upb",
    "orig_loan_term",
    "credit_score",
    "orig_ltv",
    "dti",
    "num_units",
    "mi_pct",
]
CATEGORICAL_FEATURES: list[str] = [
    "first_time_homebuyer",
    "loan_purpose",
    "property_type",
    "occupancy_status",
    "channel",
    "amortization_type",
    "prepayment_penalty",
    "special_eligibility_program",
]
# Deliberately NOT model inputs: geography (state/msa), HMDA denial rate (context only),
# economic indicators (failed the pre-registered decision rule), protected attributes (not in data).


@dataclass(frozen=True)
class Range:
    lo: float
    hi: float


# Valid input ranges (from the notebook-02 audit; used for API validation and data checks).
NUMERIC_RANGES: dict[str, Range] = {
    "credit_score": Range(300, 850),
    "orig_ltv": Range(1, 200),
    "dti": Range(0, 65),
    "orig_interest_rate": Range(0, 20),
    "orig_upb": Range(1_000, 5_000_000),
    "orig_loan_term": Range(60, 480),
    "num_units": Range(1, 4),
    "mi_pct": Range(0, 60),
}

FEATURE_LABELS: dict[str, str] = {
    "orig_interest_rate": "interest rate",
    "orig_upb": "loan amount",
    "orig_loan_term": "loan term",
    "credit_score": "credit score",
    "orig_ltv": "loan-to-value ratio",
    "dti": "debt-to-income ratio",
    "num_units": "number of units",
    "mi_pct": "mortgage insurance coverage",
    "first_time_homebuyer": "first-time homebuyer status",
    "loan_purpose": "loan purpose",
    "property_type": "property type",
    "occupancy_status": "occupancy",
    "channel": "origination channel",
    "amortization_type": "amortization type",
    "prepayment_penalty": "prepayment penalty",
    "special_eligibility_program": "special eligibility program",
}

# --------------------------------------------------------------------------------------
# Raw Fannie Mae layout positions used by the PoC gold builder (columns are f1..f114).
# --------------------------------------------------------------------------------------
RAW_FIELDS_PER_ROW = 114
RAW = {
    "loan_id": "f2",
    "reporting_period": "f3",  # MMYYYY
    "channel": "f4",
    "orig_interest_rate": "f8",
    "orig_upb": "f10",
    "orig_loan_term": "f13",
    "origination_date": "f14",  # MMYYYY
    "first_payment_date": "f15",  # MMYYYY
    "orig_ltv": "f20",
    "dti": "f23",
    "credit_score": "f24",
    "first_time_homebuyer": "f26",
    "loan_purpose": "f27",
    "property_type": "f28",
    "num_units": "f29",
    "occupancy_status": "f30",
    "property_state": "f31",
    "msa": "f32",
    "mi_pct": "f34",
    "amortization_type": "f35",
    "prepayment_penalty": "f36",
    "delinquency_status": "f40",  # months delinquent; 'XX' unknown
    "zero_balance_code": "f44",
    "special_eligibility_program": "f79",
    "borrower_assistance_plan": "f102",  # 'F' = forbearance
}

DEFAULT_ZB_CODES = ("02", "03", "09", "15")  # third-party sale, short sale, REO/deed-in-lieu, NPL sale
PREPAID_ZB_CODES = ("01",)
NON_DEFAULT_EXIT_ZB_CODES = ("06", "16")  # repurchase, reperforming note sale
CENSORED_ZB_CODES = ("96",)
LABEL_WINDOW_MONTHS = 36
DELINQUENCY_DEFAULT_MONTHS = 3  # 90+ days past due
