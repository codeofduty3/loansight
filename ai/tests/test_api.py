"""API contract tests (C4). One test runs the real MCP stdio subprocess end to end."""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from loansight_ai.agents.data_client import LocalDataClient, MCPDataClient
from loansight_ai.api import service as ai_service
from loansight_ai.api.routes import create_app
from loansight_ai.api.service import CONFIRM_TTL_S, AIService, ToolTrace, mcp_env
from loansight_ai.llm.gateway import LLMGateway, LLMUnavailable
from loansight_ai.mcp_server.service import DataService
from loansight_ai.responses import AskResponse, ExplainResponse
from loansight_ai.schemas import SQLPlan
from tests.fakes import FakeLLM, HashEmbedder, build_environment, first_row_answer
from tests.serving_fake import EXITED, LIVE, MODEL_1, MODEL_VERSION, RELEASES, UNLISTED
from tests.test_agents import ANALYST, GOOD_SQL, citing_explanation


@pytest.fixture(scope="module")
def settings(tmp_path_factory):
    return build_environment(tmp_path_factory.mktemp("api"))


@pytest.fixture
def client(settings):
    llm = FakeLLM(
        {
            "route": [ANALYST],
            "plan_sql": [GOOD_SQL],
            "narrate": [first_row_answer],
            "explain": [citing_explanation],
        }
    )
    data = DataService(settings, embedder=HashEmbedder())
    svc = AIService(settings, llm=llm, data=LocalDataClient(data))
    with TestClient(create_app(svc)) as c:
        c.data_service = data  # so a test can show why the guidance index did not load
        yield c


def test_score_endpoint_is_gone(client):
    assert client.post("/score", json={"credit_score": 700}).status_code in (404, 405)


def test_ask_contract(client):
    r = client.post("/ask", json={"question": "How many active loans are there by state?"})
    body = r.json()
    assert r.status_code == 200
    assert r.headers["X-Trace-Id"] == body["trace_id"]
    AskResponse.model_validate(body)
    assert (body["status"], body["route"], body["grounded"]) == ("answered", "analyst", True)
    assert body["release"] == LIVE
    assert body["sql"].startswith("SELECT")
    assert (body["row_count"], body["truncated"]) == (2, False)
    assert body["columns"] == ["property_state", "active_loans"]
    assert (body["explanation"], body["citations"]) == (None, [])
    assert body["data_version"]
    assert (body["confidence"], body["needs_review"]) == ("medium", False)


def test_low_confidence_answer_is_labelled_for_review(settings):
    """The narrator grades its own answer in the same call; low sets needs_review for the app's label."""
    low = {"answer": "Active loans by state are listed below.", "confidence": "low"}
    llm = FakeLLM({"route": [ANALYST], "plan_sql": [GOOD_SQL], "narrate": [low]})
    svc = AIService(settings, llm=llm, data=LocalDataClient(DataService(settings, embedder=HashEmbedder())))
    with TestClient(create_app(svc)) as c:
        body = c.post("/ask", json={"question": "How many active loans are there by state?"}).json()
    AskResponse.model_validate(body)
    assert (body["status"], body["confidence"], body["needs_review"]) == ("answered", "low", True)


def test_ask_refusal(client):
    body = client.post("/ask", json={"question": "Default rate for Hispanic borrowers?"}).json()
    AskResponse.model_validate(body)
    assert (body["status"], body["route"], body["grounded"]) == ("refused", "guardrail", None)
    assert body["release"] == LIVE
    assert body["sql"] is None
    assert "row_count" not in body


def test_ask_on_the_gold_tables_runs_once_confirmed(tmp_path, monkeypatch):
    settings = build_environment(tmp_path, gold=True)
    gold_sql = SQLPlan(
        sql=f"SELECT count(*) AS loans FROM loan_snapshots WHERE release_month = DATE '{LIVE}-01'",
        rationale="loans in the full monthly snapshot",
    )
    llm = FakeLLM({"route": [ANALYST], "plan_sql": [gold_sql], "narrate": [first_row_answer]})
    svc = AIService(settings, llm=llm, data=LocalDataClient(DataService(settings, embedder=HashEmbedder())))
    question = "How many loans are in the full monthly snapshot?"
    with TestClient(create_app(svc)) as c:
        body = c.post("/ask", json={"question": question}).json()
        AskResponse.model_validate(body)
        assert (body["status"], body["route"], body["rows"]) == ("needs_confirmation", "analyst", [])
        assert "FROM loan_snapshots" in body["sql"]
        assert body["estimated_rows"] > 0
        assert body["confirm_token"]
        token = body["confirm_token"]

        body = c.post("/ask", json={"question": question, "confirm_token": token}).json()
        assert (body["status"], body["rows"], body["confirm_token"]) == ("answered", [[5]], None)

        # A token confirms one question only, for CONFIRM_TTL_S seconds.
        other = c.post("/ask", json={"question": "Count the snapshot loans", "confirm_token": token}).json()
        assert other["status"] == "needs_confirmation"
        assert "confirm_token is invalid" in other["warnings"][0]
        later = time.time() + CONFIRM_TTL_S + 1
        monkeypatch.setattr(ai_service, "time", SimpleNamespace(time=lambda: later))
        expired = c.post("/ask", json={"question": question, "confirm_token": token}).json()
        assert expired["status"] == "needs_confirmation"


