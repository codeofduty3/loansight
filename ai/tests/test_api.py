"""API contract tests (C4). One test runs the real MCP stdio subprocess end to end."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from loansight_ai.agents.data_client import LocalDataClient, MCPDataClient
from loansight_ai.api.routes import create_app
from loansight_ai.api.service import AIService
from loansight_ai.mcp_server.service import DataService
from tests.fakes import FakeLLM, HashEmbedder, build_environment, first_row_answer
from tests.test_agents import ANALYST, GOOD_SQL, PROFILE, citing_explanation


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


def test_score_contract(client):
    r = client.post("/score", json=PROFILE)
    assert r.status_code == 200
    assert r.headers["X-Trace-Id"]
    body = r.json()
    assert 0 < body["pd_calibrated"] < 1
    assert 1 <= body["risk_decile"] <= 10
    assert len(body["drivers"]) == 5
    assert body["disclaimer"].startswith("Analytics only")
    assert set(body["defaults_applied"]) >= {"occupancy_status", "orig_loan_term"}


def test_score_validation(client):
    assert client.post("/score", json={**PROFILE, "credit_score": 900}).status_code == 422
    assert client.post("/score", json={**PROFILE, "loan_purpose": "Z"}).status_code == 422
    assert client.post("/score", json={**PROFILE, "ssn": "123"}).status_code == 422  # extra fields forbidden


def test_ask_contract(client):
    r = client.post("/ask", json={"question": "What is the default rate by quarter?"})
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
    body = client.post("/explain", json={"profile": PROFILE}).json()
    assert body["status"] == "answered"
    assert body["score"]["risk_decile"] >= 1
    assert body["explanation"]["summary"]
    assert all(c["url"].startswith("https://selling-guide.fanniemae.com") for c in body["citations"])


def test_explain_requires_exactly_one_input(client):
    assert client.post("/explain", json={}).status_code == 422
    assert client.post("/explain", json={"profile": PROFILE, "loan_id": "1"}).status_code == 422


def test_health_and_graph(client):
    h = client.get("/health").json()
    assert h["mcp"] == "ok"
    assert h["model_version"]
    assert h["guidance_corpus"] == "test"
    assert "plan_sql" in client.get("/ai/graph").text


def test_real_mcp_subprocess_end_to_end(settings):
    """Spawns `python -m loansight_ai.mcp_server` over stdio, exactly as in production."""
    llm = FakeLLM({"route": [ANALYST], "plan_sql": [GOOD_SQL], "narrate": [first_row_answer]})
    data = MCPDataClient(
        env={"LOANSIGHT_VAR_DIR": str(settings.var_dir), "LOANSIGHT_RAG_DIR": str(settings.rag_dir)}
    )
    svc = AIService(settings, llm=llm, data=data)
    with TestClient(create_app(svc)) as c:
        assert "run_sql" in data.tools
        assert "search_guidance" in data.tools
        body = c.post("/ask", json={"question": "default rate by quarter"}).json()
        assert body["status"] == "answered"
        assert body["row_count"] == 2
        assert c.get("/health").json()["mcp"] == "ok"
