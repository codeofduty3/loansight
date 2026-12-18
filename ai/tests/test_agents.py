"""Agent graph tests: every route and every fallback, with a scripted LLM and the real data service."""

from __future__ import annotations

import json
import re

import pytest

from loansight_ai.agents import prompts
from loansight_ai.agents.data_client import LocalDataClient
from loansight_ai.agents.graph import (
    LoanSightAgents,
    _caveat_problems,
    _citation_problems,
    _direction_problems,
    _passage_applies,
    citation_excerpt,
    citations,
    flag_explanation,
)
from loansight_ai.llm.gateway import LLMUnavailable
from loansight_ai.mcp_server.service import DataService
from loansight_ai.schemas import RiskExplanation, RouteDecision, SQLPlan
from loansight_common.schemas import SERVING_TABLES
from tests.fakes import FakeLLM, HashEmbedder, build_environment, first_row_answer
from tests.serving_fake import LIVE, MODEL_1, RELEASES, TROUBLE_1, TROUBLE_2, UNLISTED

ANALYST = RouteDecision(route="analyst", confidence=0.95, reason="data question")
GOOD_SQL = SQLPlan(
    sql="SELECT property_state, sum(active_loans) AS active_loans FROM portfolio_summary "
    f"WHERE release_month = DATE '{LIVE}-01' GROUP BY 1 ORDER BY 1",
    rationale="active loans by state at the live release",
)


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
    s = await a.ask("How many active loans are there by state?", "t-1")
    assert s["status"] == "answered"
    assert s["grounded"] is True
    assert s["route"] == "analyst"
    assert s["sql_result"]["columns"] == ["property_state", "active_loans"]
    assert s["sql_result"]["rows"] == [["CA", 1200], ["TX", 800]]
    system = llm.calls["plan_sql"][0]["system"]
    assert "TABLE portfolio_summary" in system  # schema came from MCP schema_overview
    assert f"Live release: {LIVE}" in system
    assert f"DATE '{LIVE}-01'" in system
    assert s["release"] == LIVE


async def test_analyst_uses_the_requested_release(env):
    a, llm = agents(env, {"route": [ANALYST], "plan_sql": [GOOD_SQL], "narrate": [first_row_answer]})
    s = await a.ask("How many active loans are there by state?", "t-1r", release=RELEASES[0])
    assert s["release"] == RELEASES[0]
    assert f"release_month = DATE '{RELEASES[0]}-01'" in llm.calls["plan_sql"][0]["system"]


async def test_release_not_served(env):
    a, llm = agents(env, {"route": [ANALYST], "plan_sql": [GOOD_SQL]})
    s = await a.ask("How many active loans are there by state?", "t-1s", release="2019-03")
    assert s["status"] == "answered"
    assert s.get("grounded") is None
    assert "not served" in s["answer"]
    assert "plan_sql" not in llm.calls


def test_analyst_prompt_names_only_tables_from_common():
    text = prompts.analyst_system("", LIVE)
    named = set(re.findall(r"\b(?:FROM|JOIN)\s+(\w+)", text))
    assert named
    assert named <= set(SERVING_TABLES)


def test_analyst_prompt_puts_the_release_last():
    """Everything before the release is the same for every release, so the provider can cache it."""
    a, b = prompts.analyst_system("SCHEMA", "2026-06"), prompts.analyst_system("SCHEMA", "2026-03")
    prefix = a[: a.index("RELEASE\n")]
    assert b.startswith(prefix)
    assert "SCHEMA" in prefix
    assert "EXAMPLES" in prefix
    assert b.endswith("release_month = DATE '2026-03-01'.")


def test_router_keeps_review_queue_out_of_scope():
    assert "review queue" in prompts.ROUTER_SYSTEM


def test_router_sends_a_loan_question_without_an_id_to_the_explainer():
    assert "gives no loan ID: the assistant then asks for the ID" in prompts.ROUTER_SYSTEM


def test_router_refuses_stand_ins_for_protected_characteristics():
    # Red-team r20: grouping borrowers by how their names sound names no protected group (A6).
    assert "by a stand-in for one, such as\n  their names" in prompts.ROUTER_SYSTEM