def _ask_client(settings, scripts):
    llm = FakeLLM(scripts)
    svc = AIService(settings, llm=llm, data=LocalDataClient(DataService(settings, embedder=HashEmbedder())))
    return llm, TestClient(create_app(svc))


def test_ask_follow_up_sends_the_earlier_turns(settings):
    llm, client = _ask_client(
        settings, {"route": [ANALYST], "plan_sql": [GOOD_SQL], "narrate": [first_row_answer]}
    )
    history = [
        {"question": "How many active loans are there by state?", "answer": "CA has 1200.", "release": LIVE}
    ]
    with client as c:
        body = c.post(
            "/ask",
            json={"question": "And only for CA?", "release": LIVE, "history": history},
        ).json()
    AskResponse.model_validate(body)
    assert (body["status"], body["route"]) == ("answered", "analyst")
    assert "CA has 1200." in llm.calls["plan_sql"][0]["user"]


def test_ask_that_is_too_vague_returns_a_clarifying_question(settings):
    ask_back = SQLPlan(sql="", clarifying_question="Which release do you mean?")
    llm, client = _ask_client(settings, {"route": [ANALYST], "plan_sql": [ask_back]})
    with client as c:
        r = c.post("/ask", json={"question": "How many?"})
    body = r.json()
    assert r.status_code == 200
    AskResponse.model_validate(body)
    question = "Which release do you mean?"
    assert (body["status"], body["answer"], body["sql"]) == ("needs_clarification", question, None)
    assert (body["rows"], body["citations"], body["confirm_token"]) == ([], [], None)
    assert "row_count" not in body
    assert "narrate" not in llm.calls


def test_ask_history_limits(client):
    turn = {"question": "tiers", "answer": "Tier 1 has 10 loans.", "release": LIVE}
    assert client.post("/ask", json={"question": "more", "history": [turn] * 6}).status_code == 422
    bad_turns = [
        turn | {"sql": "SELECT 1"},  # extra fields are refused
        turn | {"answer": "x" * 4001},
        turn | {"release": "2026-05"},
    ]
    for bad in bad_turns:
        r = client.post("/ask", json={"question": "more", "history": [bad]})
        assert r.status_code == 422, bad
    assert client.post("/ask", json={"question": "more", "history": [turn] * 5}).status_code == 200


def test_ask_about_one_loan_returns_its_explanation(client):
    body = client.post("/ask", json={"question": f"Why is loan {MODEL_1} flagged?"}).json()
    AskResponse.model_validate(body)
    assert (body["status"], body["route"]) == ("answered", "explainer")
    assert body["explanation"]["loan_id"] == MODEL_1
    assert body["explanation"]["template"] is False
    # this loan's drivers are DTI, credit score and LTV: none has servicing guidance, so none is cited
    assert body["citations"] == [], f"index: {client.data_service._index_error}"
    assert body["sql"] is None


def test_ask_request_limits(client):
    assert client.post("/ask", json={"question": "x" * 501}).status_code == 422
    assert client.post("/ask", json={"question": "tiers", "release": "2026-05"}).status_code == 422
    assert client.post("/ask", json={"question": "tiers", "sql": "SELECT 1"}).status_code == 422


def test_explain_contract(client):
    r = client.post("/explain", json={"loan_id": MODEL_1})
    body = r.json()
    assert r.status_code == 200
    assert r.headers["X-Trace-Id"] == body["trace_id"]
    ExplainResponse.model_validate(body)
    assert (body["status"], body["grounded"], body["fallback_used"]) == ("answered", True, False)
    assert (body["release"], body["confidence"], body["needs_review"]) == (LIVE, "high", False)
    assert body["data_version"]
    ex = body["explanation"]
    assert (ex["loan_id"], ex["release"], ex["data_as_of"]) == (MODEL_1, LIVE, LIVE)
    assert (ex["tier"], ex["order_source"], ex["template"]) == (4, "model", False)
    assert [d["label"] for d in ex["top_drivers"]] == ["DTI 49%", "Credit score 661", "LTV 95%"]
    assert set(ex["top_drivers"][0]) == {"feature", "label", "contribution"}
    assert ex["narrative"] == body["answer"]
    # this loan's drivers are DTI, credit score and LTV: none has servicing guidance, so none is cited
    assert body["citations"] == [], f"index: {client.data_service._index_error}"
    for c in body["citations"]:
        assert set(c) == {"chunk_id", "doc", "section_id", "title", "url", "page"}
        assert c["page"] is None  # the guides are web pages
        assert c["url"].startswith(
            ("https://selling-guide.fanniemae.com", "https://servicing-guide.fanniemae.com")
        )


