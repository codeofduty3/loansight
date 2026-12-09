"""LoanSight agent graph (LangGraph): router, Portfolio Analyst, Risk Explainer.

    START ─┬─(entry=ask)──► guard_input ──► route ─┬─► plan_sql ◄──┐ (≤3 attempts, error fed back)
           │                    │ blocked          │       │       │
           │                    ▼                  │   run_sql ────┘
           │                   END                 │       │ ok
           │                                       │   narrate ◄──┐ (1 rewrite with problems)
           │                                       │       │      │
           │                                       │ check_narrative ─► END (answer | table-only fallback)
           │                                       │
           │                                       └─► resolve_profile ─► (clarify ► END)
           └─(entry=explain)──────────────────────────────────┐ │
                                                    score ◄───┘─┘ (MCP score_loan | get_loan)
                                                      │
                                                  retrieve  (MCP search_guidance, per-driver topics)
                                                      │
                                                   explain ◄──┐ (1 rewrite with problems)
                                                      │       │
                                              check_explanation ─► END (answer | template fallback)

The LLM proposes at four nodes (route, plan_sql, narrate/explain, resolve_profile). Everything else
is deterministic: SQL validation and execution (MCP server), scoring (model), retrieval (index),
grounding / citation / decision-language checks (guardrails). Every failure has a defined fallback.
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any, Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from pydantic import ValidationError

from loansight_ai.agents import prompts
from loansight_ai.agents.data_client import DataClient
from loansight_ai.config import Settings
from loansight_ai.contracts import LABEL_WINDOW_MONTHS
from loansight_ai.guardrails.input_guard import check_input
from loansight_ai.guardrails.output_guard import check_output
from loansight_ai.llm.gateway import LLMClient, LLMUnavailable
from loansight_ai.schemas import (
    LoanProfile,
    Narrative,
    ProfileDraft,
    RiskExplanation,
    RouteDecision,
    SQLPlan,
)

log = logging.getLogger(__name__)

MAX_SQL_ATTEMPTS = 3
MAX_REWRITES = 1
# Facts the prompts state (default definition); the narrator may repeat them, so they count as evidence.
DOMAIN_FACTS = f"{LABEL_WINDOW_MONTHS}-month default window; 90+ days delinquent"
LOAN_ID_RE = re.compile(r"\b\d{12}\b")
REQUIRED_PROFILE = ["credit_score", "orig_ltv", "dti", "orig_interest_rate", "orig_upb", "loan_purpose"]
EXPLAIN_CUES = re.compile(
    r"\b(why|explain|score|scored|how risky|risk of|riskiness|what drives)\b", re.IGNORECASE
)
PROFILE_CUES = [
    re.compile(r"\b(credit score|fico)\D{0,12}\d{3}\b|\b\d{3}\s*(credit score|fico)\b", re.IGNORECASE),
    re.compile(r"\b\d{1,3}(\.\d+)?\s*%?\s*(ltv|loan[- ]to[- ]value)\b|\bltv\D{0,8}\d{1,3}", re.IGNORECASE),
    re.compile(r"\b\d{1,2}(\.\d+)?\s*%?\s*(dti|debt[- ]to[- ]income)\b|\bdti\D{0,8}\d{1,2}", re.IGNORECASE),
    re.compile(
        r"\b\d(\.\d+)?\s*%\s*(rate|interest)\b|\b(rate|interest rate)\D{0,8}\d(\.\d+)?\s*%", re.IGNORECASE
    ),
]

# Driver -> (retrieval topics, query phrase). Value-specific phrases for categorical drivers.
DRIVER_TOPICS: dict[str, tuple[list[str], str | dict[str, str]]] = {
    "credit_score": (["credit_score"], "minimum credit score requirements"),
    "dti": (["dti"], "maximum debt-to-income ratio requirements"),
    "orig_ltv": (
        ["ltv", "mortgage_insurance"],
        "maximum loan-to-value ratio and mortgage insurance above 80% LTV",
    ),
    "mi_pct": (["mortgage_insurance"], "mortgage insurance coverage requirements"),
    "loan_purpose": (
        ["cash_out", "loan_purpose"],
        {"C": "cash-out refinance eligibility requirements", "R": "limited cash-out refinance requirements"},
    ),
    "occupancy_status": (
        ["occupancy"],
        {"I": "investment property occupancy requirements", "S": "second home occupancy requirements"},
    ),
    "property_type": (["property_type"], {"MH": "manufactured housing loan eligibility"}),
    "special_eligibility_program": (["special_program"], {"H": "HomeReady mortgage eligibility"}),
    "first_time_homebuyer": (["first_time_homebuyer"], {"Y": "first-time homebuyer requirements"}),
}


class AgentState(TypedDict, total=False):
    trace_id: str
    entry: Literal["ask", "explain"]
    question: str
    next: str
    status: str
    route: str
    answer: str
    warnings: list[str]
    fallback_used: bool
    grounded: bool | None
    # analyst
    sql_failures: list[dict]
    sql_result: dict
    data_version: str
    narrate_problems: list[str]
    narrate_rewrites: int
    # explainer
    profile: dict | None
    loan_id: str | None
    loan: dict | None
    score: dict | None
    passages: list[dict]
    explanation: dict | None
    explain_problems: list[str]
    explain_rewrites: int


def _warn(state: AgentState, msg: str) -> list[str]:
    return [*state.get("warnings", []), msg]


def _pct(x: float | None) -> str:
    return "n/a" if x is None else f"{100 * x:.1f}%"


class LoanSightAgents:
    def __init__(self, settings: Settings, llm: LLMClient, data: DataClient):
        self.s = settings
        self.llm = llm
        self.data = data
        self._schema: tuple[str, str] | None = None  # (data_version, schema text)
        self.graph = self._build()

    # ================================================================== public API
    async def ask(self, question: str, trace_id: str) -> AgentState:
        return await self.graph.ainvoke(
            {"entry": "ask", "question": question, "trace_id": trace_id, "warnings": []}
        )

    async def explain(
        self, trace_id: str, profile: dict | None = None, loan_id: str | None = None
    ) -> AgentState:
        return await self.graph.ainvoke(
            {
                "entry": "explain",
                "profile": profile,
                "loan_id": loan_id,
                "trace_id": trace_id,
                "route": "explainer",
                "warnings": [],
            }
        )

    def mermaid(self) -> str:
        return self.graph.get_graph().draw_mermaid()

    # ================================================================== shared nodes
    async def guard_input(self, state: AgentState) -> AgentState:
        r = check_input(state["question"], self.s.max_question_chars)
        if not r.allowed:
            return {"next": END, "status": "refused", "route": f"guardrail:{r.category}", "answer": r.message}
        return {"next": "route", "question": r.text}

    async def route(self, state: AgentState) -> AgentState:
        q = state["question"]
        if LOAN_ID_RE.search(q):
            return {"next": "resolve_profile", "route": "explainer"}
        if EXPLAIN_CUES.search(q) and sum(bool(rx.search(q)) for rx in PROFILE_CUES) >= 2:
            return {"next": "resolve_profile", "route": "explainer"}
        try:
            d = await self.llm.complete_json(
                "small", prompts.ROUTER_SYSTEM, q, RouteDecision, node="route", trace_id=state["trace_id"]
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
                "answer": "I can answer questions about the LoanSight loan portfolio (default rates, risk "
                "deciles, drivers, comparisons) and explain the risk of a specific loan profile. "
                "That request is outside what I can help with.",
            }
        if d.confidence < self.s.router_min_confidence:
            state_w = _warn(state, f"low routing confidence ({d.confidence:.2f})")
        else:
            state_w = state.get("warnings", [])
        nxt = "plan_sql" if d.route == "analyst" else "resolve_profile"
        return {"next": nxt, "route": d.route, "warnings": state_w}

    # ================================================================== Portfolio Analyst
    async def _schema_text(self) -> tuple[str, str]:
        if self._schema is None:
            ov = await self.data.call("schema_overview")
            self._schema = (ov["data_version"], prompts.schema_text(ov))
        return self._schema

    async def plan_sql(self, state: AgentState) -> AgentState:
        data_version, schema = await self._schema_text()
        try:
            plan = await self.llm.complete_json(
                "large",
                prompts.analyst_system(schema),
                prompts.analyst_user(state["question"], state.get("sql_failures")),
                SQLPlan,
                node="plan_sql",
                trace_id=state["trace_id"],
                cache_scope=data_version,
                max_tokens=2000,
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
        return {"next": "run_sql", "sql_result": {"pending_sql": plan.sql}}

    async def run_sql(self, state: AgentState) -> AgentState:
        sql = state["sql_result"]["pending_sql"]
        res = await self.data.call("run_sql", sql=sql, trace_id=state["trace_id"])
        if res.get("data_version") and self._schema and res["data_version"] != self._schema[0]:
            self._schema = None  # snapshot refreshed: rebuild the schema prompt next time
        if res.get("ok"):
            return {"next": "narrate", "sql_result": res, "data_version": res.get("data_version")}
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
            "status": "fallback",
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
                "large",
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
                "answer": "Query results are below; the summary is unavailable because the language model "
                "could not be reached.",
                "warnings": _warn(state, str(e)),
            }
        text = n.answer + (f" {n.caveats}" if n.caveats else "")
        return {"next": "check_narrative", "answer": text}

    async def check_narrative(self, state: AgentState) -> AgentState:
        r = state["sql_result"]
        evidence = [r["rows"][: self.s.sql_rows_to_llm], state["question"], r["row_count"], DOMAIN_FACTS]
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
            "answer": "Query results are below. The generated summary was withheld because it failed the "
            "grounding check.",
            "warnings": _warn(state, "; ".join(chk.problems)),
        }

    # ================================================================== Risk Explainer
    async def resolve_profile(self, state: AgentState) -> AgentState:
        q = state["question"]
        if m := LOAN_ID_RE.search(q):
            return {"next": "score", "loan_id": m.group(0)}
        try:
            draft = await self.llm.complete_json(
                "large",
                prompts.EXTRACT_SYSTEM,
                q,
                ProfileDraft,
                node="resolve_profile",
                trace_id=state["trace_id"],
            )
        except LLMUnavailable as e:
            return {
                "next": END,
                "status": "fallback",
                "fallback_used": True,
                "answer": "I couldn't read the loan details from your message (language model unavailable). "
                "Use the What-if scorer, or POST /explain with a structured profile.",
                "warnings": _warn(state, str(e)),
            }
        if draft.loan_id and LOAN_ID_RE.fullmatch(draft.loan_id):
            return {"next": "score", "loan_id": draft.loan_id}
        profile = {k: v for k, v in draft.model_dump().items() if v is not None and k != "loan_id"}
        missing = [f for f in REQUIRED_PROFILE if f not in profile]
        if missing:
            return {
                "next": END,
                "status": "clarify",
                "answer": "To score a loan profile I need: "
                + ", ".join(missing).replace("orig_", "")
                + ". For example: 'credit score 640, LTV 95%, DTI 45%, rate 6.5%, $300k cash-out "
                "refinance'.",
            }
        try:
            LoanProfile.model_validate(profile)
        except ValidationError as e:
            errs = "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()[:4])
            return {
                "next": END,
                "status": "clarify",
                "answer": f"Some loan details are out of range: {errs}.",
            }
        return {"next": "score", "profile": profile}

    async def score(self, state: AgentState) -> AgentState:
        tid = state["trace_id"]
        if state.get("loan_id"):
            res = await self.data.call("get_loan", loan_id=state["loan_id"], trace_id=tid)
            if not res.get("ok"):
                return {
                    "next": END,
                    "status": "clarify" if res.get("error_code") == "not_found" else "error",
                    "answer": res.get("error", "loan lookup failed"),
                }
            loan = res["loan"]
            score = {
                "pd_calibrated": loan["pd_calibrated"],
                "risk_decile": loan["risk_decile"],
                "reference_base_rate": res["reference_base_rate"],
                "model_version": loan["model_version"],
                "drivers": res["drivers"],
            }
            profile = {
                k: loan.get(k)
                for k in (
                    "credit_score",
                    "orig_ltv",
                    "dti",
                    "orig_interest_rate",
                    "orig_upb",
                    "loan_purpose",
                    "occupancy_status",
                    "property_type",
                    "property_state",
                    "acquisition_quarter",
                )
            }
            return {"next": "retrieve", "loan": loan, "score": score, "profile": profile}
        res = await self.data.call("score_loan", profile=state["profile"], trace_id=tid)
        if not res.get("ok"):
            return {
                "next": END,
                "status": "clarify" if res.get("error_code") == "invalid_profile" else "error",
                "answer": f"I couldn't score that profile: {res.get('error')}",
            }
        score = {k: v for k, v in res.items() if k != "ok"}
        return {"next": "retrieve", "score": score}

    async def retrieve(self, state: AgentState) -> AgentState:
        drivers = state["score"]["drivers"][:4]
        calls = []
        for d in drivers:
            spec = DRIVER_TOPICS.get(d["feature"])
            if not spec:
                continue
            topics, phrase = spec
            if isinstance(phrase, dict):
                phrase = phrase.get(str(d.get("value")))
            if phrase:
                calls.append(
                    self.data.call(
                        "search_guidance", query=phrase, k=2, topics=topics, trace_id=state["trace_id"]
                    )
                )
        if not calls:
            return {"next": "explain", "passages": []}
        results = await asyncio.gather(*calls)
        passages, seen, warnings = [], set(), state.get("warnings", [])
        for r in results:
            if not r.get("ok"):
                warnings = [
                    *warnings,
                    f"guidance retrieval unavailable ({r.get('error_code')}); explanation has no citations",
                ]
                continue
            for c in r["chunks"]:
                if c["chunk_id"] not in seen:
                    seen.add(c["chunk_id"])
                    passages.append(c)
        return {"next": "explain", "passages": passages[:6], "warnings": list(dict.fromkeys(warnings))}

    async def explain_node(self, state: AgentState) -> AgentState:
        sc = state["score"]
        try:
            ex = await self.llm.complete_json(
                "large",
                prompts.EXPLAIN_SYSTEM,
                prompts.explain_user(
                    state["profile"],
                    sc,
                    sc["drivers"],
                    state.get("passages", []),
                    state.get("explain_problems"),
                ),
                RiskExplanation,
                node="explain",
                trace_id=state["trace_id"],
                max_tokens=2500,
            )
        except LLMUnavailable as e:
            return {**self._template_explanation(state), "warnings": _warn(state, str(e))}
        return {"next": "check_explanation", "explanation": ex.model_dump()}

    async def check_explanation(self, state: AgentState) -> AgentState:
        ex = RiskExplanation.model_validate(state["explanation"])
        text = " ".join([ex.summary, *(d.explanation for d in ex.drivers), ex.caveats or ""])
        sc = state["score"]
        passages = state.get("passages", [])
        evidence = [
            state["profile"],
            {k: sc.get(k) for k in ("pd_calibrated", "risk_decile", "reference_base_rate")},
            sc["drivers"],
            [p["text"] for p in passages],
            DOMAIN_FACTS,
        ]
        cited = [c for d in ex.drivers for c in d.citation_ids]
        chk = check_output(text, evidence, {p["chunk_id"] for p in passages}, cited)
        if chk.ok:
            return {"next": END, "status": "answered", "grounded": True, "answer": ex.summary}
        if state.get("explain_rewrites", 0) < MAX_REWRITES:
            return {
                "next": "explain",
                "explain_problems": chk.problems,
                "explain_rewrites": state.get("explain_rewrites", 0) + 1,
            }
        return {**self._template_explanation(state), "warnings": _warn(state, "; ".join(chk.problems))}

    def _template_explanation(self, state: AgentState) -> AgentState:
        """Deterministic explanation built only from model outputs (grounded by construction)."""
        sc = state["score"]
        drivers = []
        for d in sc["drivers"][:3]:
            ref = d.get("reference")
            ref_txt = f" (typical {ref:g})" if isinstance(ref, (int, float)) else ""
            verb = "raises" if d["direction"] == "increases_risk" else "lowers"
            drivers.append(
                {
                    "feature": d["feature"],
                    "citation_ids": [],
                    "explanation": f"{d['label'].capitalize()} of {d['value']}{ref_txt} {verb} the "
                    f"estimated risk.",
                }
            )
        summary = (
            f"Estimated 36-month default probability is {_pct(sc['pd_calibrated'])} (risk decile "
            f"{sc['risk_decile']} of 10; reference default rate {_pct(sc['reference_base_rate'])})."
        )
        ex = RiskExplanation(
            summary=summary,
            drivers=drivers,
            confidence="low",
            caveats="Template explanation: the narrative generator was unavailable or failed validation.",
        )
        return {
            "next": END,
            "status": "fallback",
            "fallback_used": True,
            "grounded": True,
            "explanation": ex.model_dump(),
            "answer": summary,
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
            "resolve_profile": self.resolve_profile,
            "score": self.score,
            "retrieve": self.retrieve,
            "explain": self.explain_node,
            "check_explanation": self.check_explanation,
        }
        for name, fn in nodes.items():
            g.add_node(name, fn)
        g.add_conditional_edges(
            START,
            lambda s: "score" if s.get("entry") == "explain" else "guard_input",
            ["score", "guard_input"],
        )
        routes: dict[str, list[str]] = {
            "guard_input": ["route", END],
            "route": ["plan_sql", "resolve_profile", END],
            "plan_sql": ["run_sql", END],
            "run_sql": ["narrate", "plan_sql", END],
            "narrate": ["check_narrative", END],
            "check_narrative": ["narrate", END],
            "resolve_profile": ["score", END],
            "score": ["retrieve", END],
            "retrieve": ["explain"],
            "explain": ["check_explanation", END],
            "check_explanation": ["explain", END],
        }
        for src, targets in routes.items():
            g.add_conditional_edges(src, _next, targets)
        return g.compile()


def _next(state: AgentState) -> Any:
    return state.get("next", END)
