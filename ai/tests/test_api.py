"""API contract tests (C4). One test runs the real MCP stdio subprocess end to end."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from loansight_ai.agents.data_client import LocalDataClient, MCPDataClient
from loansight_ai.api.routes import create_app
from loansight_ai.api.service import AIService
from loansight_ai.mcp_server.service import DataService
from tests.fakes import FakeLLM, HashEmbedder, build_environment, first_row_answer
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


def _riskiest_loan(settings) -> str:
    service = DataService(settings, embedder=HashEmbedder())
    return service.run_sql("SELECT loan_id FROM loan_scores ORDER BY pd_calibrated DESC LIMIT 1")["rows"][0][
        0
    ]


def test_explain_contract(client, settings):
    r = client.post("/explain", json={"loan_id": _riskiest_loan(settings)})
    body = r.json()
    assert r.status_code == 200
    assert r.headers["X-Trace-Id"]
    assert body["status"] == "answered"
    assert body["score"]["risk_decile"] == 10
    assert body["score"]["model_version"] == "test-model"
    assert len(body["score"]["drivers"]) == 3
    assert body["score"]["disclaimer"].startswith("Analytics only")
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
        assert set(data.tools) == {
            "get_loan",
            "search_guidance",
            "list_tables",
            "describe_table",
            "schema_overview",
            "run_sql",
        }  # the six tools of proposal 5.5; no score_loan
        body = c.post("/ask", json={"question": "default rate by quarter"}).json()
        assert body["status"] == "answered"
        assert body["row_count"] == 2
        assert c.get("/health").json()["mcp"] == "ok"
