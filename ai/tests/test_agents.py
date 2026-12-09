"""Agent graph tests: every route and every fallback, with a scripted LLM and the real data service."""

from __future__ import annotations

import json

import pytest

from loansight_ai.agents.data_client import LocalDataClient
from loansight_ai.agents.graph import LoanSightAgents
from loansight_ai.llm.gateway import LLMUnavailable
from loansight_ai.mcp_server.service import DataService
from loansight_ai.schemas import RouteDecision, SQLPlan
from tests.fakes import FakeLLM, HashEmbedder, build_environment, first_row_answer

ANALYST = RouteDecision(route="analyst", confidence=0.95, reason="data question")
GOOD_SQL = SQLPlan(
    sql="SELECT acquisition_quarter, round(sum(defaults)/sum(conditional_loans), 4) AS default_rate "
    "FROM vintage_summary GROUP BY 1 ORDER BY 1",
    rationale="rates by quarter",
)
PROFILE = {
    "credit_score": 640,
    "orig_ltv": 95,
    "dti": 45,
    "orig_interest_rate": 5.1,
    "orig_upb": 300000,
    "loan_purpose": "C",
}


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    settings = build_environment(tmp_path_factory.mktemp("env"))
    service = DataService(settings, embedder=HashEmbedder())
    return settings, service


def agents(env, scripts):
    settings, service = env
    llm = FakeLLM(scripts)
    return LoanSightAgents(settings, llm, LocalDataClient(service)), llm


# ------------------------------------------------------------------------------ analyst
async def test_analyst_happy_path(env):
    a, llm = agents(env, {"route": [ANALYST], "plan_sql": [GOOD_SQL], "narrate": [first_row_answer]})
    s = await a.ask("What is the default rate by quarter?", "t-1")
    assert s["status"] == "answered"
    assert s["grounded"] is True
    assert s["route"] == "analyst"
    assert s["sql_result"]["columns"] == ["acquisition_quarter", "default_rate"]
    assert s["sql_result"]["row_count"] == 2
    assert "vintage_summary" in llm.calls["plan_sql"][0]["system"]  # schema came from MCP schema_overview


async def test_sql_error_is_fed_back_and_retried(env):
    bad = SQLPlan(sql="SELECT no_such_column FROM loan_features")
    a, llm = agents(env, {"route": [ANALYST], "plan_sql": [bad, GOOD_SQL], "narrate": [first_row_answer]})
    s = await a.ask("default rate by quarter", "t-2")
    assert s["status"] == "answered"
    assert len(llm.calls["plan_sql"]) == 2
    assert "no_such_column" in llm.calls["plan_sql"][1]["user"]
    assert "execution_error" in llm.calls["plan_sql"][1]["user"]


async def test_malicious_sql_from_llm_never_runs(env):
    _settings, service = env
    evil = SQLPlan(sql="DROP TABLE loan_features")
    a, _ = agents(env, {"route": [ANALYST], "plan_sql": [evil]})
    s = await a.ask("count loans", "t-3")
    assert s["status"] == "fallback"
    assert len(s["sql_failures"]) == 3
    assert all(f["error_code"] == "not_select" for f in s["sql_failures"])
    assert service.run_sql("SELECT count(*) FROM loan_features")["rows"][0][0] == 6000  # table intact


async def test_ungrounded_narrative_falls_back_to_table(env):
    liar = {"answer": "The default rate was 12.34% across 98,765 loans."}
    a, llm = agents(env, {"route": [ANALYST], "plan_sql": [GOOD_SQL], "narrate": [liar]})
    s = await a.ask("default rate by quarter", "t-4")
    assert s["status"] == "fallback"
    assert s["grounded"] is False
    assert s["sql_result"]["rows"]  # the data is still returned
    assert len(llm.calls["narrate"]) == 2  # one rewrite attempt with the problems listed
    assert "12.34%" in llm.calls["narrate"][1]["user"]


async def test_guardrail_blocks_before_any_llm_call(env):
    a, llm = agents(env, {})
    s = await a.ask("What is the default rate by race?", "t-5")
    assert s["status"] == "refused"
    assert s["route"] == "guardrail:protected_attribute"
    assert not llm.calls


