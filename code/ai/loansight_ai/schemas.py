"""Pydantic schemas shared by the API (contract C4), the MCP server and the agents."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from loansight_ai.contracts import NUMERIC_RANGES

R = NUMERIC_RANGES


class LoanProfile(BaseModel):
    """An origination profile to score (what-if). Origination-time information only."""

    model_config = ConfigDict(extra="forbid")

    credit_score: int = Field(ge=R["credit_score"].lo, le=R["credit_score"].hi)
    orig_ltv: float = Field(ge=R["orig_ltv"].lo, le=R["orig_ltv"].hi, description="Percent")
    dti: float = Field(ge=R["dti"].lo, le=R["dti"].hi, description="Percent")
    orig_interest_rate: float = Field(ge=R["orig_interest_rate"].lo, le=R["orig_interest_rate"].hi)
    orig_upb: float = Field(ge=R["orig_upb"].lo, le=R["orig_upb"].hi, description="USD")
    loan_purpose: str = Field(description="P, C, R or U")
    orig_loan_term: int | None = Field(None, ge=R["orig_loan_term"].lo, le=R["orig_loan_term"].hi)
    num_units: int | None = Field(None, ge=R["num_units"].lo, le=R["num_units"].hi)
    mi_pct: float | None = Field(None, ge=R["mi_pct"].lo, le=R["mi_pct"].hi)
    first_time_homebuyer: str | None = None
    property_type: str | None = None
    occupancy_status: str | None = None
    channel: str | None = None
    amortization_type: str | None = None
    prepayment_penalty: str | None = None
    special_eligibility_program: str | None = None


class Driver(BaseModel):
    feature: str
    label: str
    value: Any
    reference: float | None = Field(None, description="Median training value (numeric features)")
    contribution_logodds: float
    direction: Literal["increases_risk", "decreases_risk"]


class ScoreResult(BaseModel):
    model_version: str
    pd_calibrated: float = Field(description="Calibrated probability of default within 36 months")
    pd_raw: float
    risk_decile: int = Field(description="1 = lowest risk, 10 = highest, vs. the reference vintage")
    reference_base_rate: float
    drivers: list[Driver]
    defaults_applied: dict[str, Any] = Field(default_factory=dict,
                                             description="Optional fields filled with training defaults")
    disclaimer: str = "Analytics only; not a credit decision."


class GuidanceChunk(BaseModel):
    chunk_id: str
    doc: str
    section_id: str
    title: str
    url: str
    text: str
    score: float


class SQLResult(BaseModel):
    ok: bool
    sql_executed: str | None = None
    columns: list[str] = Field(default_factory=list)
    rows: list[list[Any]] = Field(default_factory=list)
    row_count: int = 0
    truncated: bool = False
    elapsed_ms: float = 0.0
    data_version: str | None = None
    error_code: str | None = None
    error: str | None = None


# ======================================================================================
# LLM structured outputs (validated by the gateway; never trusted beyond their schema)
# ======================================================================================
class RouteDecision(BaseModel):
    route: Literal["analyst", "explainer", "out_of_scope"]
    confidence: float = Field(ge=0, le=1)
    reason: str = Field(max_length=300)


class SQLPlan(BaseModel):
    sql: str = Field(min_length=6, max_length=5000)
    rationale: str = Field(default="", max_length=600)


class Narrative(BaseModel):
    answer: str = Field(min_length=1, max_length=2500)
    caveats: str | None = Field(default=None, max_length=600)


class ProfileDraft(BaseModel):
    """Loan attributes the user mentioned; anything not stated stays null."""
    loan_id: str | None = None
    credit_score: int | None = None
    orig_ltv: float | None = None
    dti: float | None = None
    orig_interest_rate: float | None = None
    orig_upb: float | None = None
    loan_purpose: str | None = None
    occupancy_status: str | None = None
    property_type: str | None = None
    first_time_homebuyer: str | None = None
    channel: str | None = None
    orig_loan_term: int | None = None
    num_units: int | None = None
    mi_pct: float | None = None


class DriverExplanation(BaseModel):
    feature: str
    explanation: str = Field(max_length=600)
    citation_ids: list[str] = Field(default_factory=list)


class RiskExplanation(BaseModel):
    summary: str = Field(min_length=1, max_length=1200)
    drivers: list[DriverExplanation] = Field(default_factory=list, max_length=6)
    caveats: str | None = Field(default=None, max_length=600)
    confidence: Literal["low", "medium", "high"] = "medium"


# ======================================================================================
# API (contract C4)
# ======================================================================================
Status = Literal["answered", "refused", "clarify", "fallback", "error"]


class AskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=4000)


class AskResponse(BaseModel):
    trace_id: str
    status: Status
    route: str | None = None
    answer: str
    sql: str | None = None
    columns: list[str] = Field(default_factory=list)
    rows: list[list[Any]] = Field(default_factory=list)
    row_count: int = 0
    truncated: bool = False
    grounded: bool | None = None
    fallback_used: bool = False
    data_version: str | None = None
    warnings: list[str] = Field(default_factory=list)
    usage: dict[str, Any] = Field(default_factory=dict)
    latency_ms: float = 0.0


class ExplainRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    profile: LoanProfile | None = None
    loan_id: str | None = Field(default=None, max_length=20)

    @model_validator(mode="after")
    def _exactly_one(self) -> ExplainRequest:
        if (self.profile is None) == (self.loan_id is None):
            raise ValueError("provide exactly one of 'profile' or 'loan_id'")
        return self


class Citation(BaseModel):
    chunk_id: str
    section_id: str
    title: str
    url: str


class ExplainResponse(BaseModel):
    trace_id: str
    status: Status
    answer: str
    score: ScoreResult | None = None
    loan: dict[str, Any] | None = None
    explanation: RiskExplanation | None = None
    citations: list[Citation] = Field(default_factory=list)
    grounded: bool | None = None
    fallback_used: bool = False
    warnings: list[str] = Field(default_factory=list)
    usage: dict[str, Any] = Field(default_factory=dict)
    latency_ms: float = 0.0