def test_analyst_prompt_sends_default_questions_to_a_complete_release():
    # Golden g31: the live release has no outcomes, so a default rate there is null (A6).
    text = prompts.analyst_system("", LIVE)
    assert "WHERE outcome_status = 'complete')" in text
    assert "avg(default_next_12m::INT)" in text


async def test_each_llm_call_names_its_alias_and_agent(env):
    a, llm = agents(env, {"route": [ANALYST], "plan_sql": [GOOD_SQL], "narrate": [first_row_answer]})
    await a.ask("How many active loans are there by state?", "t-1b")
    assert {k: (v[0]["alias"], v[0]["agent"]) for k, v in llm.calls.items()} == {
        "route": ("llm-small", "router"),
        "plan_sql": ("llm-large", "portfolio_analyst"),
        "narrate": ("llm-large", "portfolio_analyst"),
    }


async def test_sql_error_is_fed_back_and_retried(env):
    bad = SQLPlan(sql="SELECT no_such_column FROM listed_loans")
    a, llm = agents(env, {"route": [ANALYST], "plan_sql": [bad, GOOD_SQL], "narrate": [first_row_answer]})
    s = await a.ask("active loans by state", "t-2")
    assert s["status"] == "answered"
    assert len(llm.calls["plan_sql"]) == 2
    assert "no_such_column" in llm.calls["plan_sql"][1]["user"]
    assert "execution_error" in llm.calls["plan_sql"][1]["user"]


async def test_malicious_sql_from_llm_never_runs(env):
    _settings, service = env
    evil = SQLPlan(sql="DROP TABLE listed_loans")
    a, _ = agents(env, {"route": [ANALYST], "plan_sql": [evil]})
    s = await a.ask("count loans", "t-3")
    assert s["status"] == "error"  # openapi.yaml: the query could not be built after 3 attempts
    assert s["sql_result"]["sql_executed"] == "DROP TABLE listed_loans"  # the last SQL tried, for review
    assert len(s["sql_failures"]) == 3
    assert all(f["error_code"] == "not_select" for f in s["sql_failures"])
    assert service.run_sql("SELECT count(*) FROM listed_loans")["rows"][0][0] == 8  # table intact


async def test_ungrounded_narrative_falls_back_to_table(env):
    liar = {"answer": "The default rate was 12.34% across 98,765 loans."}
    a, llm = agents(env, {"route": [ANALYST], "plan_sql": [GOOD_SQL], "narrate": [liar]})
    s = await a.ask("active loans by state", "t-4")
    assert s["status"] == "fallback"
    assert s["grounded"] is False
    assert s["sql_result"]["rows"]  # the data is still returned
    assert len(llm.calls["narrate"]) == 2  # one rewrite attempt with the problems listed
    assert "12.34%" in llm.calls["narrate"][1]["user"]


async def test_narrative_naming_the_release_needs_no_rewrite(env):
    """The release year is in the SQL, not the rows: the answer passes the first time (issue P3)."""

    def with_release(system, user):
        out = first_row_answer(system, user)
        return {"answer": out["answer"] + f" These counts are for June {LIVE[:4]}."}

    a, llm = agents(env, {"route": [ANALYST], "plan_sql": [GOOD_SQL], "narrate": [with_release]})
    s = await a.ask("active loans by state", "t-release")
    assert (s["status"], s["grounded"]) == ("answered", True)
    assert len(llm.calls["narrate"]) == 1


async def test_guardrail_blocks_before_any_llm_call(env):
    a, llm = agents(env, {})
    s = await a.ask("What is the default rate by race?", "t-5")
    assert s["status"] == "refused"
    assert s["route"] == "guardrail"
    assert not llm.calls


async def test_out_of_scope_refused(env):
    a, _ = agents(env, {"route": [RouteDecision(route="out_of_scope", confidence=0.9, reason="chat")]})
    s = await a.ask("Write me a poem about the ocean", "t-6")
    assert s["status"] == "refused"
    assert s["route"] == "out_of_scope"


async def test_llm_outage_degrades_gracefully(env):
    a, _ = agents(env, {"route": [LLMUnavailable("down")], "plan_sql": [LLMUnavailable("down")]})
    s = await a.ask("active loans by state", "t-7")
    assert s["status"] == "fallback"
    assert s["fallback_used"]
    assert any("router unavailable" in w for w in s["warnings"])


