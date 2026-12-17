"""After export_serving writes the pointer, the API is told to read it now (api_reload.py)."""

import dataclasses
import logging
import sys
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src")]

from loansight import api_reload  # noqa: E402
from loansight.config import Settings  # noqa: E402

URL = "https://api.example.test/serving/reload"


def _resp(status, json):
    return httpx.Response(status, json=json, request=httpx.Request("POST", URL))


def _cfg(**overrides) -> Settings:
    base = Settings()
    return dataclasses.replace(base, **overrides)


def test_skipped_without_a_url(monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("no request without API_RELOAD_URL")

    monkeypatch.setattr(api_reload.httpx, "post", boom)
    assert api_reload.reload_api(_cfg(api_reload_url="")) == {"status": "skipped"}


def test_posts_with_the_key_and_returns_the_answer(monkeypatch):
    seen = {}

    def fake_post(url, headers, timeout):
        seen.update(url=url, headers=headers, timeout=timeout)
        return _resp(200, {"changed": True, "live_release": "2026-06", "sha256": "abc"})

    monkeypatch.setattr(api_reload.httpx, "post", fake_post)
    result = api_reload.reload_api(_cfg(api_reload_url=URL, api_reload_key="secret"))

    assert seen["url"] == URL
    assert seen["headers"] == {"X-API-Key": "secret"}
    assert seen["timeout"] == api_reload.TIMEOUT_SECONDS
    assert result == {"status": "ok", "changed": True, "live_release": "2026-06", "sha256": "abc"}


@pytest.mark.parametrize(
    "response",
    [_resp(503, {"detail": "bad pointer"}), _resp(401, {"detail": "key"})],
)
def test_a_refused_reload_is_logged_and_never_raises(monkeypatch, caplog, response):
    monkeypatch.setattr(api_reload.httpx, "post", lambda *a, **k: response)
    caplog.set_level(logging.WARNING, logger="loansight.api_reload")

    result = api_reload.reload_api(_cfg(api_reload_url=URL, api_reload_key="secret-key"))

    assert result["status"] == "failed"
    assert "secret-key" not in caplog.text  # the key is never logged
    assert any("API reload failed" in r.message for r in caplog.records)


def test_a_connection_error_is_logged_and_never_raises(monkeypatch):
    def down(*args, **kwargs):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(api_reload.httpx, "post", down)
    assert api_reload.reload_api(_cfg(api_reload_url=URL, api_reload_key="k"))["status"] == "failed"
