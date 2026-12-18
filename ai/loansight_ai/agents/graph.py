"""LoanSight agent graph (LangGraph): router, Portfolio Analyst, Risk Explainer.

    START ─┬─(entry=ask)──► guard_input ──► route ─┬─► plan_sql ◄──┐ (≤3 attempts, error fed back)
           │                    │ blocked          │       │       │
           │                    ▼                  │   run_sql ────┘
           │                   END                 │       │ ok
           │                                       │   narrate ◄──┐ (1 rewrite with problems)
           │                                       │       │      │
           │                                       │ check_narrative ─► END (answer | table-only fallback)
           │                                       │
           │                                       │
           └─(entry=explain)─────────────────────────────────┐ │
                                                load_loan ◄──┘─┘ (MCP get_loan: list, tier or score + drivers)
                                                      │
                                                  retrieve  (MCP search_guidance: the tier, then each driver)
                                                      │
                                                   explain ◄──┐ (1 rewrite with problems)
                                                      │       │
                                              check_explanation ─► END (answer | template fallback)

The LLM proposes at three kinds of node (route, plan_sql, narrate/explain), always through the LiteLLM
gateway. Everything else is deterministic: SQL validation and execution (MCP server), retrieval (index),
grounding / citation / decision-language checks (guardrails). Flags, tiers, scores and drivers come
from the pipeline's serving file; the agents never score or flag a loan. Every failure has a defined fallback.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from typing import Any, Literal, TypedDict

from langgraph.graph import END, START, StateGraph

from loansight_ai.agents import prompts
from loansight_ai.agents.data_client import DataClient
from loansight_ai.config import Settings
from loansight_ai.guardrails.input_guard import check_input
from loansight_ai.guardrails.output_guard import check_output
from loansight_ai.llm.gateway import LLMClient, LLMUnavailable
from loansight_ai.mcp_server.comparison import display
from loansight_ai.responses import Citation, Driver, DriverExplanation, FlagExplanation
from loansight_ai.schemas import Narrative, RiskExplanation, RouteDecision, SQLPlan
from loansight_common.labels import OUTCOME_WINDOW_MONTHS
from loansight_common.schemas import ServingPointer

log = logging.getLogger(__name__)

MAX_SQL_ATTEMPTS = 3
MAX_REWRITES = 1
# Clarifying questions the analyst may ask in a row; after that it answers with its defaults
MAX_CLARIFICATIONS = 2
# Facts the prompts state (default definition); the narrator may repeat them, so they count as evidence.
DOMAIN_FACTS = f"{OUTCOME_WINDOW_MONTHS}-month default window; 90+ days delinquent"
LOAN_ID_RE = re.compile(r"\b\d{12}\b")
SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9])")
# Agent names logged with every LLM call (llm_calls.agent)
ROUTER, ANALYST, EXPLAINER = "router", "portfolio_analyst", "risk_explainer"
# Loan facts shown to the explainer LLM and used as grounding evidence
LOAN_FACTS = (
    "loan_id",
    "acquisition_quarter",
    "property_state",
    "credit_score",
    "orig_ltv",
    "dti",
    "orig_interest_rate",
    "orig_upb",
    "loan_purpose",
    "occupancy_status",
    "property_type",
    "loan_age",
    "current_upb",
    "current_interest_rate",
    "months_delinquent_now",
    "late_months_12m",
    "months_since_last_late",
    "in_forbearance_now",
    "forbearance_6m",
    "modified",
    "outcome",
    "outcome_status",
)

# Tier -> (retrieval topics, query phrase). Proposal 5.5: the payment-trouble list searches the Servicing
# Guide for the tier (delinquency, forbearance, workout options); the query is built here, never by the LLM.
# Tiers are those of docs/model.md 6.1.
TIER_TOPICS: dict[int, tuple[list[str], str]] = {
    1: (["delinquency", "workout"], "60 or more days delinquent, workout options"),
    2: (["delinquency", "workout"], "30 days delinquent, workout options"),
    3: (["forbearance", "workout"], "forbearance plan, workout options after forbearance"),
    4: (["delinquency"], "borrower current after a recent delinquency, preventing default"),
}

# Driver -> (retrieval topics, query phrase). Value-specific phrases for categorical drivers.
DRIVER_TOPICS: dict[str, tuple[list[str], str | dict[str, str]]] = {
    "months_delinquent_now": (["delinquency"], "determining imminent default and managing delinquencies"),
    "worst_dq_12m": (["delinquency"], "delinquency history and imminent default"),
    "late_months_12m": (["delinquency"], "payment history and delinquent months"),
    "late_months_6m": (["delinquency"], "payment history and delinquent months"),
    "cures_36m": (["delinquency", "workout"], "curing a delinquency and alternative workout options"),
    "in_forbearance_now": (["forbearance", "workout"], "forbearance plan eligibility and workout options"),
    "forb_months_12m": (["forbearance"], "forbearance plan duration and repayment after forbearance"),
    "orig_interest_rate": (
        ["orig_interest_rate"],
        "adjustable-rate mortgage requirements and temporary interest rate buydowns",
    ),
    "orig_loan_term": (["orig_loan_term"], "acceptable loan terms"),
    "loan_age": (["loan_age"], "seasoned loans and age of the loan"),
    "rate_change": (["rate_change"], "notifying the borrower of interest rate and payment changes"),
    "months_since_last_late": (["delinquency"], "payment history and time since the last late payment"),
    "num_borrowers": (["borrower"], "borrower eligibility requirements"),
    "has_co_borrower": (["borrower"], "co-signer and non-occupant co-borrower requirements"),
    "orig_upb": (["loan_limit"], "loan limits and maximum loan amount"),
    "loan_purpose": (
        ["cash_out", "loan_purpose"],
        {"C": "cash-out refinance eligibility requirements", "R": "limited cash-out refinance requirements"},
    ),
    "occupancy_status": (
        ["occupancy"],
        {"I": "investment property occupancy requirements", "S": "second home occupancy requirements"},
    ),
    "property_type": (["property_type"], {"MH": "manufactured housing loan eligibility"}),
    "special_eligibility": (["special_program"], {"H": "HomeReady mortgage eligibility"}),
    "first_time_homebuyer": (["first_time_homebuyer"], {"Y": "first-time homebuyer requirements"}),
}


def _multi_sentence_problems(explanations: list[DriverExplanation]) -> list[str]:
    """A driver's explanation is one plain sentence. The tier item is exempt: it explains the payment
    record."""
    out = []
    for item in explanations:
        if item.feature == "tier":
            continue
        parts = [p for p in SENTENCE_BREAK.split(item.explanation.strip()) if p]
        if len(parts) > 1:
            out.append(f"the explanation of {item.feature} has {len(parts)} sentences; write one")
    return out


class AgentState(TypedDict, total=False):
    trace_id: str
    entry: Literal["ask", "explain"]
    question: str
    history: list[dict]  # earlier turns of the conversation: question, answer, release (oldest first)
    next: str
    status: str
    route: str
    answer: str
    warnings: list[str]
    fallback_used: bool
    grounded: bool | None
    # analyst
    confirmed: bool  # the user confirmed a query on the gold tables (the full tables in S3)
    estimated_rows: int | None  # with status needs_confirmation: EXPLAIN's estimate of the rows read
    sql_failures: list[dict]
    sql_result: dict
    data_version: str
    narrate_problems: list[str]
    narrate_rewrites: int
    # explainer
    release: str | None  # requested release (None: the live one); then the release that answered
    lookup_error: str  # get_loan's error_code when the loan can't be explained at that release
    facts: dict | None
    loan_id: str | None
    loan: dict | None
    flag: dict | None
    passages: list[dict]  # each with "for": the searches that found it ("tier" or "driver:<feature>")
    passage_sources: dict[str, list[str]]  # chunk_id -> the searches that found it
    explanation: dict | None  # RiskExplanation fields: narrative, driver_explanations, caveats
    template: bool
    confidence: str | None  # the answering LLM's own grade; low sets needs_review (openapi.yaml)
    explain_problems: list[str]
    explain_rewrites: int


# Guidance passages that describe a condition on the loan. A passage is kept only when the loan meets its
# condition, so the model never cites a rule for a loan the rule does not cover.
#   D2-3.2-01#0, #1: eligibility to START a forbearance plan; a loan already in forbearance is not a new case.
#   D2-3.1-01#1: the workout options a mortgage insurer or guarantor makes available; the loan's mortgage
#   insurance (mi_pct > 0) is the proxy for an insurer. Government guarantees are not in the serving data.
PASSAGE_CONDITIONS = {
    "D2-3.2-01#0": lambda loan: not loan.get("in_forbearance_now"),
    "D2-3.2-01#1": lambda loan: not loan.get("in_forbearance_now"),
    "D2-3.1-01#1": lambda loan: bool(loan.get("mi_pct")),
}


def _passage_applies(chunk_id: str, loan: dict) -> bool:
    condition = PASSAGE_CONDITIONS.get(chunk_id)
    return condition is None or condition(loan)


_UP_WORDS = re.compile(r"\b(raises?|raised|increases?|increased|higher|rises?|risen)\b", re.I)
_DOWN_WORDS = re.compile(r"\b(lowers?|lowered|reduces?|reduced|decreases?|decreased|falls?|fallen)\b", re.I)
_ARGUES_WITH_GUIDE = re.compile(r"\balthough\b[^.;]*\b(guid\w*|passage|policy|guide)\b", re.I)


def _direction_problems(driver_explanations: list, drivers: list[dict]) -> list[str]:
    """A driver's sentence must say the odds move the way odds_change_pct does: up when it is positive,
    down when negative. A sentence that argues with a guide passage belongs in caveats, not the driver."""
    by_feature = {d["feature"]: d for d in drivers}
    problems = []
    for d in driver_explanations:
        if d.feature == "tier":
            continue
        text = d.explanation or ""
        if _ARGUES_WITH_GUIDE.search(text):
            problems.append(f"{d.feature}: a guide disagreement belongs in caveats, not the driver sentence")
        change = (by_feature.get(d.feature) or {}).get("odds_change_pct")
        if not change:
            continue
        if change > 0 and _DOWN_WORDS.search(text):
            problems.append(f"{d.feature}: says the odds go down, but odds_change_pct is {change}")
        if change < 0 and _UP_WORDS.search(text):
            problems.append(f"{d.feature}: says the odds go up, but odds_change_pct is {change}")
    return problems


_MD_LINK_URL = re.compile(r"\]\((https?://[^)\s]+)\)")


def _caveat_problems(caveats: str | None, passage_urls: set[str]) -> list[str]:
    """A caveat may link a guide section only to the url of a passage the model was given."""
    links = _MD_LINK_URL.findall(caveats or "")
    unknown = [u for u in links if u not in passage_urls]
    repeated = sorted({u for u in links if links.count(u) > 1})
    return [f"caveat links to a url not in the passages: {u}" for u in unknown] + [
        f"caveat repeats a link; write one sentence per guide section: {u}" for u in repeated
    ]


def _citation_problems(driver_explanations: list, passage_sources: dict[str, list[str]]) -> list[str]:
    """A driver's item may cite only a passage that the search for that driver returned. The tier item may
    cite any passage the explanation retrieved. Stops a citation that is about another driver, or about
    origination, from supporting a claim it does not bear on."""
    problems = []
    for d in driver_explanations:
        if d.feature == "tier":
            continue
        for cid in d.citation_ids:
            if f"driver:{d.feature}" not in passage_sources.get(cid, []):
                problems.append(f"{d.feature} cites {cid}, which is not guidance for that driver")
    return problems


def _log_retrieval(state: AgentState, searches: list[tuple[str, list[str] | None]], sent: list[dict]) -> None:
    """Dev aid, off unless LOANSIGHT_RETRIEVE_LOG names a file. Appends one JSON line per explanation: the
    passages each search returned, labelled "tier" or "driver:<feature>", and the passages sent to the model.
    Used to tell whether a citation came from the tier's search or a driver's."""
    path = os.environ.get("LOANSIGHT_RETRIEVE_LOG")
    if not path:
        return
    flag = state["flag"]
    line = {
        "loan_id": state.get("loan_id"),
        "tier": flag.get("tier"),
        "rank_in_tier": flag.get("rank_in_tier"),
        "searches": [{"source": source, "ids": ids} for source, ids in searches],
        "sent": [c["chunk_id"] for c in sent],
    }
    with open(path, "a") as f:
        f.write(json.dumps(line) + "\n")


def _warn(state: AgentState, msg: str) -> list[str]:
    return [*state.get("warnings", []), msg]


def _clarifications_in_a_row(history: list[dict]) -> int:
    """How many of the latest earlier turns were clarifying questions, without an answer in between."""
    n = 0
    for turn in reversed(history):
        if turn.get("status") != "needs_clarification":
            break
        n += 1
    return n


def _pct(x: float | None) -> str:
    return "n/a" if x is None else f"{100 * x:.1f}%"


class LoanSightAgents:
    def __init__(self, settings: Settings, llm: LLMClient, data: DataClient):
        self.s = settings
        self.llm = llm
        self.data = data
        # (data_version, live_release, served_releases, schema text)
        self._schema: tuple[str, str, list[str], str] | None = None
        self.graph = self._build()

    # ================================================================== public API
    async def ask(
        self,
        question: str,
        trace_id: str,
        release: str | None = None,
        confirmed: bool = False,
        history: list[dict] | None = None,
    ) -> AgentState:
        return await self.graph.ainvoke(
            {
                "entry": "ask",
                "question": question,
                "history": history or [],
                "release": release,
                "confirmed": confirmed,
                "trace_id": trace_id,
                "warnings": [],
            }
        )

    async def explain(self, trace_id: str, loan_id: str, release: str | None = None) -> AgentState:
        return await self.graph.ainvoke(
            {
                "entry": "explain",
                "loan_id": loan_id,
                "release": release,
                "trace_id": trace_id,
                "route": "explainer",
                "warnings": [],
            }
        )

    async def template_explanation(
        self, trace_id: str, loan_id: str, release: str | None, warning: str
    ) -> AgentState:
        """The template explanation alone, without the LLM: the answer for an ``/explain`` that ran out
        of time. A loan that can't be explained ends as in ``load_loan``."""
        state: AgentState = {
            "entry": "explain",
            "loan_id": loan_id,
            "release": release,
            "trace_id": trace_id,
            "route": "explainer",
            "warnings": [warning],
        }
        state |= await self.load_loan(state)
        if not state.get("flag"):
            return state
        return {**state, **self._template_explanation(state)}

    def mermaid(self) -> str:
        return self.graph.get_graph().draw_mermaid()

    # ================================================================== shared nodes
    async def guard_input(self, state: AgentState) -> AgentState:
        r = check_input(state["question"], self.s.max_question_chars)
        if not r.allowed:
            return {"next": END, "status": "refused", "route": "guardrail", "answer": r.message}
        return {"next": "route", "question": r.text}

    async def route(self, state: AgentState) -> AgentState:
        q = state["question"]
        if m := LOAN_ID_RE.search(q):  # names a loan: straight to the Risk Explainer, no router call
            return {"next": "load_loan", "route": "explainer", "loan_id": m.group(0)}
        try:
            d = await self.llm.complete_json(
                "llm-small",
                prompts.ROUTER_SYSTEM,
                prompts.router_user(q, state.get("history")),
                RouteDecision,
                agent=ROUTER,
                node="route",
                trace_id=state["trace_id"],
            )
        except LLMUnavailable as e:
            return {
                "next": "plan_sql",
                "route": "analyst",
                "warnings": _warn(state, f"router unavailable ({e}); treated as a data question"),
            }
        if d.route == "out_of_scope":
            return {
                "next": END,
                "route": "out_of_scope",
                "status": "refused",
                "answer": "I can answer questions about the LoanSight loan portfolio "
                "(the payment-trouble list, tiers, default rates, comparisons) and explain why a "
                "specific loan is listed, by its loan ID. "
                "That request is outside what I can help with.",
            }
        if d.confidence < self.s.router_min_confidence:
            state_w = _warn(state, f"low routing confidence ({d.confidence:.2f})")
        else:
            state_w = state.get("warnings", [])
        nxt = "plan_sql" if d.route == "analyst" else "load_loan"
        return {"next": nxt, "route": d.route, "warnings": state_w}

    # ================================================================== Portfolio Analyst
    def _serving_sha(self) -> str | None:
        """The SHA-256 in ``serving/current.json``: it changes when a new release is switched in."""
        try:
            return ServingPointer.model_validate_json(self.s.serving_pointer.read_text()).sha256
        except (OSError, ValueError):
            return None

    async def _schema_text(self) -> tuple[str, str, list[str], str]:
        sha = self._serving_sha()
        if self._schema is None or (sha is not None and sha != self._schema[0]):
            ov = await self.data.call("schema_overview")
            if not ov.get("ok"):
                raise RuntimeError(f"schema_overview failed: {ov.get('error_code')}: {ov.get('error')}")
            self._schema = (
                ov["data_version"],
                ov["live_release"],
                ov["served_releases"],
                prompts.schema_text(ov),
            )
        return self._schema

    async def plan_sql(self, state: AgentState) -> AgentState:
        data_version, live_release, served, schema = await self._schema_text()
        release = state.get("release") or live_release
        if release not in served:
            return {
                "next": END,
                "status": "answered",
                "answer": f"Release {release} is not served; served releases: {', '.join(served)}.",
            }
        can_ask = _clarifications_in_a_row(state.get("history") or []) < MAX_CLARIFICATIONS
        try:
            plan = await self.llm.complete_json(
                "llm-large",
                prompts.analyst_system(schema, release),
                prompts.analyst_user(
                    state["question"], state.get("sql_failures"), state.get("history"), can_ask=can_ask
                ),
                SQLPlan,
                agent=ANALYST,
                node="plan_sql",
                trace_id=state["trace_id"],
                cache_scope=data_version,
            )
        except LLMUnavailable as e:
            return {
                "next": END,
                "status": "fallback",
                "fallback_used": True,
                "answer": "The language model is unavailable right now, so I couldn't translate the question "
                "into a query. Please retry shortly or use the portfolio dashboard.",
                "warnings": _warn(state, str(e)),
            }
        if plan.clarifying_question and can_ask:  # too vague to query: ask, run nothing
            return {
                "next": END,
                "status": "needs_clarification",
                "fallback_used": False,
                "release": release,
                "data_version": data_version,
                "answer": plan.clarifying_question,
            }
        return {"next": "run_sql", "release": release, "sql_result": {"pending_sql": plan.sql}}

    async def run_sql(self, state: AgentState) -> AgentState:
        sql = state["sql_result"]["pending_sql"]
        res = await self.data.call(
            "run_sql", sql=sql, confirmed=state.get("confirmed", False), trace_id=state["trace_id"]
        )
        if res.get("data_version") and self._schema and res["data_version"] != self._schema[0]:
            self._schema = None  # snapshot refreshed: rebuild the schema prompt next time
        if res.get("ok"):
            return {"next": "narrate", "sql_result": res, "data_version": res.get("data_version")}
        if res.get("error_code") == "needs_confirmation":
            n = res.get("estimated_rows")
            about = f"about {n:,} rows" if n is not None else "an unknown number of rows"
            return {
                "next": END,
                "status": "needs_confirmation",
                "fallback_used": False,
                "sql_result": {"sql_executed": res.get("sql_executed") or sql},
                "estimated_rows": n,
                "data_version": res.get("data_version"),
                "answer": f"This query reads the full loan tables in S3 ({about}), which takes longer "
                "than the serving file. Send the same question again with the confirm token to run it.",
            }
        failures = [
            *state.get("sql_failures", []),
            {
                "sql": res.get("sql_executed") or sql,
                "error_code": res.get("error_code"),
                "error": res.get("error"),
            },
        ]
        if len(failures) < MAX_SQL_ATTEMPTS and res.get("error_code") not in (
            "mcp_unavailable",
            "tool_timeout",
        ):
            return {"next": "plan_sql", "sql_failures": failures}
        last = failures[-1]
        return {
            "next": END,
            "status": "error",
            "fallback_used": True,
            "sql_failures": failures,
            "sql_result": {"sql_executed": last["sql"]},
            "data_version": res.get("data_version"),
            "answer": f"I couldn't produce a valid query for this question after {len(failures)} attempts "
            f"(last error: {last['error_code']}: {last['error']}). The last SQL tried is shown "
            f"for manual review.",
        }

    async def narrate(self, state: AgentState) -> AgentState:
        r = state["sql_result"]
        rows = r["rows"][: self.s.sql_rows_to_llm]
        try:
            n = await self.llm.complete_json(
                "llm-large",
                prompts.NARRATE_SYSTEM,
                prompts.narrate_user(
                    state["question"],
                    r["sql_executed"],
                    r["columns"],
                    rows,
                    r["row_count"],
                    r["truncated"],
                    state.get("narrate_problems"),
                ),
                Narrative,
                agent=ANALYST,
                node="narrate",
                trace_id=state["trace_id"],
                cache_scope=r.get("data_version") or "",
            )
        except LLMUnavailable as e:
            return {
                "next": END,
                "status": "fallback",
                "fallback_used": True,
                "grounded": None,
                "confidence": None,
                "answer": "Query results are below; the summary is unavailable because the language model "
                "could not be reached.",
                "warnings": _warn(state, str(e)),
            }
        text = n.answer + (f" {n.caveats}" if n.caveats else "")
        return {"next": "check_narrative", "answer": text, "confidence": n.confidence}

    async def check_narrative(self, state: AgentState) -> AgentState:
        r = state["sql_result"]
        # The SQL counts as evidence: the narrator sees it, and its numbers (the release month, a DTI
        # threshold) say what was asked. Without it nearly every answer naming the release was rewritten.
        evidence = [
            r["rows"][: self.s.sql_rows_to_llm],
            state["question"],
            r["row_count"],
            r["sql_executed"],
            DOMAIN_FACTS,
        ]
        chk = check_output(state["answer"], evidence)
        if chk.ok:
            return {"next": END, "status": "answered", "grounded": True}
        if state.get("narrate_rewrites", 0) < MAX_REWRITES:
            return {
                "next": "narrate",
                "narrate_problems": chk.problems,
                "narrate_rewrites": state.get("narrate_rewrites", 0) + 1,
            }
        return {
            "next": END,
            "status": "fallback",
            "fallback_used": True,
            "grounded": False,
            "confidence": None,
            "answer": "Query results are below. The generated summary was withheld because it failed the "
            "grounding check.",
            "warnings": _warn(state, "; ".join(chk.problems)),
        }

    # ================================================================== Risk Explainer
    async def load_loan(self, state: AgentState) -> AgentState:
        """The loan's facts and why it is listed (MCP get_loan, from the serving file). No scoring here."""
        loan_id = state.get("loan_id")
        if not loan_id:
            return {
                "next": END,
                "status": "answered",
                "answer": "To explain a loan's risk I need its 12-digit loan ID, for example "
                "'explain loan 100000012345'.",
            }
        res = await self.data.call(
            "get_loan", loan_id=loan_id, release=state.get("release"), trace_id=state["trace_id"]
        )
        if not res.get("ok"):
            known = res.get("error_code") in ("not_found", "not_listed", "release_not_served")
            return {
                "next": END,
                "status": "answered" if known else "error",
                "lookup_error": res.get("error_code"),
                "answer": res.get("error", "loan lookup failed"),
            }
        loan, listing = res["loan"], res.get("listing") or {}
        flag = {
            "release": res["release"],
            "rank": listing.get("rank"),
            "tier": loan.get("tier"),
            "rank_in_tier": listing.get("rank_in_tier"),
            "order_source": listing.get("order_source"),
            "reason": listing.get("reason"),
            "tier_reason": _tier_reason(loan),
            "pd_calibrated": loan.get("pd_calibrated"),
            "drivers": [_with_note(d) for d in res["drivers"]],
        }
        code_text = res.get("code_text", {})
        facts = {k: (f"{code_text[k]} ({loan[k]})" if k in code_text else loan.get(k)) for k in LOAN_FACTS}
        return {
            "next": "retrieve",
            "release": res["release"],
            "loan": loan,
            "flag": flag,
            "facts": facts,
            "data_version": res.get("data_version"),
        }

    async def retrieve(self, state: AgentState) -> AgentState:
        drivers = state["flag"]["drivers"][:4]
        calls, sources = [], []
        if tier := TIER_TOPICS.get(state["flag"]["tier"]):
            topics, phrase = tier
            sources.append("tier")
            calls.append(
                self.data.call(
                    "search_guidance", query=phrase, k=3, topics=topics, trace_id=state["trace_id"]
                )
            )
        for d in drivers:
            spec = DRIVER_TOPICS.get(d["feature"])
            if not spec:
                continue
            topics, phrase = spec
            if isinstance(phrase, dict):
                phrase = phrase.get(str(d.get("value")))
            if phrase:
                sources.append(f"driver:{d['feature']}")
                calls.append(
                    self.data.call(
                        "search_guidance", query=phrase, k=2, topics=topics, trace_id=state["trace_id"]
                    )
                )
        if not calls:
            return {"next": "explain", "passages": []}
        results = await asyncio.gather(*calls)
        passages, seen, warnings = [], set(), state.get("warnings", [])
        found: dict[str, list[str]] = {}  # chunk_id -> the searches that returned it
        searches = []
        for source, r in zip(sources, results, strict=True):
            if not r.get("ok"):
                searches.append((source, None))
                warnings = [
                    *warnings,
                    f"guidance retrieval unavailable ({r.get('error_code')}); explanation has no citations",
                ]
                continue
            searches.append((source, [c["chunk_id"] for c in r["chunks"]]))
            for c in r["chunks"]:
                if not _passage_applies(c["chunk_id"], state.get("loan") or {}):
                    continue
                found.setdefault(c["chunk_id"], []).append(source)
                if c["chunk_id"] not in seen:
                    seen.add(c["chunk_id"])
                    passages.append(c)
        passages = [{**c, "for": found[c["chunk_id"]]} for c in passages[:6]]
        _log_retrieval(state, searches, passages)
        return {
            "next": "explain",
            "passages": passages,
            "passage_sources": {p["chunk_id"]: p["for"] for p in passages},
            "warnings": list(dict.fromkeys(warnings)),
        }

    async def explain_node(self, state: AgentState) -> AgentState:
        fl = state["flag"]
        try:
            ex = await self.llm.complete_json(
                "llm-large",
                prompts.EXPLAIN_SYSTEM,
                prompts.explain_user(
                    state["facts"],
                    fl,
                    fl["drivers"],
                    state.get("passages", []),
                    state.get("explain_problems"),
                ),
                RiskExplanation,
                agent=EXPLAINER,
                node="explain",
                trace_id=state["trace_id"],
                cache_scope=state.get("data_version") or "",
            )
        except LLMUnavailable as e:
            return {**self._template_explanation(state), "warnings": _warn(state, str(e))}
        return {"next": "check_explanation", "explanation": ex.model_dump()}

    async def check_explanation(self, state: AgentState) -> AgentState:
        ex = RiskExplanation.model_validate(state["explanation"])
        text = " ".join([ex.narrative, *(d.explanation for d in ex.driver_explanations), ex.caveats or ""])
        fl = state["flag"]
        passages = state.get("passages", [])
        evidence = [
            state["facts"],
            {k: fl.get(k) for k in prompts.FLAG_FIELDS},
            fl["drivers"],
            [p["text"] for p in passages],
            DOMAIN_FACTS,
        ]
        cited = [c for d in ex.driver_explanations for c in d.citation_ids]
        chk = check_output(text, evidence, {p["chunk_id"] for p in passages}, cited)
        problems = [
            *chk.problems,
            *_multi_sentence_problems(ex.driver_explanations),
            *_citation_problems(ex.driver_explanations, state.get("passage_sources", {})),
            *_direction_problems(ex.driver_explanations, fl["drivers"]),
            *_caveat_problems(ex.caveats, {p.get("url", "") for p in passages}),
        ]
        if not problems:
            return {
                "next": END,
                "status": "answered",
                "grounded": True,
                "template": False,
                "confidence": ex.confidence,
                "answer": ex.narrative,
            }
        if state.get("explain_rewrites", 0) < MAX_REWRITES:
            return {
                "next": "explain",
                "explain_problems": problems,
                "explain_rewrites": state.get("explain_rewrites", 0) + 1,
            }
        return {**self._template_explanation(state), "warnings": _warn(state, "; ".join(problems))}

    def _template_explanation(self, state: AgentState) -> AgentState:
        """Built only from the loan's facts in the serving file (proposal 5.5): the rule and tier, its place
        in the tier, and the stored probability and top 3 drivers in plain words when a model scored it.
        No narrative is generated, so ``grounded`` is null."""
        fl = state["flag"]
        order = "the model's probability" if fl["order_source"] == "model" else "the payment rules"
        narrative = (
            f"Loan {state['loan_id']} is on the payment-trouble list at release {fl['release']}, "
            f"tier {fl['tier']} of 4: {fl['tier_reason'] or fl['reason']}. It is number "
            f"{fl['rank_in_tier']} in its tier, which is ordered by {order}."
        )
        drivers = []
        if fl["pd_calibrated"] is not None:
            narrative += (
                f" Its estimated {OUTCOME_WINDOW_MONTHS}-month probability of default is "
                f"{_pct(fl['pd_calibrated'])}."
            )
            for i, d in enumerate(fl["drivers"][:3]):
                drivers.append(
                    {"feature": d["feature"], "explanation": _driver_sentence(i, d), "citation_ids": []}
                )
        return {
            "next": END,
            "status": "fallback",
            "fallback_used": True,
            "grounded": None,
            "template": True,
            "explanation": {
                "narrative": narrative,
                "driver_explanations": drivers,
                "caveats": "Template explanation: the narrative generator was unavailable or failed "
                "validation. " + BASELINE,
            },
            "answer": narrative,
        }

    # ================================================================== graph
    def _build(self):
        g = StateGraph(AgentState)
        nodes = {
            "guard_input": self.guard_input,
            "route": self.route,
            "plan_sql": self.plan_sql,
            "run_sql": self.run_sql,
            "narrate": self.narrate,
            "check_narrative": self.check_narrative,
            "load_loan": self.load_loan,
            "retrieve": self.retrieve,
            "explain": self.explain_node,
            "check_explanation": self.check_explanation,
        }
        for name, fn in nodes.items():
            g.add_node(name, fn)
        g.add_conditional_edges(
            START,
            lambda s: "load_loan" if s.get("entry") == "explain" else "guard_input",
            ["load_loan", "guard_input"],
        )
        routes: dict[str, list[str]] = {
            "guard_input": ["route", END],
            "route": ["plan_sql", "load_loan", END],
            "plan_sql": ["run_sql", END],
            "run_sql": ["narrate", "plan_sql", END],
            "narrate": ["check_narrative", END],
            "check_narrative": ["narrate", END],
            "load_loan": ["retrieve", END],
            "retrieve": ["explain"],
            "explain": ["check_explanation", END],
            "check_explanation": ["explain", END],
        }
        for src, targets in routes.items():
            g.add_conditional_edges(src, _next, targets)
        return g.compile()


