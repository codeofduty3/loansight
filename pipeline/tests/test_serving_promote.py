"""Promotion copies one exported release's pointer to serving/production.json (serving_promote.py)."""

import dataclasses
import sys
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src")]

from loansight import api_reload, serving_promote  # noqa: E402
from loansight.config import Settings  # noqa: E402

PROD_URL = "https://api.example.test/serving/reload"


def _cfg(**overrides) -> Settings:
    return dataclasses.replace(Settings(), **overrides)


def _k(name: str) -> str:
    """The S3 key the code writes for a serving-folder name, through the same settings."""
    return _cfg(s3_bucket="b").path("serving", name)


def _pointer(release: str, **overrides) -> dict:
    body = {
        "live_release": release,
        "served_releases": [release],
        "path": f"serving/{release}/loansight.duckdb",
    }
    body.update(overrides)
    return body


@pytest.fixture
def store(monkeypatch):
    """An in-memory S3: keys map to JSON bodies."""
    objects: dict[str, dict] = {}

    def get_json(cfg, key):
        return objects.get(key)

    def put_json(cfg, key, obj):
        objects[key] = obj
        return key

    monkeypatch.setattr(serving_promote.storage, "get_json", get_json)
    monkeypatch.setattr(serving_promote.storage, "put_json", put_json)
    return objects


def test_promote_copies_the_release_pointer_to_production(store, monkeypatch):
    cfg = _cfg(s3_bucket="b", api_reload_production_url=PROD_URL, api_reload_production_key="k")
    store[_k("2026-06/pointer.json")] = _pointer("2026-06")
    store[_k("2026-09/pointer.json")] = _pointer("2026-09")
    posts = []

    def fake_post(url, headers, timeout):
        posts.append((url, headers["X-API-Key"]))
        return httpx.Response(
            200, json={"changed": True, "live_release": "2026-06"}, request=httpx.Request("POST", url)
        )

    monkeypatch.setattr(api_reload.httpx, "post", fake_post)
    result = serving_promote.promote("2026-06", cfg)

    assert store[_k("production.json")] == _pointer("2026-06")
    assert store[_k("2026-09/pointer.json")] == _pointer("2026-09")  # other builds untouched
    assert _k("staging.json") not in store  # promote never writes staging's pointer
    assert posts == [(PROD_URL, "k")]
    assert result["reload"]["status"] == "ok"


def test_promote_refuses_a_release_that_was_never_exported(store):
    with pytest.raises(RuntimeError, match="no serving file was built for 2026-03"):
        serving_promote.promote("2026-03", _cfg(s3_bucket="b"))
    assert _k("production.json") not in store


def test_promote_refuses_a_pointer_for_another_release(store):
    store[_k("2026-06/pointer.json")] = _pointer("2026-03")
    with pytest.raises(RuntimeError, match="refusing to promote"):
        serving_promote.promote("2026-06", _cfg(s3_bucket="b"))
    assert _k("production.json") not in store


def test_promote_still_succeeds_when_the_reload_fails(store, monkeypatch):
    store[_k("2026-06/pointer.json")] = _pointer("2026-06")

    def down(url, headers, timeout):
        raise httpx.ConnectError("refused", request=httpx.Request("POST", url))

    monkeypatch.setattr(api_reload.httpx, "post", down)
    result = serving_promote.promote("2026-06", _cfg(s3_bucket="b", api_reload_production_url=PROD_URL))
    assert result["reload"]["status"] == "failed"
    assert store[_k("production.json")] == _pointer("2026-06")


def test_production_reload_skipped_without_its_url(monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("no request without API_RELOAD_PRODUCTION_URL")

    monkeypatch.setattr(api_reload.httpx, "post", boom)
    assert api_reload.reload_api(_cfg(api_reload_url=PROD_URL), production=True) == {"status": "skipped"}


def test_staging_reload_does_not_touch_production_url(monkeypatch):
    seen = []

    def fake_post(url, headers, timeout):
        seen.append(url)
        return httpx.Response(200, json={}, request=httpx.Request("POST", url))

    monkeypatch.setattr(api_reload.httpx, "post", fake_post)
    cfg = _cfg(
        api_reload_url="https://staging.example.test/serving/reload", api_reload_production_url=PROD_URL
    )
    api_reload.reload_api(cfg)
    assert seen == ["https://staging.example.test/serving/reload"]