def test_explain_when_every_llm_provider_fails(settings, monkeypatch):
    """Issue A3, done when: with no provider reachable (no provider key), /explain is still a valid 200
    response with the template explanation built from the loan's facts."""
    for provider in ("OPENAI", "ANTHROPIC", "GEMINI", "GROQ", "OPENROUTER"):
        monkeypatch.delenv(f"{provider}_API_KEY", raising=False)  # LiteLLM loads ai/.env into the environment
    svc = AIService(settings, data=LocalDataClient(DataService(settings, embedder=HashEmbedder())))
    with TestClient(create_app(svc)) as c:
        r = c.post("/explain", json={"loan_id": MODEL_1})
    body = r.json()
    assert r.status_code == 200
    ExplainResponse.model_validate(body)
    assert (body["status"], body["fallback_used"], body["grounded"]) == ("fallback", True, None)
    assert body["explanation"]["template"] is True
    assert "needs_review" not in body  # no LLM answer to grade
    assert body["explanation"]["pd_calibrated"] is not None
    assert "3.1%" in body["answer"]
    assert body["citations"] == []
    assert any("no LLM deployment available" in w for w in body["warnings"])
    assert svc.gateway.providers == []  # no call left the machine


class SlowLLM(FakeLLM):
    async def complete_json(self, *args, **kwargs):
        await asyncio.sleep(5)
        return await super().complete_json(*args, **kwargs)


def test_explain_that_times_out_returns_the_template(settings):
    """openapi.yaml: an explanation the LLM can't produce is still 200, the template explanation."""
    s = settings.model_copy(update={"agent_timeout_s": 0.2})
    llm = SlowLLM({"explain": [citing_explanation]})
    svc = AIService(s, llm=llm, data=LocalDataClient(DataService(s, embedder=HashEmbedder())))
    with TestClient(create_app(svc)) as c:
        r = c.post("/explain", json={"loan_id": MODEL_1})
    body = r.json()
    assert r.status_code == 200
    ExplainResponse.model_validate(body)
    assert (body["status"], body["fallback_used"], body["grounded"]) == ("fallback", True, None)
    assert body["explanation"]["template"] is True
    assert any("longer than 0.2 seconds" in w for w in body["warnings"])


def test_repeated_explain_is_served_from_the_cache(settings, tmp_path):
    """Issue A5, done when: the second /explain for the same loan makes no LLM call."""
    reply = '{"narrative": "The loan is on the payment-trouble list.", "confidence": "high"}'
    # /explain calls llm-large (gpt-6.1-sol, the Risk Explainer's model); the mock answers that alias.
    cfg = {
        "model_list": [
            {"model_name": "llm-large", "litellm_params": {"model": "groq/m", "mock_response": reply}}
        ]
    }
    s = settings.model_copy(update={"var_dir": tmp_path, "llm_cache_enabled": True, "groq_api_key": "test"})
    svc = AIService(
        s, llm=LLMGateway(s, config=cfg), data=LocalDataClient(DataService(s, embedder=HashEmbedder()))
    )
    with TestClient(create_app(svc)) as c:
        first, second = (c.post("/explain", json={"loan_id": MODEL_1}).json() for _ in range(2))
    assert first["usage"]["llm_calls"] == 1
    assert first["usage"]["cache_hits"] == 0
    assert second["usage"]["cache_hits"] == 1
    assert second["usage"]["prompt_tokens"] == 0
    assert second["explanation"]["narrative"] == first["explanation"]["narrative"]


def test_explain_lists_the_tool_calls_it_made(client):
    body = client.post("/explain", json={"loan_id": MODEL_1}).json()
    first = body["tool_calls"][0]
    assert (first["tool"], first["args"], first["ok"]) == ("get_loan", {"loan_id": MODEL_1}, True)
    assert "latency_ms" in first
    assert "error_code" not in first
    assert all("trace_id" not in c["args"] for c in body["tool_calls"])


