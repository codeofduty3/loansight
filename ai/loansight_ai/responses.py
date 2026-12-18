"""Request and response bodies of ``/ask`` and ``/explain`` (issue A3).

Each class matches the schema of the same name in ``docs/api/openapi.yaml``: the same fields, the same
required fields, enums and limits. ``tests/test_responses.py`` compares them with the spec, so a change
to either side fails the tests until the other side follows.

The agents build these objects; the API (issue P3) returns them. They hold what the analyst sees: the
LLM's own structured outputs (``RouteDecision``, ``SQLPlan``, ``Narrative``, ``RiskExplanation``) stay in
``schemas.py`` and are never returned as they are.
"""

from __future__ import annotations

from typing import Annotated, Any, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field, model_serializer

AgentStatus = Literal["answered", "fallback", "needs_confirmation", "needs_clarification", "refused", "error"]
AskRoute = Literal["analyst", "explainer", "out_of_scope", "guardrail"]
Confidence = Literal["high", "medium", "low"]
OrderSource = Literal["rule", "model"]
# A quarter-end month, YYYY-MM: the release and its data-as-of month (common/loansight_common/releases.py)
ReleaseMonth = Annotated[str, Field(pattern=r"^\d{4}-(03|06|09|12)$", examples=["2026-06"])]
# Earlier turns of a conversation that /ask accepts: the most recent ones; the client sends no more
MAX_HISTORY_TURNS = 5


class SpecModel(BaseModel):
    """Base for the spec's schemas.

    A field the spec makes optional but not nullable is declared ``X | None = None`` and named in
    ``omit_when_none``: it is left out of the JSON when it has no value, so the response never holds
    a null the spec doesn't allow.
    """

    omit_when_none: ClassVar[frozenset[str]] = frozenset()

    @classmethod
    def omitted_when_none(cls) -> frozenset[str]:
        names: frozenset[str] = frozenset()
        for klass in cls.__mro__:
            names |= getattr(klass, "omit_when_none", frozenset())
        return names

    @model_serializer(mode="wrap")
    def _leave_out_unset_optionals(self, handler):
        data = handler(self)
        for name in self.omitted_when_none():
            if data.get(name, ...) is None:
                del data[name]
        return data


# ======================================================================================
# Shared
# ======================================================================================
class Usage(SpecModel):
    """LLM use for this request, from ``llm_calls``."""

    llm_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cache_hits: int = 0
    cost_usd: float = 0.0
    models: list[str] = Field(default_factory=list)


class ToolCall(SpecModel):
    """One data-tool call an agent made for this request, in the order it was made."""

    omit_when_none = frozenset({"error_code"})

    tool: str = Field(examples=["get_loan", "run_sql", "search_guidance"])
    args: dict[str, Any] = Field(description="The arguments the agent sent, without the trace ID")
    ok: bool
    error_code: str | None = None
    latency_ms: float


class AgentEnvelope(SpecModel):
    """Fields every agent response carries."""

    omit_when_none = frozenset({"data_version", "confidence", "needs_review", "usage"})

    trace_id: str = Field(description="Links the response to its rows in llm_calls")
    status: AgentStatus
    release: ReleaseMonth
    data_version: str | None = Field(
        default=None, description="Serving file that answered (changes with each release)"
    )
    answer: str = Field(description="The text shown to the analyst")
    grounded: bool | None = Field(
        description="True when the answer passed the grounding check; null when no narrative was generated"
    )
    fallback_used: bool
    confidence: Confidence | None = None
    needs_review: bool | None = Field(
        default=None,
        description="True when the LLM that wrote the answer graded it confidence: low; the app labels it "
        "for review. Left out when no LLM answer is shown (a template, the rows alone, a refusal)",
    )
    warnings: list[str]
    usage: Usage | None = None
    tool_calls: list[ToolCall] = Field(
        description="The data-tool calls this request made, in order; empty when it made none, and for an "
        "explanation served from the cache (no agent ran)",
    )
    latency_ms: float


