"""Column names and types for every gold and serving table, and the ``serving/current.json`` format.

This module is the one definition the pipeline, the risk jobs, the API and the agents share.
``docs/data.md`` (Gold tables, Serving file) describes the same tables in words and must stay in
step with it.

Types are the ones ``docs/data.md`` uses. Each maps to one DuckDB type, which is what the serving
file stores and what :func:`check_duckdb` compares against:

=============  ======================================  ==================================
Type           DuckDB                                  Meaning
=============  ======================================  ==================================
``string``     ``VARCHAR``                             Text
``code``       ``VARCHAR``                             A Fannie Mae code, shown through ``code_labels``
``int``        ``BIGINT``                              Whole number
``decimal``    ``DOUBLE``                              Number with a fraction (rates, $, probabilities)
``bool``       ``BOOLEAN``                             True or false
``date``       ``DATE``                                A month, stored as its first day
``timestamp``  ``TIMESTAMP WITH TIME ZONE``            A moment in time, UTC
``dates``      ``DATE[]``                              List of months
``strings``    ``VARCHAR[]``                           List of text values
``ints``       ``BIGINT[]``                            List of whole numbers
``drivers``    ``STRUCT(feature VARCHAR, contribution  List of (feature, contribution)
               DOUBLE)[]``
=============  ======================================  ==================================
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import StrEnum
from itertools import pairwise
from pathlib import Path
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from loansight_common.releases import parse_release

SCHEMA_VERSION = 10
"""Bump when a serving table gains, loses or changes a column. ``current.json`` records it."""

REVIEW_QUEUE_SIZE = 50
"""``review_queue_size``: loans in each tier's review queue, and in each order's first-N counts."""

FIRST_SERVED_RELEASE = "2022-03"
"""Oldest release with lists. Loan data starts in 2019 Q1, but a release needs
eight earlier releases with complete outcomes plus one for calibration
(``docs/model.md``, "Why replay starts in March 2022")."""


class ColType(StrEnum):
    STRING = "string"
    CODE = "code"
    INT = "int"
    DECIMAL = "decimal"
    BOOL = "bool"
    DATE = "date"
    TIMESTAMP = "timestamp"
    DATES = "dates"
    STRINGS = "strings"
    INTS = "ints"
    DRIVERS = "drivers"

    @property
    def duckdb(self) -> str:
        return _DUCKDB_TYPES[self]


_DUCKDB_TYPES = {
    ColType.STRING: "VARCHAR",
    ColType.CODE: "VARCHAR",
    ColType.INT: "BIGINT",
    ColType.DECIMAL: "DOUBLE",
    ColType.BOOL: "BOOLEAN",
    ColType.DATE: "DATE",
    ColType.TIMESTAMP: "TIMESTAMP WITH TIME ZONE",
    ColType.DATES: "DATE[]",
    ColType.STRINGS: "VARCHAR[]",
    ColType.INTS: "BIGINT[]",
    ColType.DRIVERS: "STRUCT(feature VARCHAR, contribution DOUBLE)[]",
}


@dataclass(frozen=True)
class Column:
    name: str
    type: ColType
    description: str
    nullable: bool = False
    values: tuple[Any, ...] | None = None
    """The only values allowed, when the column is an enumeration (nulls are checked by ``nullable``)."""


@dataclass(frozen=True)
class Table:
    name: str
    layer: str  # "gold" or "serving"
    grain: str
    columns: tuple[Column, ...]
    key: tuple[str, ...] = ()
    partitioned_by: str | None = None
    description: str = ""
    names: tuple[str, ...] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        names = tuple(c.name for c in self.columns)
        dupes = {n for n in names if names.count(n) > 1}
        if dupes:
            raise ValueError(f"{self.name}: duplicate columns {sorted(dupes)}")
        missing = set(self.key) - set(names)
        if missing:
            raise ValueError(f"{self.name}: key columns not in the table: {sorted(missing)}")
        object.__setattr__(self, "names", names)

    def column(self, name: str) -> Column:
        for c in self.columns:
            if c.name == name:
                return c
        raise KeyError(f"{self.name} has no column {name!r}")

    def duckdb_ddl(self) -> str:
        """``CREATE TABLE`` for this table in DuckDB (used by the fixture and the tests)."""
        cols = ",\n  ".join(
            f'"{c.name}" {c.type.duckdb}{"" if c.nullable else " NOT NULL"}' for c in self.columns
        )
        return f'CREATE TABLE "{self.name}" (\n  {cols}\n)'


def _col(name: str, type_: ColType, description: str, *, null: bool = False, values=None) -> Column:
    return Column(name, type_, description, nullable=null, values=tuple(values) if values else None)


STR, CODE, INT, DEC, BOOL, DATE = (
    ColType.STRING,
    ColType.CODE,
    ColType.INT,
    ColType.DECIMAL,
    ColType.BOOL,
    ColType.DATE,
)

# Enumerations shared by several tables (they match docs/api/openapi.yaml).
TIERS = (1, 2, 3, 4)
ORDER_SOURCES = ("rule", "model")
SCOPES = ("list", "queue")
OUTCOMES = ("defaulted", "prepaid", "other_exit", "active")
OUTCOME_STATUSES = ("so_far", "complete")
CHANGES = ("new", "moved_up", "moved_down", "same")
FROM_STATUSES = ("not_listed", "tier_1", "tier_2", "tier_3", "tier_4")
TO_STATUSES = ("tier_1", "tier_2", "tier_3", "tier_4", "off_list", "defaulted", "exited")
DECISIONS = ("promoted", "kept_current")
GROUP_TYPES = ("state", "hmda_minority", "hmda_age62")
BANDS = ("low", "middle", "high")
# fairness_report group_value for hmda_minority and hmda_age62: share against the year's median
SIDES = ("above_median", "at_or_below_median")

LOAN_ID = _col("loan_id", STR, "Fannie Mae loan identifier")
RELEASE_MONTH = _col(
    "release_month", DATE, "Release the row belongs to: its last month of data, a quarter-end"
)
LOAN_KEY = ("loan_id", "release_month")

_BLANK = "; null when Fannie Mae leaves it blank"

# --------------------------------------------------------------------------------------- gold

LOAN_SNAPSHOTS = Table(
    "loan_snapshots",
    "gold",
    "active loan not in default × release",
    (
        LOAN_ID,
        RELEASE_MONTH,
        _col("acquisition_quarter", STR, "Quarter Fannie Mae acquired the loan, for example 2019Q1"),
        _col("property_state", STR, "Two-letter state code"),
        _col(
            "msa",
            STR,
            "Metropolitan statistical area or division code as Fannie Mae reports it (00000 if none); "
            "moved to the 2023 OMB delineations during 2025",
        ),
        # Origination: the same at every release.
        _col("credit_score", INT, "Lower of borrower and co-borrower credit score" + _BLANK, null=True),
        _col("has_co_borrower", BOOL, "Co-borrower credit score is filled"),
        _col("num_borrowers", INT, "Number of borrowers" + _BLANK, null=True),
        _col("orig_ltv", INT, "Loan-to-value at origination, %" + _BLANK, null=True),
        _col("orig_cltv", INT, "Combined loan-to-value at origination, %" + _BLANK, null=True),
        _col("dti", INT, "Debt-to-income at origination, %" + _BLANK, null=True),
        _col("orig_interest_rate", DEC, "Interest rate at origination, %"),
        _col("orig_upb", DEC, "Loan amount at origination, $"),
        _col("orig_loan_term", INT, "Term in months"),
        _col("loan_purpose", CODE, "Purchase, cash-out refinance, other refinance"),
        _col("occupancy_status", CODE, "Principal residence, second home, investor"),
        _col("property_type", CODE, "Single-family, condo, co-op, manufactured, PUD"),
        _col("num_units", INT, "Units in the property (1–4)"),
        _col("first_time_homebuyer", CODE, "Y or N" + _BLANK, null=True),
        _col("channel", CODE, "Retail, broker, correspondent"),
        _col(
            "special_eligibility",
            CODE,
            "Special eligibility program, for example HomeReady" + _BLANK,
            null=True,
        ),
        _col("mi_pct", DEC, "Mortgage insurance coverage, %; blank stored as 0"),
        _col("high_balance", BOOL, "High-balance loan indicator"),
        _col(
            "amortization_type",
            CODE,
            "Fixed-rate or adjustable-rate; kept for loan detail, not a model input",
        ),
        _col(
            "prepayment_penalty",
            CODE,
            "Prepayment penalty indicator (Y or N); kept for loan detail, not a model input",
        ),
        # Payment behavior: months up to the release.
        _col("months_delinquent_now", INT, "Payments behind in the release month (0 = current)"),
        _col("late_months_6m", INT, "Months 30+ days late in the last 6 months"),
        _col("late_months_12m", INT, "Months 30+ days late in the last 12 months"),
        _col("ever_late_3y", BOOL, "Any month 30+ days late in the last 36 months"),
        _col("months_since_last_late", INT, "Months since the last late month, capped at 36"),
        # Assistance and changes.
        _col("in_forbearance_now", BOOL, "In forbearance in the release month"),
        _col("forbearance_6m", BOOL, "In forbearance in any of the last 6 months"),
        _col("ever_forbearance_3y", BOOL, "In forbearance in any of the last 36 months"),
        _col("months_since_forbearance", INT, "Months since the last forbearance month, capped at 36"),
        _col("modified", BOOL, "Loan has been modified"),
        # Status at the release.
        _col("loan_age", INT, "Months since the first payment"),
        _col("current_interest_rate", DEC, "Interest rate in the release month, %"),
        _col("rate_change", DEC, "Current minus original rate, percentage points"),
        _col("current_upb", DEC, "Unpaid balance in the release month, $" + _BLANK, null=True),
        # L_trouble_v2 inputs (docs/model.md 4.2.1), months up to the release.
        _col(
            "consec_late",
            INT,
            "Months late in a row: months since the last current month when 30+ days late now, "
            "capped at 36; 0 when current",
        ),
        _col("worst_dq_12m", INT, "Most months behind in the last 12 months, capped at 6; 0 when never late"),
        _col(
            "cures_36m",
            INT,
            "Months in the last 36 that are current right after a month 30+ days late",
        ),
        _col("forb_months_12m", INT, "Months in forbearance in the last 12 months"),
        _col("servicer", STR, "Servicer name in the release month (field 6)" + _BLANK, null=True),
    ),
    key=LOAN_KEY,
    partitioned_by="release_month",
    description="Every loan that is active and not in default at the release, described as of the release",
)

LOAN_OUTCOMES = Table(
    "loan_outcomes",
    "gold",
    "loan_snapshots row",
    (
        LOAN_ID,
        RELEASE_MONTH,
        _col(
            "default_next_12m",
            BOOL,
            "Defaulted in the 12 months after the release; "
            "while the window is open, true only if it already has",
        ),
        _col("default_month", DATE, "First month of default in the window; null if none", null=True),
        _col("outcome", STR, "What happened to the loan in the window", values=OUTCOMES),
        _col("outcome_month", DATE, "Month of default or exit; null if active", null=True),
        _col("months_observed", INT, "Months of the window with data so far (0–12)", values=range(13)),
        _col(
            "outcome_status",
            STR,
            "so_far while months_observed < 12, complete after",
            values=OUTCOME_STATUSES,
        ),
        _col("updated_release", DATE, "Release whose data last changed this row"),
    ),
    key=LOAN_KEY,
    partitioned_by="release_month",
    description="What happened in the 12 months after each snapshot: the label",
)

_FLAG_COLUMNS = (
    _col("r1_30dpd", BOOL, "30+ days late now"),
    _col("r2_60dpd", BOOL, "60+ days late now"),
    _col("r3_late_12m", BOOL, "30+ days late in any of the last 12 months, including now"),
    _col("r4_forbearance_6m", BOOL, "In forbearance now or in any of the last 6 months"),
    _col(
        "payment_trouble",
        BOOL,
        "Rule R9 (R1 or R3 or R4) fired: true puts the loan on the payment-trouble list",
    ),
    _col("tier", INT, "1–4 for payment-trouble loans; null otherwise", null=True, values=TIERS),
    _col("tier_reason", STR, "Why the loan is in its tier, in plain words; null otherwise", null=True),
)

LOAN_FLAGS = Table(
    "loan_flags",
    "gold",
    "loan_snapshots row",
    (LOAN_ID, RELEASE_MONTH, *_FLAG_COLUMNS, _col("rules_version", STR, "Version of the rule definitions")),
    key=LOAN_KEY,
    partitioned_by="release_month",
    description="The payment-trouble rules (R1–R4, R9) and tier for every snapshot row",
)

_TOP_DRIVERS_DOC = (
    "The three largest coefficient × standardized value terms among those that vary within the loan's tier "
    "(a term the same for every loan in the tier is left out; fewer than three when the tier has fewer); "
    "positive raises the probability"
)

LOAN_SCORES = Table(
    "loan_scores",
    "gold",
    "payment-trouble loan × release",
    (
        LOAN_ID,
        RELEASE_MONTH,
        _col("model_version", STR, "Model that scored the row (matches model_registry)"),
        _col("pd_raw", DEC, "Model probability before calibration"),
        _col("pd_calibrated", DEC, "Probability of default in the next 12 months after calibration"),
        _col(
            "rank_in_tier",
            INT,
            "Rank by pd_calibrated within the loan's tier, highest first (1 = riskiest; ties by loan_id)",
        ),
        _col("top_drivers", ColType.DRIVERS, _TOP_DRIVERS_DOC),
    ),
    key=LOAN_KEY,
    partitioned_by="release_month",
    description=(
        "The model's probability for every payment-trouble (R9) loan. It orders a tier only when "
        "that tier's order check picks the model"
    ),
)

WATCHLIST = Table(
    "watchlist",
    "gold",
    "payment-trouble loan × release",
    (
        LOAN_ID,
        RELEASE_MONTH,
        _col(
            "rank",
            INT,
            "Order in the list: by tier, then by rank_in_tier (1 = riskiest loan in tier 1)",
        ),
        _col("tier", INT, "1–4", values=TIERS),
        _col(
            "rank_in_tier",
            INT,
            "Order within the tier: by the r2 rule order (risk/loansight_risk/rules.py) when order_source "
            "is rule, by pd_calibrated highest first when it is model; ties by loan_id",
        ),
        _col(
            "order_source",
            STR,
            "What ordered the loan's tier at this release: rule, or model when the tier's order check "
            "picked the model (the same for every loan in the tier)",
            values=ORDER_SOURCES,
        ),
        _col(
            "rule_rank_in_tier",
            INT,
            "Order within the tier by the r2 rule order, whichever order the tier used (equal to "
            "rank_in_tier when order_source is rule), so the rule's first 50 can be counted in every tier",
        ),
        _col(
            "pd_calibrated",
            DEC,
            "Probability of default in the next 12 months; null when no model scored the release",
            null=True,
        ),
        _col("reason", STR, "tier_reason: why the loan is in its tier, in plain words"),
        _col(
            "previous_tier",
            INT,
            "Tier at the previous release; null if not on the list",
            null=True,
            values=TIERS,
        ),
        _col("previous_rank", INT, "Rank at the previous release; null if not on the list", null=True),
        _col("change_since_previous", STR, "Change in rank since the previous release", values=CHANGES),
    ),
    key=LOAN_KEY,
    partitioned_by="release_month",
    description=(
        "The payment-trouble list the analysts see. The review queue is not stored: the API builds it "
        "per request, in each tier the review_queue_size (50) loans with the lowest rank_in_tier and no "
        "review for the release"
    ),
)

# The servicer of a loan with a blank field 6 (loan_snapshots.servicer is null): the portfolio_summary
# value and the API's group name for it, so every loan falls in a group.
SERVICER_NOT_REPORTED = "Not reported"

LIST_MOVEMENT = Table(
    "list_movement",
    "gold",
    "release × status at the previous release × status now",
    (
        _col("release_month", DATE, "Release"),
        _col("from_status", STR, "Status at the previous release", values=FROM_STATUSES),
        _col("to_status", STR, "Status at this release", values=TO_STATUSES),
        _col(
            "servicer",
            STR,
            "Servicer at this release, or at the previous one for a loan that left the book; "
            f"'{SERVICER_NOT_REPORTED}' when blank",
        ),
        _col("loans", INT, "Number of loans"),
        _col("upb", DEC, "Their unpaid balance at the previous release, $"),
    ),
    key=("release_month", "from_status", "to_status", "servicer"),
    partitioned_by="release_month",
    description="How payment-trouble loans moved since the previous release",
)

MODEL_REGISTRY = Table(
    "model_registry",
    "gold",
    "retrain",
    (
        _col("model_version", STR, "For example 2026-06_r1"),
        _col("trained_at", ColType.TIMESTAMP, "When the fit ran, UTC"),
        _col("train_releases", ColType.DATES, "The eight training releases"),
        _col("holdout_release", DATE, "Release used for calibration and the champion check"),
        _col("train_rows", INT, "Payment-trouble loan-releases in the eight training releases"),
        _col("train_loans", INT, "Distinct loans among those rows"),
        _col("c_value", DEC, "Regularization strength chosen (best PR-AUC on held-out tiers 1, 2 and 4)"),
        _col("feature_list", ColType.STRINGS, "Inputs used, including the category levels seen in training"),
        _col("calib_a", DEC, "Platt calibration slope"),
        _col("calib_b", DEC, "Platt calibration intercept"),
        _col(
            "holdout_top_defaults_model",
            INT,
            "Defaults in this model's top 10% of each of tiers 1, 2 and 4 on the held-out release, summed",
        ),
        _col(
            "holdout_top_defaults_current",
            INT,
            "The same for the model in use; null when there is none yet",
            null=True,
        ),
        _col("holdout_pr_auc", DEC, "PR-AUC on the held-out release's loans in tiers 1, 2 and 4"),
        _col(
            "calib_mean_pred_raw",
            DEC,
            "Mean predicted probability on the held-out release's payment-trouble loans before calibration",
        ),
        _col(
            "calib_mean_pred",
            DEC,
            "Mean predicted probability on the held-out release's payment-trouble loans after calibration",
        ),
        _col("calib_actual", DEC, "Actual default rate of the held-out release's payment-trouble loans"),
        _col(
            "order_defaults_model",
            ColType.INTS,
            "Order check: defaults in the first 50 of tiers 1, 2, 3 and 4 by the model in use on the "
            "held-out release, in that order",
        ),
        _col(
            "order_defaults_rule",
            ColType.INTS,
            "The same for the r2 rule order",
        ),
        _col("promoted", BOOL, "Replaced the model in use"),
        _col("decision", STR, "Outcome of the champion check", values=DECISIONS),
        _col("decision_reason", STR, "Why, in plain words"),
        _col("artifact_path", STR, "s3://…/models/{model_version}/"),
        _col("code_commit", STR, "Git commit of the training code"),
    ),
    key=("model_version",),
    description="One row per retrain, whether or not the new model was promoted",
)

HMDA_CONTEXT = Table(
    "hmda_context",
    "gold",
    "metro × HMDA year",
    (
        _col("msa", STR, "Metropolitan statistical area code"),
        _col("hmda_year", INT, "HMDA year"),
        _col("applications", INT, "Conventional home-purchase and refinance applications"),
        _col("originations", INT, "Of those, loans originated"),
        _col("denials", INT, "Of those, applications denied"),
        _col("denial_rate", DEC, "denials / applications (context only, not a band)"),
        _col("minority_share", DEC, "Share of applications from minority applicants"),
        _col("minority_band", STR, "Thirds of metros by minority_share in that year", values=BANDS),
        _col("age_known", INT, "Applications with a known applicant_age_above_62 (Yes or No)"),
        _col("age62_share", DEC, "Applications with applicant_age_above_62 = Yes / age_known", null=True),
        _col("age62_band", STR, "Thirds of metros by age62_share in that year", null=True, values=BANDS),
        _col(
            "minority_denials", INT, "Applications from minority applicants (of known race) that were denied"
        ),
        _col(
            "minority_denial_rate",
            DEC,
            "minority_denials / minority; null when the metro has no minority application",
            null=True,
        ),
        _col("age62_denials", INT, "Applications from applicants 62 or older that were denied"),
        _col(
            "age62_denial_rate",
            DEC,
            "age62_denials / age62; null when the metro has no application from an applicant 62 or older",
            null=True,
        ),
    ),
    key=("msa", "hmda_year"),
    description=(
        "HMDA applications per metro and year, for the fairness check only; never joined to a loan row"
    ),
)

FAIRNESS_REPORT = Table(
    "fairness_report",
    "gold",
    "release × scope × group",
    (
        _col("release_month", DATE, "Release"),
        _col(
            "scope",
            STR,
            "list: every payment-trouble loan; queue: the first 50 of each tier by rank_in_tier "
            "(the review queues before any review)",
            values=SCOPES,
        ),
        _col("group_type", STR, "How loans are grouped", values=GROUP_TYPES),
        _col("group_value", STR, "State code for state; above_median or at_or_below_median for HMDA groups"),
        _col("hmda_year", INT, "HMDA year used for the band; null for state", null=True),
        _col("active_loans", INT, "Loans in the group"),
        _col("flagged_loans", INT, "Loans in the group in the scope"),
        _col("flag_rate", DEC, "flagged_loans / active_loans"),
        _col(
            "precision",
            DEC,
            "Share of flagged loans that defaulted in the next 12 months; null until outcomes are complete",
            null=True,
        ),
        _col(
            "recall",
            DEC,
            "Share of the group's defaults that were flagged; null until outcomes are complete",
            null=True,
        ),
        _col(
            "mean_pd",
            DEC,
            "Mean pd_calibrated of the flagged loans; null when no model scored the release",
            null=True,
        ),
        _col(
            "actual_rate",
            DEC,
            "Actual default rate of the flagged loans, to compare with mean_pd; "
            "null until outcomes are complete",
            null=True,
        ),
        _col("outcome_status", STR, "Whether the 12-month outcomes are complete", values=OUTCOME_STATUSES),
    ),
    key=("release_month", "scope", "group_type", "group_value"),
    partitioned_by="release_month",
    description=(
        "How the list and the review queues fall across states and HMDA metro bands. "
        "Aggregates only; never a model input"
    ),
)

POPULATIONS = ("sample", "outside_sample")

DESIGN_CHECK = Table(
    "design_check",
    "gold",
    "population × model × release × tier",
    (
        _col(
            "population",
            STR,
            "Loans replayed: the 20% development sample (the dry run) or every loan outside it "
            "(the confirmation)",
            values=POPULATIONS,
        ),
        _col("model_name", STR, "Model specification replayed, for example L_trouble_v2"),
        RELEASE_MONTH,
        _col("tier", INT, "Tier 1–4", values=TIERS),
        _col("model_version", STR, "Model in use at the release after its champion check"),
        _col(
            "train_includes_2020", BOOL, "Whether that model's eight training releases include a 2020 release"
        ),
        _col(
            "order_source",
            STR,
            "Order the order check chose for the tier at the release",
            values=ORDER_SOURCES,
        ),
        _col("trouble_loans", INT, "Payment-trouble loans in the tier"),
        _col("defaults", INT, "Of those, defaulted in the next 12 months"),
        _col("queue_size", INT, "Loans in each queue compared (50 on full data)"),
        _col("defaults_rule", INT, "Defaults in the tier's first queue_size by the r2 rule order"),
        _col("defaults_model", INT, "Defaults in the tier's first queue_size by the model in use"),
        _col("defaults_chosen", INT, "Defaults in the tier's first queue_size by the chosen order"),
        _col(
            "only_chosen_loans",
            INT,
            "Loans in the chosen queue but not the rule's (as many are in the rule's only)",
        ),
        _col("only_chosen_defaults", INT, "Defaults among the loans in the chosen queue only"),
        _col("only_rule_defaults", INT, "Defaults among the loans in the rule's queue only"),
        _col("run_at", ColType.TIMESTAMP, "When the check ran, UTC"),
        _col("code_commit", STR, "Git commit of the check's code"),
    ),
    key=("population", "model_name", "release_month", "tier"),
    description=(
        "Decision rule 0 (docs/model.md 8): each tier's review queue under the chosen order against the r2 "
        "rule order, per replayed release. The verdict and its interval are computed from these rows"
    ),
)

GOLD_TABLES: dict[str, Table] = {
    t.name: t
    for t in (
        LOAN_SNAPSHOTS,
        LOAN_OUTCOMES,
        LOAN_FLAGS,
        LOAN_SCORES,
        WATCHLIST,
        LIST_MOVEMENT,
        MODEL_REGISTRY,
        HMDA_CONTEXT,
        FAIRNESS_REPORT,
        DESIGN_CHECK,
    )
}

# ------------------------------------------------------------------------------------ serving


def _serving_copy(table: Table, *, grain: str | None = None, description: str | None = None) -> Table:
    return replace(
        table, layer="serving", grain=grain or table.grain, description=description or table.description
    )


_SNAPSHOT_KEYS = set(LOAN_KEY)

LISTED_LOANS = Table(
    "listed_loans",
    "serving",
    "payment-trouble loan × release",
    (
        LOAN_ID,
        RELEASE_MONTH,
        *(c for c in LOAN_SNAPSHOTS.columns if c.name not in _SNAPSHOT_KEYS),
        *_FLAG_COLUMNS,
        _col(
            "pd_calibrated",
            DEC,
            "Probability of default in the next 12 months; null when no model scored the release",
            null=True,
        ),
        _col(
            "top_drivers",
            ColType.DRIVERS,
            _TOP_DRIVERS_DOC + "; null when no model scored the release",
            null=True,
        ),
        _col(
            "default_next_12m",
            BOOL,
            "Defaulted within 12 months of the release; null for the live release",
            null=True,
        ),
        _col("outcome", STR, "What happened to the loan (from loan_outcomes)", values=OUTCOMES),
        _col(
            "outcome_status",
            STR,
            "so_far while the 12-month window is open, complete after",
            values=OUTCOME_STATUSES,
        ),
    ),
    key=LOAN_KEY,
    description="Everything the loan-detail page shows for a loan on the list, in one row",
)

LOAN_HISTORY = Table(
    "loan_history",
    "serving",
    "loan × month",
    (
        LOAN_ID,
        _col("month", DATE, "Reporting month"),
        _col(
            "months_delinquent",
            INT,
            "Payments behind that month (0 = current), field 40; null in the month the loan leaves the book",
            null=True,
        ),
        _col("in_forbearance", BOOL, "In forbearance that month (field 102 = F)"),
        _col("modified", BOOL, "Loan modified as of that month (field 42 = Y)"),
        _col("current_upb", DEC, "Unpaid balance that month, $" + _BLANK, null=True),
        _col(
            "current_interest_rate",
            DEC,
            "Interest rate that month, %; null in the month the loan leaves the book",
            null=True,
        ),
    ),
    key=("loan_id", "month"),
    description=(
        "Monthly payment record for every loan on the list at any served release, "
        "from 36 months before its first listing to the latest release, stored once per month"
    ),
)

PORTFOLIO_SUMMARY = Table(
    "portfolio_summary",
    "serving",
    "release × acquisition year × state × metro × servicer",
    (
        _col("release_month", DATE, "Release"),
        _col("acquisition_year", INT, "Year Fannie Mae acquired the loans"),
        _col("property_state", STR, "Two-letter state code"),
        _col("msa", STR, "Metro area code (00000 if none)"),
        _col(
            "servicer",
            STR,
            f"Servicer name in the release month (field 6); '{SERVICER_NOT_REPORTED}' when blank",
        ),
        _col("active_loans", INT, "Active loans in the group at the release"),
        _col("total_upb", DEC, "Their total unpaid balance, $"),
        _col("trouble_loans", INT, "Loans on the payment-trouble list"),
        _col("loans_by_tier", ColType.INTS, "Payment-trouble loans in tiers 1, 2, 3 and 4, in that order"),
        _col(
            "defaults_next_12m",
            INT,
            "Loans that defaulted within 12 months of the release; "
            "so far for open windows, null for the live release",
            null=True,
        ),
        _col("default_rate", DEC, "defaults_next_12m / active_loans; null for the live release", null=True),
        _col("outcome_status", STR, "Whether the 12-month outcomes are complete", values=OUTCOME_STATUSES),
        _col(
            "pd_p50",
            DEC,
            "Median pd_calibrated of the group's payment-trouble loans; null when there are none "
            "or no model scored the release",
            null=True,
        ),
        _col("pd_p90", DEC, "90th percentile of the same", null=True),
        _col("pd_p99", DEC, "99th percentile of the same", null=True),
    ),
    key=("release_month", "acquisition_year", "property_state", "msa", "servicer"),
    description="Pre-computed counts for the portfolio dashboard; the app sums rows for coarser views",
)

CODE_LABELS = Table(
    "code_labels",
    "serving",
    "field × code",
    (
        _col("field", STR, "Column the code belongs to, for example loan_purpose"),
        _col("code", STR, "Fannie Mae code, for example C"),
        _col("label", STR, "Text the app shows, for example Cash-out refinance"),
    ),
    key=("field", "code"),
    description="Text for every Fannie Mae code",
)

LOAN_INDEX = Table(
    "loan_index",
    "serving",
    "loan acquired from 2019 Q1 on",
    (
        LOAN_ID,
        _col("acquisition_quarter", STR, "Quarter Fannie Mae acquired the loan, for example 2019Q1"),
        _col("first_release", DATE, "First release where the loan is in loan_snapshots"),
        _col("last_release", DATE, "Last release where the loan is in loan_snapshots"),
        _col("final_outcome", STR, "Outcome as of the latest data", values=OUTCOMES),
        _col("outcome_month", DATE, "Month of the default or exit; null while active", null=True),
    ),
    key=("loan_id",),
    description="Every loan, so Find a loan can go straight to the right gold partition",
)

QUEUE_RESULTS = Table(
    "queue_results",
    "serving",
    "release × tier",
    (
        RELEASE_MONTH,
        _col("tier", INT, "Tier 1–4", values=TIERS),
        _col("order_source", STR, "How the tier is ordered: rule or model", values=ORDER_SOURCES),
        _col("trouble_loans", INT, "Payment-trouble loans in the tier, on every loan of the list"),
        _col("defaults", INT, "Loans in the tier with a default in the next 12 months"),
        _col(
            "defaults_chosen", INT, "Defaults in the tier's first review_queue_size loans by the chosen order"
        ),
        _col(
            "defaults_rule", INT, "Defaults in the tier's first review_queue_size loans by the r2 rule order"
        ),
        _col(
            "defaults_model",
            INT,
            "Defaults in the first review_queue_size loans by the model's order; null when no model "
            "scored the release",
            null=True,
        ),
        _col("complete", BOOL, "Every tier of the release has complete outcomes, so the page shows it"),
    ),
    key=("release_month", "tier"),
    description=(
        "The Releases and model page's queue results: each tier's defaults in its first "
        "review_queue_size loans by the chosen order, the r2 rule order and the model. Built at "
        "export from watchlist and listed_loans, so the API reads it rather than computing it"
    ),
)

TYPICAL_VALUES = Table(
    "typical_values",
    "serving",
    "release × numeric feature of listed_loans",
    (
        RELEASE_MONTH,
        _col("feature", STR, "Column of listed_loans the values describe"),
        _col("n", INT, "Loans on the list at the release with a value for the feature (at least 2)"),
        _col("p25", DEC, "25th percentile of the feature over those loans"),
        _col("median", DEC, "Median of the feature over those loans"),
        _col("p75", DEC, "75th percentile of the feature over those loans"),
    ),
    key=("release_month", "feature"),
    description=(
        "The Risk Explainer's typical values: each driver's feature over the loans on the list at the "
        "release, built at export by typical_values_sql so the API reads a few rows, not the list"
    ),
)

METRO_DENIALS = Table(
    "metro_denials",
    "serving",
    "release × metro",
    (
        _col("release_month", DATE, "Release whose rates these are"),
        _col(
            "hmda_year",
            INT,
            "HMDA year the metro's counts are from: the year before the release's year, or the fallback",
        ),
        _col(
            "msa",
            STR,
            "HMDA metro code (2023 codes; a code a release still uses before the change is not mapped)",
        ),
        _col("applications", INT, "HMDA conventional applications in the metro"),
        _col("denials", INT, "Of those, denied"),
        _col("denial_rate", DEC, "denials / applications"),
        _col("minority", INT, "Applications from minority applicants (of known race)"),
        _col("minority_denials", INT, "Of those, denied"),
        _col("minority_denial_rate", DEC, "minority_denials / minority; null when none", null=True),
        _col("age62", INT, "Applications from applicants 62 or older"),
        _col("age62_denials", INT, "Of those, denied"),
        _col("age62_denial_rate", DEC, "age62_denials / age62; null when none", null=True),
    ),
    key=("release_month", "msa"),
    description=(
        "HMDA denial rates per metro for the fairness check, for the HMDA year each release uses. "
        "Metro-level context only; never joined to a loan row"
    ),
)

SERVING_TABLES: dict[str, Table] = {
    t.name: t
    for t in (
        METRO_DENIALS,
        _serving_copy(WATCHLIST),
        _serving_copy(LIST_MOVEMENT),
        _serving_copy(
            LOAN_FLAGS,
            grain="loan × release, payment-trouble loans only",
            description="loan_flags rows with payment_trouble true: why a loan is flagged",
        ),
        _serving_copy(FAIRNESS_REPORT),
        _serving_copy(MODEL_REGISTRY),
        _serving_copy(DESIGN_CHECK),
        QUEUE_RESULTS,
        LISTED_LOANS,
        TYPICAL_VALUES,
        LOAN_HISTORY,
        PORTFOLIO_SUMMARY,
        CODE_LABELS,
        LOAN_INDEX,
    )
}

# ------------------------------------------------------------------------- serving/current.json

_SHA256 = re.compile(r"^[0-9a-f]{64}$")


class ServingPointer(BaseModel):
    """A serving pointer (``serving/staging.json``, ``serving/production.json``): which serving file it names.

    ``export_serving`` writes it last, after the file is uploaded, so a failed run leaves the API on
    the previous release. ``path`` is relative to the folder that holds ``serving/`` (the bucket root
    in S3; ``tests/fixtures/`` for the fixture).
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: int = Field(SCHEMA_VERSION, description="SCHEMA_VERSION the file was built with")
    live_release: str = Field(description="The live release, YYYY-MM")
    served_releases: list[str] = Field(
        description="Every release in the file, oldest first, no repeats, ending with live_release"
    )
    path: str = Field(description="Serving file, for example serving/2026-06/loansight.duckdb")
    sha256: str = Field(description="SHA-256 of the serving file, lowercase hex")
    size_bytes: int = Field(gt=0, description="Size of the serving file in bytes")
    model_version: str = Field(description="Model in use at the live release (model_registry.model_version)")
    built_at: datetime = Field(description="When export_serving finished, with a time zone")

    @field_validator("live_release")
    @classmethod
    def _release(cls, v: str) -> str:
        parse_release(v)
        return v

    @field_validator("served_releases")
    @classmethod
    def _served(cls, v: list[str]) -> list[str]:
        if not v:
            raise ValueError("served_releases is empty")
        for r in v:
            parse_release(r)
        for older, newer in pairwise(v):
            if parse_release(newer) <= parse_release(older):
                raise ValueError(
                    f"served_releases must be oldest first with no repeats: {older} then {newer}"
                )
        return v

    @field_validator("path")
    @classmethod
    def _path(cls, v: str) -> str:
        if not v.endswith(".duckdb") or v.startswith("/") or "://" in v or ".." in v.split("/"):
            raise ValueError(f"path must be a relative path to a .duckdb file: {v!r}")
        return v

    @field_validator("sha256")
    @classmethod
    def _sha(cls, v: str) -> str:
        if not _SHA256.match(v):
            raise ValueError("sha256 must be 64 lowercase hex characters")
        return v

    @field_validator("built_at")
    @classmethod
    def _aware(cls, v: datetime) -> datetime:
        if v.tzinfo is None:
            raise ValueError("built_at needs a time zone")
        return v

    @model_validator(mode="after")
    def _live_is_last(self) -> ServingPointer:
        if self.served_releases[-1] != self.live_release:
            raise ValueError("the last of served_releases must be live_release")
        if self.schema_version != SCHEMA_VERSION:
            raise ValueError(f"schema_version {self.schema_version}; this code reads {SCHEMA_VERSION}")
        return self