def _next(state: AgentState) -> Any:
    return state.get("next", END)


def flag_explanation(state: AgentState) -> FlagExplanation:
    """The ``FlagExplanation`` of an explained loan: facts from the serving file, narrative from the LLM
    or the template. A release is identified by its data-as-of month, so ``data_as_of`` is the release."""
    fl, ex = state["flag"], state["explanation"]
    return FlagExplanation(
        loan_id=state["loan_id"],
        release=fl["release"],
        data_as_of=fl["release"],
        tier=fl["tier"],
        reason=fl["tier_reason"] or fl["reason"],
        order_source=fl["order_source"],
        pd_calibrated=fl["pd_calibrated"],
        top_drivers=[
            Driver(feature=d["feature"], label=d["label"], contribution=d["contribution"])
            for d in fl["drivers"][:3]
        ],
        narrative=ex["narrative"],
        driver_explanations=ex["driver_explanations"],
        caveats=ex.get("caveats"),
        template=state["template"],
    )


_FIRST_DRIVER = {
    "increases_risk": (
        "The largest push is {label}{place}, which raises the estimated probability of default."
    ),
    "decreases_risk": (
        "The largest offset is {label}{place}, which lowers the estimated probability of default."
    ),
}
_LATER_DRIVER = {
    "increases_risk": "{label}{place} also raises it.",
    "decreases_risk": "{label}{place} pulls it down.",
}


