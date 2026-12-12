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