# ------------------------------------------------------------------------------ contract check


class _Connection(Protocol):
    def execute(self, query: str, parameters: Any = ...) -> Any: ...


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def check_duckdb(con: _Connection, tables: dict[str, Table] | None = None) -> list[str]:
    """Check a DuckDB serving file against the schemas. Returns the problems; empty means it passes.

    Checks that every table exists with exactly its columns and types, that non-nullable columns
    have no nulls, that enumerated columns hold only their allowed values, and that keys are unique.
    The fixture and the real serving file go through this same check.
    """
    tables = SERVING_TABLES if tables is None else tables
    problems: list[str] = []
    rows = con.execute(
        "SELECT table_name, column_name, data_type FROM information_schema.columns "
        "WHERE table_schema = 'main' ORDER BY table_name, ordinal_position"
    ).fetchall()
    found: dict[str, dict[str, str]] = {}
    for table_name, column_name, data_type in rows:
        found.setdefault(table_name, {})[column_name] = data_type

    for name, table in tables.items():
        actual = found.get(name)
        if actual is None:
            problems.append(f"{name}: table missing")
            continue
        for extra in sorted(set(actual) - set(table.names)):
            problems.append(f"{name}.{extra}: column not in the schema")
        typed_ok = []
        for col in table.columns:
            got = actual.get(col.name)
            if got is None:
                problems.append(f"{name}.{col.name}: column missing")
            elif got != col.type.duckdb:
                problems.append(f"{name}.{col.name}: type {got}, expected {col.type.duckdb}")
            else:
                typed_ok.append(col)
        for col in typed_ok:
            c, t = _q(col.name), _q(name)
            if not col.nullable:
                sql = f"SELECT count(*) FROM {t} WHERE {c} IS NULL"  # noqa: S608 - quoted schema names
                n = con.execute(sql).fetchone()[0]
                if n:
                    problems.append(f"{name}.{col.name}: {n} nulls in a non-nullable column")
            if col.values is not None:
                sql = f"SELECT DISTINCT {c} FROM {t} WHERE {c} IS NOT NULL AND NOT list_contains(?, {c}) LIMIT 5"  # noqa: S608, E501
                bad = con.execute(sql, [list(col.values)]).fetchall()
                if bad:
                    problems.append(f"{name}.{col.name}: values not allowed: {[r[0] for r in bad]}")
        if table.key and all(k in actual for k in table.key):
            keys = ", ".join(_q(k) for k in table.key)
            sql = f"SELECT count(*) FROM (SELECT {keys} FROM {_q(name)} GROUP BY {keys} HAVING count(*) > 1)"  # noqa: S608
            dupes = con.execute(sql).fetchone()[0]
            if dupes:
                problems.append(f"{name}: {dupes} duplicate keys on ({', '.join(table.key)})")
    return problems


