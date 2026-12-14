"""Response bodies. Each matches the schema of the same name in ``docs/api/openapi.yaml``."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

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
    outcome_status: OutcomeStatus


class WatchlistRow(BaseModel):
    loan_id: str
    rank: int
    tier: int
    rank_in_tier: int
    order_source: OrderSource
    reason: str
    pd_calibrated: float | None
    top_drivers: list[Driver]
    months_delinquent_now: int
    last_late_month: str | None
    credit_score: int | None
    state: str
    loan_age: int
    change_since_previous: Change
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
