"""Pydantic schemas of the MCP tool results and the LLM's structured outputs. The /ask and /explain bodies
are in ``responses.py``."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from loansight_ai.responses import DriverExplanation


class GuidanceChunk(BaseModel):
    chunk_id: str
    doc: str
    section_id: str
    title: str
    url: str
    page: int | None = None  # the glossary page; None for the guides' web pages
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
    # Set with error_code "needs_confirmation": DuckDB's EXPLAIN estimate, the most rows any step reads.
    estimated_rows: int | None = None


# ======================================================================================
# LLM structured outputs (validated by the gateway; never trusted beyond their schema)
# ======================================================================================
class RouteDecision(BaseModel):
    route: Literal["analyst", "explainer", "out_of_scope"]
    confidence: float = Field(ge=0, le=1)
    reason: str = Field(max_length=300)


class TermList(BaseModel):
    """The Portfolio Analyst's key terms: the words in a question whose guide definition the planner needs."""

    terms: list[str] = Field(default_factory=list, max_length=4)


class SQLPlan(BaseModel):
    """The Portfolio Analyst's plan: one query, or, when the question is too vague to write one, a single
    clarifying question and no SQL (status needs_clarification). An empty ``sql`` without a question
    fails validation in the data service like any bad query, and is fed back for a retry."""

    sql: str = Field(default="", max_length=5000)
    rationale: str = Field(default="", max_length=600)
    clarifying_question: str | None = Field(default=None, max_length=300)


class Narrative(BaseModel):
    answer: str = Field(min_length=1, max_length=2500)
    caveats: str | None = Field(default=None, max_length=600)
    confidence: Literal["low", "medium", "high"] = "medium"
    # ids of the guide passages the answer relies on (from the input's passages only)
    citation_ids: list[str] = Field(default_factory=list, max_length=6)


class RiskExplanation(BaseModel):
    """The Risk Explainer's output: the narrative parts of ``FlagExplanation`` (``responses.py``). The
    loan's facts in ``FlagExplanation`` come from the serving file, never from the LLM."""

    narrative: str = Field(min_length=1, max_length=1200)
    driver_explanations: list[DriverExplanation] = Field(default_factory=list, max_length=6)
    caveats: str | None = Field(default=None, max_length=600)
    confidence: Literal["low", "medium", "high"] = "medium"