def test_tool_trace_keeps_each_call_under_its_trace():
    class Inner:
        async def call(self, tool, **args):
            return {"ok": False, "error_code": "not_found"} if tool == "get_loan" else {"ok": True}

    trace = ToolTrace(Inner())

    async def run():
        await trace.call("get_loan", loan_id="L1", release=None, trace_id="t-a")
        await trace.call("run_sql", sql="SELECT 1", trace_id="t-b")
        await trace.call("list_tables")  # no trace ID: not kept

    asyncio.run(run())
    (first,) = trace.calls("t-a")
    assert first["args"] == {"loan_id": "L1"}  # None dropped, trace ID left out
    assert (first["ok"], first["error_code"]) == (False, "not_found")
    assert [c["tool"] for c in trace.calls("t-b")] == ["run_sql"]
    assert trace.calls("missing") == []


def test_explain_an_earlier_release(client):
    body = client.post("/explain", json={"loan_id": MODEL_1, "release": RELEASES[0]}).json()
    assert body["release"] == body["explanation"]["release"] == RELEASES[0]


@pytest.mark.parametrize(
    "request_body",
    [
        {"loan_id": UNLISTED},  # active, not on the list
        {"loan_id": EXITED},  # left the book before the served releases
        {"loan_id": "999999999999"},  # no such loan
        {"loan_id": MODEL_1, "release": "2019-03"},  # release not served
    ],
)
def test_explain_404_when_the_loan_is_not_on_the_list_at_that_release(client, request_body):
    r = client.post("/explain", json=request_body)
    assert r.status_code == 404
    assert r.json()["detail"]


def test_explain_takes_a_loan_id_only(client):
    assert client.post("/explain", json={}).status_code == 422
    profile = {"credit_score": 640, "orig_ltv": 95, "dti": 45}
    assert client.post("/explain", json={"profile": profile}).status_code == 422
    assert client.post("/explain", json={"loan_id": "1", "profile": profile}).status_code == 422
    assert client.post("/explain", json={"loan_id": MODEL_1, "release": "2026-05"}).status_code == 422


def test_health_and_graph(client):
    h = client.get("/health").json()
    assert h["mcp"] == "ok"
    assert (h["model_version"], h["live_release"]) == (MODEL_VERSION, LIVE)
    assert h["guidance_corpus"] == "test"
    assert "plan_sql" in client.get("/ai/graph").text


def test_real_mcp_subprocess_end_to_end(settings):
    """Spawns `python -m loansight_ai.mcp_server` over stdio, exactly as in production."""
    llm = FakeLLM({"route": [ANALYST], "plan_sql": [GOOD_SQL], "narrate": [first_row_answer]})
    data = MCPDataClient(env=mcp_env(settings))
    svc = AIService(settings, llm=llm, data=data)
    with TestClient(create_app(svc)) as c:
        assert set(data.tools) == {
            "get_loan",
            "search_guidance",
            "list_tables",
            "describe_table",
            "schema_overview",
            "run_sql",
        }  # the six tools of proposal 5.5; no score_loan
        body = c.post("/ask", json={"question": "active loans by state"}).json()
        assert body["status"] == "answered"
        assert body["row_count"] == 2
        assert c.get("/health").json()["mcp"] == "ok"


def test_an_answered_explanation_is_served_from_the_cache(settings):
    """The second ask for the same loan, release and serving file returns the same explanation without a
    model call, with its own trace ID."""
    llm, client = _ask_client(settings, {"explain": [citing_explanation]})
    with client as c:
        first = c.post("/explain", json={"loan_id": MODEL_1}).json()
        second = c.post("/explain", json={"loan_id": MODEL_1}).json()
        ExplainResponse.model_validate(second)
        assert first["status"] == second["status"] == "answered"
        assert second["trace_id"] != first["trace_id"]
        assert second["explanation"] == first["explanation"]
        assert second["citations"] == first["citations"]
        assert len(llm.calls["explain"]) == 1
        assert c.post("/explain", json={"loan_id": MODEL_1, "release": LIVE}).json()["status"] == "answered"
        assert len(llm.calls["explain"]) == 1  # the live release is the default: the same key


def test_a_fallback_explanation_is_not_kept(settings):
    """A template answer (the model was down) is not cached: the next ask tries the model again."""
    llm, client = _ask_client(settings, {"explain": [LLMUnavailable("down"), citing_explanation]})
    with client as c:
        first = c.post("/explain", json={"loan_id": MODEL_1}).json()
        assert first["status"] == "fallback"
        second = c.post("/explain", json={"loan_id": MODEL_1}).json()
        assert second["status"] == "answered"
        c.post("/explain", json={"loan_id": MODEL_1})
        assert len(llm.calls["explain"]) == 2  # the third ask came from the cache