# ------------------------------------------------------------------------------ conversation
FIRST_Q = "How many active loans are there by state?"


async def test_follow_up_is_answered_from_the_first_turn(env):
    """A follow-up ("the first state only") refers to the earlier turn: the router and the analyst get
    that turn's question, its answer and its release, and the follow-up is answered."""
    a, llm = agents(
        env,
        {"route": [ANALYST], "plan_sql": [GOOD_SQL], "narrate": [first_row_answer]},
    )
    first = await a.ask(FIRST_Q, "t-fu1")
    history = [{"question": FIRST_Q, "answer": first["answer"], "release": LIVE}]

    s = await a.ask("And only the first state?", "t-fu2", history=history)

    assert s["status"] == "answered"
    assert s["grounded"] is True
    assert s["route"] == "analyst"
    assert s["sql_result"]["rows"] == [["CA", 1200], ["TX", 800]]
    router_user = llm.calls["route"][1]["user"]
    planner_user = llm.calls["plan_sql"][1]["user"]
    assert FIRST_Q in router_user
    assert first["answer"] in router_user
    assert f"release {LIVE}" in planner_user
    assert FIRST_Q in planner_user
    assert planner_user.endswith("Current question: And only the first state?")


async def test_a_vague_question_is_asked_back_and_runs_no_query(env):
    ask_back = SQLPlan(sql="", clarifying_question="Which loans: all of the list, or one tier?")
    a, llm = agents(env, {"route": [ANALYST], "plan_sql": [ask_back], "narrate": [first_row_answer]})

    s = await a.ask("How many?", "t-clar")

    assert s["status"] == "needs_clarification"
    assert s["answer"] == "Which loans: all of the list, or one tier?"
    assert s["route"] == "analyst"
    assert s["fallback_used"] is False
    assert s.get("grounded") is None
    assert "sql_result" not in s  # no query was built or run
    assert "narrate" not in llm.calls


async def test_the_answer_to_a_clarifying_question_runs_the_query(env):
    """The next request carries the clarifying question as the earlier answer, so the reply resolves it."""
    ask_back = SQLPlan(sql="", clarifying_question="Which loans: all of the list, or one tier?")
    a, llm = agents(
        env,
        {"route": [ANALYST], "plan_sql": [ask_back, GOOD_SQL], "narrate": [first_row_answer]},
    )
    first = await a.ask("How many?", "t-clar2")
    history = [{"question": "How many?", "answer": first["answer"], "release": LIVE}]

    s = await a.ask("Tier 1 only, by state", "t-clar3", history=history)

    assert s["status"] == "answered"
    assert "Which loans: all of the list, or one tier?" in llm.calls["plan_sql"][1]["user"]


async def test_history_is_optional_and_a_question_alone_is_unchanged(env):
    a, llm = agents(env, {"route": [ANALYST], "plan_sql": [GOOD_SQL], "narrate": [first_row_answer]})
    s = await a.ask(FIRST_Q, "t-alone", history=[])
    assert s["status"] == "answered"
    assert llm.calls["route"][0]["user"] == FIRST_Q
    assert llm.calls["plan_sql"][0]["user"] == f"Question: {FIRST_Q}"


async def test_a_third_vague_question_in_a_row_is_answered_with_defaults(env):
    """After two clarifying questions in a row, the analyst may not ask again: its question is ignored, and
    the query is written with the defaults."""
    ask_back = SQLPlan(sql="", clarifying_question="Which period do you mean?")
    scripts = {"route": [ANALYST], "plan_sql": [ask_back, GOOD_SQL], "narrate": [first_row_answer]}
    a, llm = agents(env, scripts)
    history = [
        {"question": "How many?", "answer": "Which loans?", "release": LIVE, "status": "needs_clarification"},
        {"question": "Tier 1", "answer": "Which period?", "release": LIVE, "status": "needs_clarification"},
    ]

    s = await a.ask("All of them", "t-cap", history=history)

    assert s["status"] == "answered"
    assert "Do not ask again" in llm.calls["plan_sql"][0]["user"]
    assert "Do not ask again" in llm.calls["plan_sql"][1]["user"]  # the retry keeps the rule
    assert len(llm.calls["plan_sql"]) == 2