def check_serving(pointer_file: Path | str) -> list[str]:
    """Check ``serving/current.json`` and the serving file it points to. Empty means it passes.

    The fixture (``tests/fixtures/serving/current.json``) and the real file go through this same
    check: the pointer is valid, the file exists with the recorded size and SHA-256, it passes
    :func:`check_duckdb`, and every served release has rows in ``watchlist``. Needs ``duckdb``.
    """
    import duckdb

    pointer_file = Path(pointer_file)
    try:
        pointer = ServingPointer.model_validate_json(pointer_file.read_text())
    except (OSError, ValueError) as exc:
        return [f"{pointer_file}: {exc}"]
    db = pointer_file.parent.parent / pointer.path
    if not db.is_file():
        return [f"{db}: serving file missing"]
    problems = []
    data = db.read_bytes()
    if len(data) != pointer.size_bytes:
        problems.append(f"{db.name}: {len(data)} bytes, current.json says {pointer.size_bytes}")
    if hashlib.sha256(data).hexdigest() != pointer.sha256:
        problems.append(f"{db.name}: SHA-256 does not match current.json")
    con = duckdb.connect(str(db), read_only=True)
    try:
        problems += check_duckdb(con)
        if not problems:
            found = {
                r[0].strftime("%Y-%m")
                for r in con.execute("SELECT DISTINCT release_month FROM watchlist").fetchall()
            }
            missing = [r for r in pointer.served_releases if r not in found]
            if missing:
                problems.append(f"watchlist: no rows for served releases {missing}")
            extra = sorted(found - set(pointer.served_releases))
            if extra:
                problems.append(f"watchlist: rows for releases not in served_releases {extra}")
    finally:
        con.close()
    return problems
