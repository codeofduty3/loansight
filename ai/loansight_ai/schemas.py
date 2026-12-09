"""Pydantic schemas shared by the API (contract C4), the MCP server and the agents."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class Driver(BaseModel):
    """One of a loan's top drivers, as stored with its score by the pipeline."""

    feature: str
    label: str
    value: Any
    contribution_logodds: float
    direction: Literal["increases_risk", "decreases_risk"]


class LoanScore(BaseModel):
    """A loan's stored score. Every score comes from the pipeline run; the AI layer never scores."""

    model_version: str
    pd_calibrated: float
    risk_decile: int = Field(description="1 = lowest risk, 10 = highest")
    drivers: list[Driver]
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
    loan_id: str = Field(min_length=1, max_length=20)


class Citation(BaseModel):
    chunk_id: str
    section_id: str
    title: str
    url: str


class ExplainResponse(BaseModel):
    trace_id: str
    status: Status
    answer: str
    score: LoanScore | None = None
    loan: dict[str, Any] | None = None
    explanation: RiskExplanation | None = None
    citations: list[Citation] = Field(default_factory=list)
    grounded: bool | None = None
    fallback_used: bool = False
    warnings: list[str] = Field(default_factory=list)
    usage: dict[str, Any] = Field(default_factory=dict)
    latency_ms: float = 0.0
