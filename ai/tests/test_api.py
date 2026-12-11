"""API contract tests (C4). One test runs the real MCP stdio subprocess end to end."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from loansight_ai.agents.data_client import LocalDataClient, MCPDataClient
from loansight_ai.api.routes import create_app
from loansight_ai.api.service import AIService, mcp_env
from loansight_ai.mcp_server.service import DataService
from tests.fakes import FakeLLM, HashEmbedder, build_environment, first_row_answer
from tests.serving_fake import LIVE, MODEL_1, MODEL_VERSION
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
    svc = AIService(settings, llm=llm, data=LocalDataClient(DataService(settings, embedder=HashEmbedder())))
    with TestClient(create_app(svc)) as c:
        yield c


def test_score_endpoint_is_gone(client):
    assert client.post("/score", json={"credit_score": 700}).status_code in (404, 405)


def test_ask_contract(client):
    r = client.post("/ask", json={"question": "How many active loans are there by state?"})
    body = r.json()
    assert r.status_code == 200
    assert body["status"] == "answered"
    assert body["grounded"] is True
    assert body["sql"].startswith("SELECT")
    assert body["row_count"] == 2
    assert body["data_version"]


def test_ask_refusal(client):
    body = client.post("/ask", json={"question": "Default rate for Hispanic borrowers?"}).json()
    assert body["status"] == "refused"
    assert body["sql"] is None


def test_explain_contract(client):
    r = client.post("/explain", json={"loan_id": MODEL_1})
    body = r.json()
    assert r.status_code == 200
    assert r.headers["X-Trace-Id"]
    assert body["status"] == "answered"
    assert (body["flag"]["tier"], body["flag"]["order_source"]) == (4, "model")
    assert body["flag"]["release"] == LIVE
    assert [d["label"] for d in body["flag"]["drivers"]] == ["DTI 49%", "Credit score 661", "LTV 95%"]
    assert body["flag"]["disclaimer"].startswith("Analytics only")
    assert body["data_version"]
    assert body["explanation"]["summary"]
    assert all(c["url"].startswith("https://selling-guide.fanniemae.com") for c in body["citations"])


def test_explain_takes_a_loan_id_only(client):
    assert client.post("/explain", json={}).status_code == 422
    profile = {"credit_score": 640, "orig_ltv": 95, "dti": 45}
    assert client.post("/explain", json={"profile": profile}).status_code == 422
    assert client.post("/explain", json={"loan_id": "1", "profile": profile}).status_code == 422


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