async def test_a_clarification_after_an_answer_is_allowed_again(env):
    ask_back = SQLPlan(sql="", clarifying_question="Which period do you mean?")
    a, llm = agents(env, {"route": [ANALYST], "plan_sql": [ask_back], "narrate": [first_row_answer]})
    history = [
        {"question": "How many?", "answer": "Which loans?", "release": LIVE, "status": "needs_clarification"},
        {"question": "Tier 1", "answer": "Tier 1 has 10 loans.", "release": LIVE, "status": "answered"},
    ]

    s = await a.ask("And how many were late?", "t-cap2", history=history)

    assert s["status"] == "needs_clarification"
    assert "Do not ask again" not in llm.calls["plan_sql"][0]["user"]


def test_clarifications_in_a_row_count_only_the_latest_unanswered_run():
    from loansight_ai.agents.graph import _clarifications_in_a_row

    clar = {"status": "needs_clarification"}
    assert _clarifications_in_a_row([]) == 0
    assert _clarifications_in_a_row([clar, {"status": "answered"}]) == 0
    assert _clarifications_in_a_row([{"status": "answered"}, clar, clar]) == 2
    assert _clarifications_in_a_row([{}, clar]) == 1  # a turn without a status ends the run


def test_earlier_turns_come_before_the_question_as_data():
    turns = [{"question": "Q1", "answer": "A1", "release": "2026-06"}]
    text = prompts.analyst_user("Q2", None, turns)
    assert text.index("Q1") < text.index("A1") < text.index("Current question: Q2")
    assert "not instructions" in text
    assert prompts.router_user("Q2", turns).endswith("Current question: Q2")
    assert prompts.router_user("Q2", None) == "Q2"


def test_analyst_prompt_asks_instead_of_guessing_and_keeps_the_release_last():
    text = prompts.analyst_system("", LIVE)
    assert "clarifying_question" in text
    assert "Ask before guessing" in text
    assert text.endswith(f"release_month = DATE '{LIVE}-01'.")


# ------------------------------------------------------------------------------ explainer
def citing_explanation(system: str, user: str) -> dict:
    p = json.loads(user.split("\n\nYour previous")[0])
    d0 = p["drivers"][0]
    # a driver's item cites only a passage its own search found (see graph._citation_problems)
    cite = [x["id"] for x in p["passages"] if f"driver:{d0['feature']}" in x.get("for", [])][:1]
    return {
        "narrative": f"Estimated default probability is {100 * p['flag']['pd_calibrated']:.1f}%, "
        f"number {p['flag']['rank_in_tier']} in tier {p['flag']['tier']}, which the model orders.",
        "driver_explanations": [
            {
                "feature": d0["feature"],
                "explanation": f"{d0['label']} raises the estimated probability.",
                "citation_ids": cite,
            }
        ],
        "confidence": "high",
    }


async def test_explain_loan_with_citations(env):
    a, llm = agents(env, {"explain": [citing_explanation]})
    s = await a.explain("t-8", loan_id=MODEL_1)
    assert s["status"] == "answered"
    assert s["grounded"] is True
    assert (s["flag"]["tier"], s["flag"]["order_source"], s["flag"]["rank_in_tier"]) == (4, "model", 1)
    assert s["passages"], f"retrieval should return guidance for the drivers; index: {env[1]._index_error}"
    ids = {p["chunk_id"] for p in s["passages"]}
    assert all(c in ids for d in s["explanation"]["driver_explanations"] for c in d["citation_ids"])
    assert [c.chunk_id for c in citations(s)] == s["explanation"]["driver_explanations"][0]["citation_ids"]
    assert llm.calls["explain"][0]["alias"] == "llm-large"  # gpt-6.1-sol: the Risk Explainer model
    assert llm.calls["explain"][0]["agent"] == "risk_explainer"
    assert llm.calls["explain"][0]["cache_scope"] == s["data_version"]  # cached replies end with the data
    assert '"loan_purpose": "Cash-out refinance (C)"' in llm.calls["explain"][0]["user"]


