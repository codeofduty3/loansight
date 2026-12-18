"""Response bodies. Each matches the schema of the same name in ``docs/api/openapi.yaml``."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from loansight_common.releases import RELEASE_PATTERN

OutcomeStatus = Literal["unknown", "so_far", "complete"]
Decision = Literal["promoted", "kept_current"]
OrderSource = Literal["rule", "model"]


class Error(BaseModel):
    detail: str


class Health(BaseModel):
    status: Literal["ok", "degraded", "down"]
    live_release: str | None = None
    serving_file: Literal["ok", "missing"] | None = None
    s3: Literal["ok", "unreachable"] | None = None
    sqlite: Literal["ok", "restored", "error"] | None = None
    last_backup_at: str | None = None
    llm: Literal["ok", "fallback", "unavailable"] | None = None


class ServingReload(BaseModel):
    changed: bool = Field(description="True when the API switched to a new serving file")
    live_release: str
    sha256: str = Field(description="SHA-256 of the serving file the API serves now")


class Release(BaseModel):
    """Fields the serving file doesn't have for a release are left unset and so left out of the
    response; ``model_version`` and ``champion_decision`` are always set, null when there is none."""

    release: str
    is_live: bool
    outcome_status: OutcomeStatus
    outcome_window_end: str | None = None
    model_version: str | None = None
    champion_decision: Decision | None = None
    # Tier ("1"-"4") -> what ordered it at the release.
    tier_order: dict[Literal["1", "2", "3", "4"], OrderSource] | None = None
    active_loans: int | None = None
    trouble_loans: int | None = None


class ModelVersion(BaseModel):
    model_version: str
    trained_at: str
    train_releases: list[str]
    holdout_release: str
    train_rows: int
    train_loans: int
    c_value: float
    calib_a: float
    calib_b: float
    holdout_top_defaults_model: int
    holdout_top_defaults_current: int | None
    holdout_pr_auc: float
    calib_mean_pred_raw: float
    calib_mean_pred: float
    calib_actual: float
    order_defaults_model: list[int] = Field(min_length=4, max_length=4)
    order_defaults_rule: list[int] = Field(min_length=4, max_length=4)
    promoted: bool
    decision: Decision
    decision_reason: str


class DesignCheckRow(BaseModel):
    """One ``design_check`` row: a tier's review queue at a replayed release, chosen order against r2."""

    population: Literal["sample", "outside_sample"]
    model_name: str
    release: str
    tier: int
    model_version: str
    train_includes_2020: bool
    order_source: OrderSource
    trouble_loans: int
    defaults: int
    queue_size: int
    defaults_rule: int
    defaults_model: int
    defaults_chosen: int
    only_chosen_loans: int
    only_chosen_defaults: int
    only_rule_defaults: int
    run_at: str
    code_commit: str


class DesignCheckVerdict(BaseModel):
    """Decision rule 0 on one population and model specification, recomputed from its rows."""

    population: Literal["sample", "outside_sample"]
    model_name: str
    confirmed: bool
    releases: int
    first_release: str
    last_release: str
    queue_size: int
    defaults_chosen: int
    defaults_rule: int
    defaults_model: int
    difference: int
    interval_low: float
    interval_high: float
    run_at: str
    code_commit: str


class DesignCheck(BaseModel):
    draws: int
    seed: int
    verdicts: list[DesignCheckVerdict]
    rows: list[DesignCheckRow]


class TierQueueResult(BaseModel):
    """A tier at one release: defaults in its first ``queue_size`` loans by each order."""

    tier: int
    order_source: OrderSource
    trouble_loans: int
    defaults: int
    defaults_chosen: int
    defaults_rule: int
    defaults_model: int | None


class ReleaseQueueResults(BaseModel):
    release: str
    model_version: str | None
    tiers: list[TierQueueResult]


class QueueResults(BaseModel):
    queue_size: int
    releases: list[ReleaseQueueResults]


# ---------------------------------------------------------------- the payment-trouble list (P2)
Change = Literal["new", "moved_up", "moved_down", "same"]
FromStatus = Literal["not_listed", "tier_1", "tier_2", "tier_3", "tier_4"]
ToStatus = Literal["tier_1", "tier_2", "tier_3", "tier_4", "off_list", "defaulted", "exited"]
TierKey = Literal["1", "2", "3", "4"]


class Driver(BaseModel):
    feature: str
    label: str | None = None
    contribution: float


class Outcome(BaseModel):
    """Left out for the live release, whose 12-month window hasn't started."""

    default_next_12m: bool | None = None
    outcome: Literal["defaulted", "prepaid", "other_exit", "active"]
    outcome_month: str | None = None  # only from gold: listed_loans has no outcome_month
    outcome_status: OutcomeStatus


class Flag(BaseModel):
    r1_30dpd: bool
    r2_60dpd: bool
    r3_late_12m: bool
    r4_forbearance_6m: bool
    payment_trouble: bool
    tier: int | None
    tier_reason: str | None


class Score(BaseModel):
    model_version: str | None
    pd_calibrated: float
    rank_in_tier: int
    tier_loans: int
    top_drivers: list[Driver]