BASELINE = (
    "Each weight compares this loan with the average loan in the model's training data, so raises and "
    "lowers are relative to that average."
)


def _tier_reason(loan: dict) -> str | None:
    """The tier 1 reason in months, as the loan record has them. The stored text counts days as months x 30,
    so it reads "480 days late now" for a loan that is 16 months behind."""
    if loan.get("tier") != 1 or loan.get("months_delinquent_now") is None:
        return loan.get("tier_reason")
    m = int(loan["months_delinquent_now"])
    text = f"{m} month{'' if m == 1 else 's'} behind now (60 or more days late)"
    if loan.get("in_forbearance_now"):
        text += ", in forbearance now"
    return text


def _with_note(d: dict) -> dict:
    """The driver with a plain note where its value does not mean what its label says.

    The model's months_delinquent_now term is 1 only when a loan is exactly 60 days (2 months) late, so
    every other loan gets the same standardized value from it, whatever its delinquency."""
    if d["feature"] != "months_delinquent_now" or d.get("value") is None:
        return d
    if int(d["value"]) == 2:
        note = "This is the 60-day point the model measures, so the weight applies."
    else:
        note = (
            f"The model only separates loans exactly 60 days late from the rest, so {int(d['value'])} months "
            "behind carries the same weight as any other loan not at that point; the weight does not grow "
            "with how far behind the loan is."
        )
    return {**d, "note": note}