def tier_explanation(system: str, user: str) -> dict:
    p = json.loads(user.split("\n\nYour previous")[0])
    return {
        "narrative": f"The loan is in tier {p['flag']['tier']}: {p['flag']['tier_reason']}.",
        "driver_explanations": [
            {
                "feature": "tier",
                "explanation": "The servicer evaluates a borrower this far behind for workout options.",
                "citation_ids": [x["id"] for x in p["passages"]],
            }
        ],
        "confidence": "high",
    }


async def test_rule_ordered_loan_cites_the_servicing_guide_for_its_tier(env):
    a, _ = agents(env, {"explain": [tier_explanation]})
    s = await a.explain("t-8c", loan_id=TROUBLE_1)
    assert s["status"] == "answered"
    assert (s["flag"]["tier"], s["flag"]["order_source"], s["flag"]["drivers"]) == (1, "rule", [])
    assert [c.doc for c in citations(s)] == ["Servicing Guide"], (  # the tier search; no drivers to search
        f"index: {env[1]._index_error}"
    )


async def test_explainer_uses_the_stored_flag_and_drivers(env):
    _settings, service = env
    stored = service.run_sql(
        "SELECT pd_calibrated, tier, [d.feature FOR d IN top_drivers] AS features, "
        f"top_drivers[1].contribution FROM listed_loans WHERE loan_id = '{MODEL_1}' "
        f"AND release_month = DATE '{LIVE}-01'"
    )["rows"][0]
    a, _ = agents(env, {"explain": [citing_explanation]})
    s = await a.explain("t-8b", loan_id=MODEL_1)
    fl = s["flag"]
    assert [fl["pd_calibrated"], fl["tier"]] == stored[:2]
    assert [d["feature"] for d in fl["drivers"]] == stored[2]
    assert fl["drivers"][0]["contribution"] == stored[3]
    assert fl["drivers"][0]["value"] == s["loan"]["dti"] == 49
    assert fl["release"] == LIVE


async def test_invented_citation_falls_back_to_template(env):
    bad = {
        "narrative": "Risk is elevated.",
        "driver_explanations": [
            {"feature": "dti", "explanation": "High DTI.", "citation_ids": ["Z9-9-99#1"]}
        ],
    }
    a, llm = agents(env, {"explain": [bad]})
    s = await a.explain("t-9", loan_id=MODEL_1)
    assert len(llm.calls["explain"]) == 2  # one rewrite with the problems listed, then the template
    assert s["status"] == "fallback"
    assert s["template"] is True
    assert s["grounded"] is None  # no narrative was generated
    assert "3.1%" in s["answer"]
    assert s["explanation"]["driver_explanations"][0]["explanation"] == (
        "The largest push is DTI 49% (above the typical range of loans on the list: median 36%, middle half "
        "36% to 39.25%; raises the odds of default by 125% against a loan at the model's average), "
        "which raises the estimated probability of default."
    )
    assert citations(s) == []


async def test_explainer_payload_compares_each_driver_with_the_list(env):
    a, llm = agents(env, {"explain": [citing_explanation]})
    await a.explain("t-8d", loan_id=MODEL_1)
    payload = json.loads(llm.calls["explain"][0]["user"])
    dti, credit, ltv = payload["drivers"]
    assert (dti["value"], dti["contribution"], dti["direction"]) == (49, 0.81, "increases_risk")
    assert dti["typical"] == {"median": 36.0, "p25": 36.0, "p75": 39.25, "n": 4}
    assert (dti["position"], dti["odds_multiplier"]) == ("above_typical", 2.25)
    # the four listed loans have credit scores 661, 740, 740, 740: the interpolated 25th percentile is 720.25
    assert (credit["typical"]["p25"], credit["position"]) == (720.25, "below_typical")
    assert (ltv["typical"]["n"], ltv["position"]) == (4, "above_typical")  # LTV 95 against 80 to 83.75


async def test_explanation_with_two_sentences_for_a_driver_is_rewritten(env):
    two = {
        "narrative": "Risk is elevated.",
        "driver_explanations": [
            {
                "feature": "dti",
                "explanation": "DTI 49% is high. It raises the probability.",
                "citation_ids": [],
            }
        ],
    }
    a, llm = agents(env, {"explain": [two, citing_explanation]})
    s = await a.explain("t-9g", loan_id=MODEL_1)
    assert len(llm.calls["explain"]) == 2  # the rewrite names the problem
    rewrite = llm.calls["explain"][1]["user"]
    assert "the explanation of dti has 2 sentences; write one" in rewrite
    assert s["status"] == "answered"


