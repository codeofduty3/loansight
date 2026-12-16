"""/ask and /explain in the API (issue P3): the agents behind X-API-Key, on the serving file the API has
loaded, through the real MCP server subprocess, with recorded LLM responses (``recorded_llm.py``)."""

from conftest import build_serving
from fastapi.testclient import TestClient
from recorded_llm import RecordedLLM, wait_for_the_token_limit
from test_serving import FakeS3

from loansight_ai.responses import AskResponse, ExplainResponse
from loansight_api.agents import ai_settings
from loansight_api.config import get_settings
from loansight_api.main import create_app

QUESTION = "How many loans are in each tier?"


def test_agents_need_the_api_key(client):
    assert client.post("/ask", json={"question": QUESTION}).status_code == 401
    assert client.post("/explain", json={"loan_id": "L10"}).status_code == 401


def test_ask_answers_from_the_serving_file(env, api_key, serving_root):
    with TestClient(create_app(agents_llm=RecordedLLM("ask"))) as client:
        sha = client.app.state.serving.current.pointer.sha256
        r = client.post("/ask", json={"question": QUESTION}, headers={"X-API-Key": api_key})
    body = r.json()
    assert r.status_code == 200
    assert r.headers["X-Trace-Id"] == body["trace_id"]
    AskResponse.model_validate(body)
    assert (body["status"], body["route"], body["grounded"]) == ("answered", "analyst", True)
    assert (body["release"], body["data_version"]) == ("2025-12", sha)
    assert sorted(body["rows"]) == [[1, 3], [2, 3], [3, 3], [4, 3]]


def test_explain_a_listed_loan(env, api_key):
    with TestClient(create_app(agents_llm=RecordedLLM("explain"))) as client:
        r = client.post("/explain", json={"loan_id": "L10"}, headers={"X-API-Key": api_key})
        missing = client.post("/explain", json={"loan_id": "L99"}, headers={"X-API-Key": api_key})
    body = r.json()
    assert r.status_code == 200
    ExplainResponse.model_validate(body)
    ex = body["explanation"]
    assert (ex["loan_id"], ex["release"], ex["tier"], ex["order_source"]) == ("L10", "2025-12", 1, "rule")
    assert missing.status_code == 404


def test_agents_read_the_file_the_api_downloaded(env, tmp_path, api_key):
    """With an s3:// pointer, the agents answer from the file the API downloaded, and move to a new
    release with it."""
    bucket = tmp_path / "s3" / "loansight"
    build_serving(bucket, ["2025-06", "2025-12"])
    s3 = FakeS3(tmp_path / "s3")
    env.setenv("LOANSIGHT_SERVING_POINTER", "s3://lsbucket/loansight/serving/current.json")
    get_settings.cache_clear()
    headers = {"X-API-Key": api_key}
    with TestClient(create_app(agents_llm=RecordedLLM("ask_after_switch"), s3_client=lambda: s3)) as client:
        first = client.post("/ask", json={"question": QUESTION}, headers=headers).json()
        pointer = build_serving(bucket, ["2025-12", "2026-06"], model_version="2026-06_r1")
        assert client.app.state.serving.refresh() is True
        wait_for_the_token_limit()
        second = client.post("/ask", json={"question": QUESTION}, headers=headers).json()
    assert (first["status"], first["release"]) == ("answered", "2025-12")
    assert (second["status"], second["release"], second["data_version"]) == (
        "answered",
        "2026-06",
        pointer["sha256"],
    )
    assert len(s3.downloads) == 2  # the agents never downloaded the file themselves


def test_the_agents_do_not_take_the_api_gold_root(env, tmp_path):
    """LOANSIGHT_GOLD_ROOT is for /loans; the agents' MCP server can't read gold in S3."""
    env.setenv("LOANSIGHT_GOLD_ROOT", "s3://bucket/loansight/gold")
    get_settings.cache_clear()
    assert ai_settings(get_settings(), tmp_path / "current.json", tmp_path).gold_root is None