class HistoryMonth(BaseModel):
    """A field the month has no value for (the month the loan leaves the book) is left out."""

    month: str
    months_delinquent: int | None = None
    in_forbearance: bool | None = None
    modified: bool | None = None
    current_upb: float | None = None
    current_interest_rate: float | None = None


class ReleasePoint(BaseModel):
    release: str
    on_list: bool
    tier: int | None
    pd_calibrated: float | None


ReviewDecision = Literal["confirm", "dismiss"]


class ReviewRequest(BaseModel):
    release: str = Field(pattern=RELEASE_PATTERN.pattern)
    decision: ReviewDecision
    reason: str | None = Field(None, max_length=1000)


class Review(BaseModel):
    loan_id: str
    release: str
    decision: ReviewDecision
    reason: str | None
    reviewer: str
    decided_at: datetime


class LoanDetail(BaseModel):
    """Fields with no data are left unset, and so left out of the response."""

    loan_id: str
    release: str
    data_as_of: str | None = None
    status: Literal["active", "defaulted", "prepaid", "other_exit", "not_yet_acquired"]
    as_of_release: str | None = None
    on_list: bool
    acquisition_quarter: str | None = None
    snapshot: dict[str, Any] | None = None
    flag: Flag | None = None
    score: Score | None = None
    outcome: Outcome | None = None
    payment_history: list[HistoryMonth] | None = None
    release_history: list[ReleasePoint] | None = None
    in_review_queue: bool | None = None
    latest_review: Review | None = None


class WatchlistRow(BaseModel):
    loan_id: str
    rank: int
    tier: int
    rank_in_tier: int
    order_source: OrderSource
    rule_rank_in_tier: int
    reason: str
    pd_calibrated: float | None
    top_drivers: list[Driver]
    months_delinquent_now: int
    last_late_month: str | None
    credit_score: int | None
    state: str
    loan_age: int
    change_since_previous: Change
    in_review_queue: bool
    outcome: Outcome | None = None


class WatchlistPage(BaseModel):
    release: str
    tier_order: dict[TierKey, OrderSource]
    total: int
    page: int
    page_size: int
    items: list[WatchlistRow]


class SummaryGroup(BaseModel):
    group: str
    label: str | None
    active_loans: int | None
    on_list: int
    share_on_list: float | None
    share_change_points: float | None
    by_tier: dict[TierKey, int]
    new_this_release: int
    default_rate: float | None


class WatchlistSummary(BaseModel):
    release: str
    group_by: str
    groups: list[SummaryGroup]


class MovementCell(BaseModel):
    from_status: FromStatus
    to_status: ToStatus
    loans: int
    upb: float


class Movement(BaseModel):
    release: str
    previous_release: str
    cells: list[MovementCell]


class PortfolioRow(BaseModel):
    group: str
    active_loans: int
    total_upb: float
    trouble_loans: int
    loans_by_tier: dict[TierKey, int]
    defaults_next_12m: int | None
    default_rate: float | None
    outcome_status: OutcomeStatus
    pd_p50: float | None
    pd_p90: float | None
    pd_p99: float | None


class PortfolioSummary(BaseModel):
    release: str
    totals: PortfolioRow
    groups: list[PortfolioRow]


class FairnessRow(BaseModel):
    scope: Literal["list", "queue"]
    group_type: Literal["state", "hmda_minority", "hmda_age62"]
    group_value: str
    active_loans: int
    flagged_loans: int
    flag_rate: float
    precision: float | None
    recall: float | None
    mean_pd: float | None
    actual_rate: float | None
    outcome_status: OutcomeStatus


class MetroDenialRow(BaseModel):
    hmda_year: int
    msa: str
    applications: int
    denials: int
    denial_rate: float
    minority: int
    minority_denials: int
    minority_denial_rate: float | None
    age62: int
    age62_denials: int
    age62_denial_rate: float | None


class MetroDenialsReport(BaseModel):
    release: str
    rows: list[MetroDenialRow]


class FairnessReport(BaseModel):
    release: str
    hmda_year: int | None = None
    rows: list[FairnessRow]


class QueueItem(WatchlistRow):
    queue_rank: int


class TierQueue(BaseModel):
    tier: int
    order_source: OrderSource
    tier_loans: int
    reviewed: int
    confirmed: int
    dismissed: int
    items: list[QueueItem]


class ReviewQueue(BaseModel):
    release: str
    size: int
    tiers: list[TierQueue]


class AtReview(BaseModel):
    """The loan at the release it was reviewed for; empty when the serving file no longer serves it."""

    tier: int | None = None
    rank_in_tier: int | None = None
    order_source: OrderSource | None = None
    pd_calibrated: float | None = None
    top_drivers: list[Driver] | None = None


class LiveStatus(BaseModel):
    release: str
    on_list: bool
    tier: int | None
    pd_calibrated: float | None


class OutcomeSoFar(BaseModel):
    final_outcome: Literal["active", "defaulted", "prepaid", "other_exit"]
    outcome_month: str | None


class ReviewedLoan(BaseModel):
    loan_id: str
    review: Review
    at_review: AtReview
    live: LiveStatus | None = None
    outcome_so_far: OutcomeSoFar | None = None


class ReviewedLoansPage(BaseModel):
    total: int
    defaulted: int
    page: int
    page_size: int
    items: list[ReviewedLoan]
