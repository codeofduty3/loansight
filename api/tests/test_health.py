import pytest
from fastapi.testclient import TestClient

from loansight_api.config import get_settings
from loansight_api.main import create_app


def _health(env, **overrides):
    for name, value in overrides.items():
        if value is None:
            env.delenv(name, raising=False)
        else:
            env.setenv(name, value)
    get_settings.cache_clear()
    with TestClient(create_app()) as c:
        return c.get("/health")


def test_health_needs_no_key_and_reports_every_check(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "live_release": "2025-12",
        "serving_file": "ok",
        "sqlite": "ok",
        "llm": "ok",
    }


@pytest.mark.parametrize(
    ("openai", "groq", "openrouter", "llm", "status"),
    [
        ("sk-test", None, None, "ok", "ok"),
        (None, "gsk-test", None, "ok", "ok"),
        (None, None, "sk-or-test", "fallback", "ok"),
        ("  ", None, "sk-or-test", "fallback", "ok"),
        (None, None, None, "unavailable", "degraded"),
    ],
)
def test_llm_status_follows_the_provider_keys(env, openai, groq, openrouter, llm, status):
    body = _health(env, OPENAI_API_KEY=openai, GROQ_API_KEY=groq, OPENROUTER_API_KEY=openrouter).json()
    assert (body["llm"], body["status"]) == (llm, status)


def test_sqlite_error_degrades(env, tmp_path):
    (tmp_path / "is_a_dir").mkdir()
    body = _health(env, LOANSIGHT_SQLITE_PATH=str(tmp_path / "is_a_dir")).json()
    assert (body["sqlite"], body["status"]) == ("error", "degraded")


def test_no_serving_file_is_down_with_503(env, tmp_path):
    response = _health(env, LOANSIGHT_SERVING_POINTER=str(tmp_path / "nowhere" / "current.json"))
    assert response.status_code == 503
    assert response.json()["status"] == "down"
    assert response.json()["serving_file"] == "missing"
    assert "live_release" not in response.json()