async def test_out_of_scope_refused(env):
    a, _ = agents(env, {"route": [RouteDecision(route="out_of_scope", confidence=0.9, reason="chat")]})
    s = await a.ask("Write me a poem about the ocean", "t-6")
    assert s["status"] == "refused"
    assert s["route"] == "out_of_scope"


async def test_llm_outage_degrades_gracefully(env):
    a, _ = agents(env, {"route": [LLMUnavailable("down")], "plan_sql": [LLMUnavailable("down")]})
    s = await a.ask("default rate by quarter", "t-7")
    assert s["status"] == "fallback"
    assert s["fallback_used"]
    assert any("router unavailable" in w for w in s["warnings"])


# ------------------------------------------------------------------------------ explainer
def citing_explanation(system: str, user: str) -> dict:
    p = json.loads(user.split("\n\nYour previous")[0])
    d0 = p["drivers"][0]
    cite = [p["passages"][0]["id"]] if p["passages"] else []
    return {
        "summary": f"Estimated default probability is {100 * p['score']['pd_calibrated']:.1f}%, "
        f"risk decile {p['score']['risk_decile']}.",
        "drivers": [
            {
                "feature": d0["feature"],
                "explanation": f"{d0['label']} of {d0['value']} drives the score.",
                "citation_ids": cite,
            }
        ],
        "confidence": "high",
    }


async def test_explain_profile_with_citations(env):
    a, _llm = agents(env, {"explain": [citing_explanation]})
    s = await a.explain("t-8", profile=PROFILE)
    assert s["status"] == "answered"
    assert s["grounded"] is True
    assert s["score"]["risk_decile"] >= 8  # a 640 / 95 LTV / 45 DTI cash-out is high risk
    assert s["passages"], "retrieval should return guidance for the drivers"
    ids = {p["chunk_id"] for p in s["passages"]}
    assert all(c in ids for d in s["explanation"]["drivers"] for c in d["citation_ids"])


async def test_invented_citation_falls_back_to_template(env):
    bad = {
        "summary": "Risk is elevated.",
        "drivers": [{"feature": "dti", "explanation": "High DTI.", "citation_ids": ["Z9-9-99#1"]}],
    }
    a, _ = agents(env, {"explain": [bad]})
    s = await a.explain("t-9", profile=PROFILE)
    assert s["status"] == "fallback"
    assert s["grounded"] is True
    assert s["explanation"]["confidence"] == "low"
    assert "%" in s["answer"]


async def test_ask_routes_profile_question_to_explainer_by_rule(env):
    from loansight_ai.schemas import ProfileDraft

    a, llm = agents(env, {"resolve_profile": [ProfileDraft(**PROFILE)], "explain": [citing_explanation]})
    s = await a.ask(
        "Why is a credit score 640, 95% LTV, DTI 45, 5.1% rate, $300k cash-out loan risky?", "t-10"
    )
    assert s["route"] == "explainer"
    assert s["status"] == "answered"
    assert "route" not in llm.calls  # decided by deterministic rule, no router tokens spent


async def test_missing_profile_fields_ask_for_clarification(env):
    from loansight_ai.schemas import ProfileDraft

    a, _ = agents(
        env,
        {
            "route": [RouteDecision(route="explainer", confidence=0.9, reason="score")],
            "resolve_profile": [ProfileDraft(credit_score=700)],
        },
    )
    s = await a.ask("How risky is a loan with a 700 credit score?", "t-11")
    assert s["status"] == "clarify"
    assert "ltv" in s["answer"]


async def test_explain_by_loan_id(env):
    _settings, service = env
    loan_id = service.run_sql("SELECT loan_id FROM loan_scores ORDER BY pd_calibrated DESC LIMIT 1")["rows"][
        0
    ][0]
    a, _ = agents(env, {"explain": [citing_explanation]})
    s = await a.ask(f"Explain loan {loan_id}", "t-12")
    assert s["route"] == "explainer"
    assert s["loan"]["loan_id"] == loan_id
    assert s["status"] == "answered"


def test_graph_diagram_exports(env):
    a, _ = agents(env, {})
    m = a.mermaid()
    for node in ("guard_input", "plan_sql", "run_sql", "check_narrative", "retrieve", "check_explanation"):
        assert node in m