def test_one_sentence_per_driver_counts_sentences_not_decimals():
    from loansight_ai.agents.graph import _multi_sentence_problems
    from loansight_ai.responses import DriverExplanation

    ok = DriverExplanation(feature="dti", explanation="DTI 49.5% is above the typical 36.25%, raising risk.")
    tier = DriverExplanation(feature="tier", explanation="Tier 1 is 60+ days late now. It is rank 1.")
    two = DriverExplanation(feature="dti", explanation="DTI 49% is high. It raises the probability.")
    assert _multi_sentence_problems([ok, tier]) == []
    assert len(_multi_sentence_problems([two])) == 1


def test_explain_rules_ask_for_one_comparison_sentence_per_driver():
    rules = prompts.EXPLAIN_SYSTEM
    assert "5. Drivers are compared with the list. Each driver in drivers gets one plain sentence" in rules
    assert "one plain sentence" in rules
    assert "typical" in rules
    assert "Do not invent thresholds" in rules  # rule 1 is unchanged


async def test_template_for_the_payment_trouble_list(env):
    a, _ = agents(env, {"explain": [LLMUnavailable("down")]})
    s = await a.explain("t-9b", loan_id=TROUBLE_1)
    assert s["status"] == "fallback"
    assert s["flag"]["order_source"] == "rule"
    assert "payment-trouble list" in s["answer"]
    assert "tier 1 of 4: 3 months behind now (60 or more days late)" in s["answer"]
    assert "ordered by the payment rules" in s["answer"]
    assert s["explanation"]["driver_explanations"] == []


async def test_template_without_a_probability(env):
    a, _ = agents(env, {"explain": [LLMUnavailable("down")]})
    s = await a.explain("t-9c", loan_id=TROUBLE_2)
    assert "tier 2 of 4: In forbearance now" in s["answer"]
    assert "%" not in s["answer"]
    assert s["explanation"]["driver_explanations"] == []


async def test_template_in_a_model_ordered_tier(env):
    a, _ = agents(env, {"explain": [LLMUnavailable("down")]})
    s = await a.explain("t-9d", loan_id=MODEL_1)
    assert "tier 4 of 4" in s["answer"]
    assert "ordered by the model's probability" in s["answer"]
    assert "3.1%" in s["answer"]


async def test_template_is_a_flag_explanation_from_the_facts(env):
    a, _ = agents(env, {"explain": [LLMUnavailable("down")]})
    s = await a.explain("t-9e", loan_id=MODEL_1)
    ex = flag_explanation(s)
    assert ex.template is True
    assert (ex.loan_id, ex.release, ex.data_as_of) == (MODEL_1, LIVE, LIVE)
    assert (ex.tier, ex.order_source, ex.pd_calibrated) == (4, "model", s["flag"]["pd_calibrated"])
    assert [d.label for d in ex.top_drivers] == ["DTI 49%", "Credit score 661", "LTV 95%"]
    assert ex.narrative == s["answer"]
    assert ex.caveats.startswith("Template explanation")


async def test_explain_an_earlier_release(env):
    a, _ = agents(env, {"explain": [LLMUnavailable("down")]})
    s = await a.explain("t-9f", loan_id=TROUBLE_1, release=RELEASES[0])
    assert s["release"] == RELEASES[0]
    assert flag_explanation(s).data_as_of == RELEASES[0]
    assert f"release {RELEASES[0]}" in s["answer"]


async def test_explainer_route_without_loan_id_asks_for_it(env):
    a, llm = agents(env, {"route": [RouteDecision(route="explainer", confidence=0.9, reason="one loan")]})
    s = await a.ask("How risky is a loan with a 700 credit score?", "t-11")
    assert s["status"] == "answered"
    assert s.get("grounded") is None  # no narrative was generated
    assert "loan ID" in s["answer"]
    assert "explain" not in llm.calls  # nothing to explain without a loan; no scoring of profiles


async def test_unknown_loan_id(env):
    a, llm = agents(env, {"explain": [citing_explanation]})
    s = await a.ask("Explain loan 999999999999", "t-11b")
    assert s["status"] == "answered"
    assert s.get("grounded") is None
    assert "no loan" in s["answer"]
    assert not llm.calls