_POSITION_WORDS = {"below_typical": "below", "above_typical": "above", "within_typical": "within"}


def _odds_phrase(pct: int) -> str:
    """The change in the odds of default, in words and a whole percent, from the code's own number."""
    if abs(pct) < 1:
        return "leaves the odds of default about unchanged against a loan at the model's average"
    verb = "raises" if pct > 0 else "reduces"
    return f"{verb} the odds of default by {abs(pct)}% against a loan at the model's average"


def _place(d: dict) -> str:
    """The driver's value against the typical range of the list, and the change its weight makes to the
    odds of default, in a parenthesis after the label. The typical range is left out when the list has no
    typical value for the feature."""
    parts = []
    typical, where = d.get("typical"), _POSITION_WORDS.get(d.get("position") or "")
    if typical and where:
        feature = d["feature"]
        parts.append(
            f"{where} the typical range of loans on the list: median {display(feature, typical['median'])}, "
            f"middle half {display(feature, typical['p25'])} to {display(feature, typical['p75'])}"
        )
    if d.get("odds_change_pct") is not None:
        parts.append(_odds_phrase(d["odds_change_pct"]))
    return f" ({'; '.join(parts)})" if parts else ""


def _driver_sentence(rank: int, d: dict) -> str:
    """One sentence per driver, worded by its rank and direction so the list does not repeat itself."""
    table = _FIRST_DRIVER if rank == 0 else _LATER_DRIVER
    sentence = table[d["direction"]].format(label=d["label"], place=_place(d))
    return f"{sentence} {d['note']}" if d.get("note") else sentence