class Citation(SpecModel):
    chunk_id: str
    doc: str = Field(examples=["Selling Guide", "Servicing Guide"])
    section_id: str = Field(examples=["B3-6-02"])
    title: str
    url: str
    page: int | None = Field(
        default=None,
        description="Page of the glossary PDF the passage is on; null for the Selling and Servicing Guides, "
        "which are web pages",
    )
    excerpt: str | None = Field(
        default=None,
        max_length=400,
        description="The first two sentences of the passage, in the guide's own words; null when the passage "
        "has no text",
    )


# ======================================================================================
# /explain
# ======================================================================================
class ExplainRequest(SpecModel):
    model_config = ConfigDict(extra="forbid")  # a profile to score is not accepted (A1 dropped /score)
    omit_when_none = frozenset({"release"})

    loan_id: str = Field(max_length=20)
    release: ReleaseMonth | None = None


class Driver(SpecModel):
    """One of the loan's top drivers, as the app shows it."""

    omit_when_none = frozenset({"label"})

    feature: str = Field(examples=["dti"])
    label: str | None = Field(
        default=None, description="Plain-words label shown in the app", examples=["DTI 49%"]
    )
    contribution: float = Field(
        description="Coefficient × standardized value; positive raises the probability"
    )


class DriverExplanation(SpecModel):
    feature: str
    explanation: str = Field(max_length=600)
    citation_ids: list[str] = Field(default_factory=list)


class FlagExplanation(SpecModel):
    """Why one loan is on the payment-trouble list at a release: the facts from the serving file, and
    the narrative (generated, or the template built from those facts)."""

    omit_when_none = frozenset({"order_source"})

    loan_id: str
    release: ReleaseMonth
    data_as_of: ReleaseMonth
    tier: int = Field(ge=1, le=4)
    reason: str = Field(description="tier_reason")
    order_source: OrderSource | None = None
    pd_calibrated: float | None = Field(default=None, description="Null when no model scored the release")
    top_drivers: list[Driver] = Field(
        default_factory=list, max_length=3, description="Empty when no model scored the release"
    )
    narrative: str = Field(max_length=1200, description="3–5 sentences")
    driver_explanations: list[DriverExplanation] = Field(default_factory=list, max_length=6)
    caveats: str | None = Field(default=None, max_length=600)
    template: bool = Field(
        description="True when this is the template explanation built from the loan's facts alone"
    )


class ExplainResponse(AgentEnvelope):
    explanation: FlagExplanation
    citations: list[Citation]


# ======================================================================================
# /ask
# ======================================================================================
class AskTurn(SpecModel):
    """One earlier turn of the conversation, as the client sends it back: the question, the answer text
    the analyst showed for it, and the release it was asked about."""

    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=500)
    answer: str = Field(default="", max_length=4000)
    release: ReleaseMonth
    status: AgentStatus | None = Field(
        default=None,
        description="The status the answer had; a needs_clarification turn counts toward the cap",
    )


class AskRequest(SpecModel):
    model_config = ConfigDict(extra="forbid")
    omit_when_none = frozenset({"release", "confirm_token"})

    question: str = Field(min_length=1, max_length=500)
    release: ReleaseMonth | None = None
    history: list[AskTurn] = Field(
        default_factory=list,
        max_length=MAX_HISTORY_TURNS,
        description="Earlier turns, oldest first, so a follow-up can refer to them",
    )
    confirm_token: str | None = Field(
        default=None, description="From a needs_confirmation response, to run the expensive query"
    )


class AskResponse(AgentEnvelope):
    omit_when_none = frozenset({"row_count", "truncated"})

    route: AskRoute | None = Field(
        default=None, description="Which agent answered; guardrail when the input check refused the question"
    )
    sql: str | None = Field(
        default=None,
        description="The SQL that ran (the last one tried, when status is error; the one waiting, when "
        "status is needs_confirmation)",
    )
    columns: list[str] = Field(default_factory=list)
    rows: list[list[Any]] = Field(default_factory=list)
    row_count: int | None = None
    truncated: bool | None = Field(default=None, description="True when the 200-row limit cut the result")
    explanation: FlagExplanation | None = Field(default=None, description="Set when route is explainer")
    citations: list[Citation] = Field(default_factory=list)
    estimated_rows: int | None = Field(default=None, description="Set when status is needs_confirmation")
    confirm_token: str | None = Field(
        default=None,
        description="Set when status is needs_confirmation; valid for 10 minutes, for this question only",
    )