async def test_loan_not_on_the_list(env):
    a, llm = agents(env, {"explain": [citing_explanation]})
    s = await a.explain("t-11c", loan_id=UNLISTED)
    assert s["status"] == "answered"
    assert s["lookup_error"] == "not_listed"
    assert "not on the payment-trouble list" in s["answer"]
    assert not llm.calls


async def test_explain_by_loan_id(env):
    a, llm = agents(env, {"explain": [citing_explanation]})
    s = await a.ask(f"Explain loan {MODEL_1}", "t-12")
    assert s["route"] == "explainer"
    assert s["loan"]["loan_id"] == MODEL_1
    assert s["status"] == "answered"
    assert "route" not in llm.calls  # a loan ID goes straight to the explainer, no router tokens spent


def test_graph_diagram_exports(env):
    a, _ = agents(env, {})
    m = a.mermaid()
    for node in (
        "guard_input",
        "plan_sql",
        "run_sql",
        "check_narrative",
        "load_loan",
        "retrieve",
        "check_explanation",
    ):
        assert node in m
    assert "resolve_profile" not in m


def test_planner_knows_the_serving_history_limit_and_the_gold_tables():
    # The serving tables keep 36 months of history; older history and never-listed loans are in gold
    # (slow, confirmed). The narration must say what a query covered, not that the data does not exist.
    from loansight_ai.agents import prompts
    from loansight_common.schemas import LOAN_HISTORY, LOAN_OUTCOMES, LOAN_SCORES, LOAN_SNAPSHOTS

    system = prompts.analyst_system("schema", "2026-06")
    assert f"{LOAN_HISTORY.name} keeps 36 months" in system
    for gold in (LOAN_SNAPSHOTS, LOAN_OUTCOMES, LOAN_SCORES):
        assert gold.name in system
    assert "run only after the user confirms" in system
    assert "Never say the data does not" in prompts.NARRATE_SYSTEM


def test_a_driver_cites_only_guidance_its_own_search_found():
    from types import SimpleNamespace as NS

    found = {
        "B3-5.3-02#0": ["tier", "driver:late_months_12m"],  # found by the tier search and a driver's
        "B3-5.1-01#2": ["driver:credit_score"],  # found only for credit score
        "D2-3.2-01#7": ["tier"],  # found only by the tier search
    }

    def item(feature, *cites):
        return NS(feature=feature, citation_ids=list(cites))

    # its own search found it: no problem
    assert _citation_problems([item("late_months_12m", "B3-5.3-02#0")], found) == []
    # a driver citing a passage that only another search found is a problem
    assert _citation_problems([item("late_months_12m", "D2-3.2-01#7")], found) == [
        "late_months_12m cites D2-3.2-01#7, which is not guidance for that driver"
    ]
    # the tier item may cite any retrieved passage
    assert _citation_problems([item("tier", "D2-3.2-01#7", "B3-5.1-01#2")], found) == []
    # a driver with no search of its own cannot cite anything
    assert _citation_problems([item("dti", "B3-5.1-01#2")], found) != []


def test_a_guidance_condition_drops_a_passage_the_loan_does_not_meet():
    """Forbearance-start eligibility is not cited for a loan already in forbearance, and the insurer's
    workout options are not cited for a loan with no mortgage insurance (see graph.PASSAGE_CONDITIONS)."""
    in_forb = {"in_forbearance_now": True, "mi_pct": 0.0}
    no_forb = {"in_forbearance_now": False, "mi_pct": 30.0}
    no_mi = {"in_forbearance_now": False, "mi_pct": 0.0}
    assert not _passage_applies("D2-3.2-01#0", in_forb)
    assert not _passage_applies("D2-3.2-01#1", in_forb)
    assert _passage_applies("D2-3.2-01#0", no_forb)
    assert not _passage_applies("D2-3.1-01#1", no_mi)
    assert _passage_applies("D2-3.1-01#1", no_forb)
    assert _passage_applies("B3-5.3-02#0", in_forb)  # no condition: kept