EXCERPT_MAX = 400
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
_REPEATED_LABEL = re.compile(r"\b([A-Za-z0-9][^.!?;]{4,120}?)\s+\1(?=\s|[.,;]|$)")


def citation_excerpt(text: str | None, section_id: str, used: set[str] | None = None) -> str | None:
    """Up to two complete sentences of a passage, in the guide's words. Never cut mid-sentence: if the
    next sentence would go over EXCERPT_MAX, the excerpt stops before it. A passage text starts with its
    section id and title ("B3-5.3-02 Payment History - Payment History: The ..."), which is dropped; a
    chunk that starts mid-sentence loses its first fragment; a sentence already in ``used`` (shown for
    another citation in the same answer) is skipped; repeated link labels are collapsed."""
    body = (text or "").strip()
    if body.startswith(section_id) and ": " in body:
        body = body.split(": ", 1)[1]
    if body[:1].islower() and ". " in body:
        body = body.split(". ", 1)[1]
    body = _REPEATED_LABEL.sub(r"\1", body)
    skip = used or set()
    sentences = [
        x.strip() for x in _SENTENCE_END.split(body) if x.strip()[-1:] in ".!?" and x.strip() not in skip
    ]
    out: list[str] = []
    for sentence in sentences[:2]:
        candidate = " ".join([*out, sentence])
        if len(candidate) > EXCERPT_MAX:
            break
        out.append(sentence)
    return " ".join(out) or None


def citations(state: AgentState) -> list[Citation]:
    """The retrieved passages the explanation cites, in retrieval order."""
    cited = {c for d in state["explanation"]["driver_explanations"] for c in d.get("citation_ids", [])}
    shown: set[str] = set()  # sentences already shown in this answer, so two citations do not repeat one
    out = []
    for p in state.get("passages", []):
        if p["chunk_id"] not in cited:
            continue
        excerpt = citation_excerpt(p.get("text"), p["section_id"], shown)
        if excerpt:
            shown.update(_SENTENCE_END.split(excerpt))
        out.append(
            Citation(
                chunk_id=p["chunk_id"],
                doc=p["doc"],
                section_id=p["section_id"],
                title=p["title"],
                url=p["url"],
                page=p.get("page"),
                excerpt=excerpt,
            )
        )
    return out