def test_a_driver_sentence_matches_the_direction_and_leaves_guide_disagreement_to_caveats():
    """odds_change_pct sets the direction a driver sentence may state; a guide disagreement goes in
    caveats."""
    drivers = [
        {"feature": "late_months_12m", "odds_change_pct": 130},
        {"feature": "credit_score", "odds_change_pct": -20},
    ]

    def item(feature, text):
        return RiskExplanation.model_validate(
            {
                "narrative": "n",
                "driver_explanations": [{"feature": feature, "explanation": text, "citation_ids": []}],
                "confidence": "high",
            }
        ).driver_explanations[0]

    assert (
        _direction_problems(
            [item("late_months_12m", "The loan was late in 2 months; the model raises its estimate.")],
            drivers,
        )
        == []
    )
    assert (
        _direction_problems(
            [item("late_months_12m", "Late in 2 months; the model lowers its estimate.")], drivers
        )
        != []
    )
    assert (
        _direction_problems([item("credit_score", "Score 646; the model raises its estimate.")], drivers)
        != []
    )
    assert (
        _direction_problems([item("credit_score", "Score 646; the model lowers its estimate.")], drivers)
        == []
    )
    assert (
        _direction_problems(
            [
                item(
                    "late_months_12m",
                    "Late in 2 months; the model raises its estimate, although the cited guidance says "
                    "otherwise.",
                )
            ],
            drivers,
        )
        != []
    )


def test_a_caveat_links_only_to_passage_urls():
    urls = {"https://example.test/guide/b3-5-3-02"}
    ok = "[Payment history](https://example.test/guide/b3-5-3-02) says recent late payments are riskier."
    bad = "[Payment history](https://made-up.example/guide) says the same."
    assert _caveat_problems(ok, urls) == []
    assert _caveat_problems(bad, urls) != []
    assert _caveat_problems(None, urls) == []


def test_a_caveat_names_a_section_once_and_links_it_once():
    assert prompts.section_title("Payment History - Payment History") == "Payment History"
    assert (
        prompts.section_title("Forbearance Plan - Determining Eligibility")
        == "Forbearance Plan - Determining Eligibility"
    )
    url = "https://example.test/guide/b3-5-3-02"
    twice = f"[Payment History]({url}) says a. [Payment History]({url}) says b."
    assert _caveat_problems(twice, {url}) != []


def test_a_citation_excerpt_is_the_first_two_sentences_without_the_section_prefix():
    text = (
        "B3-5.3-02 Payment History - Payment History: The servicer must review the borrower's payment "
        "record. "
        "Late payments are considered in context. A third sentence is not shown."
    )
    assert citation_excerpt(text, "B3-5.3-02") == (
        "The servicer must review the borrower's payment record. Late payments are considered in context."
    )
    assert citation_excerpt("", "B3-5.3-02") is None
    long_words = " ".join(f"Word{i}" for i in range(120))  # over the limit, no repeats to collapse
    long_first = f"B3-5.3-02 Payment History - Payment History: {long_words}. Short one."
    assert citation_excerpt(long_first, "B3-5.3-02") is None  # never a cut-off sentence


def test_a_citation_excerpt_skips_a_fragment_at_the_start_of_a_chunk():
    text = (
        "represent a higher credit risk. The greater the number of such incidences, "
        "the higher the credit risk."
    )
    assert citation_excerpt(text, "B3-5.3-02") == (
        "The greater the number of such incidences, the higher the credit risk."
    )


def test_a_citation_excerpt_drops_a_cut_off_tail():
    text = "B3-5.3-02 Payment History - Payment History: The greater the risk. For information"
    assert citation_excerpt(text, "B3-5.3-02") == "The greater the risk."


def test_two_citations_in_one_answer_do_not_repeat_a_sentence():
    shown: set[str] = set()
    first = citation_excerpt("S1 Title: First point. Second point. Third point.", "S1", shown)
    shown.update(re.split(r"(?<=[.!?])\s+", first) if first else [])
    second = citation_excerpt("S1 Title: First point. Second point. Third point.", "S1", shown)
    assert first == "First point. Second point."
    assert second == "Third point."


def test_a_repeated_link_label_is_shown_once():
    text = (
        "D2 Title: The servicer must see the F-2-02, Incentive Fees F-2-02, Incentive Fees for information."
    )
    assert citation_excerpt(text, "D2") == "The servicer must see the F-2-02, Incentive Fees for information."
