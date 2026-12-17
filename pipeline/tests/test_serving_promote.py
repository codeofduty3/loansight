"""Promotion copies gold, silver and the serving file to production's folder, then writes its pointer."""

import dataclasses
import sys
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src")]

from loansight import api_reload, serving_promote, storage  # noqa: E402
from loansight.config import Settings  # noqa: E402

PROD_URL = "https://api.example.test/serving/reload"


def _cfg(**overrides) -> Settings:
    return dataclasses.replace(Settings(), s3_bucket="b", s3_root="loansight", **overrides)


def _pointer(release: str, **overrides) -> dict:
    body = {
        "live_release": release,
        "served_releases": [release],
        "path": f"serving/{release}/loansight.duckdb",
    }
    body.update(overrides)
    return body


class FakeS3:
    """Enough of boto3's client for the sync helper: list (paginated), copy_object."""

    def __init__(self, objects: dict[str, str]):
        self.objects = dict(objects)  # key -> ETag
        self.copies: list[tuple[str, str]] = []

    def get_paginator(self, name):
        assert name == "list_objects_v2"
        fake = self

        class Paginator:
            def paginate(self, Bucket, Prefix):
                contents = [
                    {"Key": k, "ETag": e} for k, e in sorted(fake.objects.items()) if k.startswith(Prefix)
                ]
                yield {"Contents": contents} if contents else {}

        return Paginator()

    def copy_object(self, Bucket, Key, CopySource):
        src = CopySource["Key"]
        self.copies.append((src, Key))
        self.objects[Key] = self.objects[src]


@pytest.fixture
def store(monkeypatch):
    """An in-memory JSON store standing in for S3 objects the promote step reads and writes."""
    objects: dict[str, dict] = {}
    monkeypatch.setattr(storage, "get_json", lambda cfg, key: objects.get(key))
    monkeypatch.setattr(storage, "put_json", lambda cfg, key, obj: objects.__setitem__(key, obj) or key)
    return objects


@pytest.fixture
def copies(monkeypatch):
    """Record the data copies instead of running them."""
    calls: list[tuple] = []

    def sync(cfg, src, dst, workers=16):
        calls.append(("sync", src, dst))
        return {"copied": 1, "unchanged": 0}

    def copy_one(cfg, src, dst):
        calls.append(("copy", src, dst))
        return dst

    monkeypatch.setattr(serving_promote.storage, "sync_prefix", sync)
    monkeypatch.setattr(serving_promote.storage, "copy_object", copy_one)
    return calls


def test_promote_copies_the_data_then_writes_production_pointer(store, copies, monkeypatch):
    cfg = _cfg(api_reload_production_url=PROD_URL, api_reload_production_key="k")
    store["loansight/serving/2026-06/pointer.json"] = _pointer("2026-06")
    store["loansight/serving/2026-09/pointer.json"] = _pointer("2026-09")
    posts = []

    def fake_post(url, headers, timeout):
        posts.append((url, headers["X-API-Key"]))
        return httpx.Response(200, json={"changed": True}, request=httpx.Request("POST", url))

    monkeypatch.setattr(api_reload.httpx, "post", fake_post)
    result = serving_promote.promote("2026-06", cfg)

    assert ("sync", "loansight/gold", "loansight/production/gold") in copies
    assert ("sync", "loansight/silver", "loansight/production/silver") in copies
    assert (
        "copy",
        "loansight/serving/2026-06/loansight.duckdb",
        "loansight/production/serving/2026-06/loansight.duckdb",
    ) in copies
    assert store["loansight/production/serving/production.json"] == _pointer("2026-06")
    assert (
        "loansight/production/serving/2026-09/pointer.json" not in store
    )  # only the promoted release is written
    assert posts == [(PROD_URL, "k")]
    assert result["reload"]["status"] == "ok"


def test_data_is_copied_before_the_production_pointer_is_written(store, monkeypatch):
    store["loansight/serving/2026-06/pointer.json"] = _pointer("2026-06")
    order: list[str] = []
    monkeypatch.setattr(
        serving_promote.storage, "sync_prefix", lambda cfg, s, d, workers=16: order.append("sync") or {}
    )
    monkeypatch.setattr(serving_promote.storage, "copy_object", lambda cfg, s, d: order.append("copy") or d)

    def put(cfg, key, obj):
        order.append("pointer")
        return key

    monkeypatch.setattr(serving_promote.storage, "put_json", put)
    serving_promote.promote("2026-06", _cfg())
    assert order == ["sync", "sync", "copy", "pointer"]


def test_first_promotion_falls_back_to_the_staging_pointer(store, copies):
    # Builds before per-release pointers have only serving/staging.json; it is used when it names the release.
    store["loansight/serving/staging.json"] = _pointer("2026-06")
    serving_promote.promote("2026-06", _cfg())
    assert store["loansight/production/serving/production.json"] == _pointer("2026-06")


def test_promote_refuses_a_release_that_was_never_built(store, copies):
    with pytest.raises(RuntimeError, match="no serving file was built for 2026-03"):
        serving_promote.promote("2026-03", _cfg())
    assert copies == []
    assert not any(k.endswith("production.json") for k in store)


def test_promote_refuses_a_pointer_for_another_release(store, copies):
    store["loansight/serving/2026-06/pointer.json"] = _pointer("2026-03")
    with pytest.raises(RuntimeError, match="refusing to promote"):
        serving_promote.promote("2026-06", _cfg())
    assert copies == []


def test_promote_still_succeeds_when_the_reload_fails(store, copies, monkeypatch):
    store["loansight/serving/2026-06/pointer.json"] = _pointer("2026-06")

    def down(url, headers, timeout):
        raise httpx.ConnectError("refused", request=httpx.Request("POST", url))

    monkeypatch.setattr(api_reload.httpx, "post", down)
    result = serving_promote.promote("2026-06", _cfg(api_reload_production_url=PROD_URL))
    assert result["reload"]["status"] == "failed"
    assert store["loansight/production/serving/production.json"] == _pointer("2026-06")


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


def test_production_root_sits_under_the_lake_root():
    assert _cfg().production_root == "loansight/production"


def test_sync_copies_new_and_changed_and_skips_the_rest():
    fake = FakeS3(
        {
            "loansight/gold/a/x.parquet": "e1",  # unchanged on production
            "loansight/gold/a/y.parquet": "e2",  # changed
            "loansight/gold/b/z.parquet": "e3",  # new
            "loansight/gold/_tmp/t.parquet": "e4",  # scratch: never copied
            "loansight/production/gold/a/x.parquet": "e1",
            "loansight/production/gold/a/y.parquet": "old",
            "loansight/production/gold/a/stale.parquet": "e9",  # gone from staging: kept, not deleted
        }
    )
    import loansight.storage as s

    real = s.client
    s.client = lambda cfg: fake
    try:
        result = storage.sync_prefix(_cfg(), "loansight/gold", "loansight/production/gold", workers=2)
    finally:
        s.client = real
    assert result == {"copied": 2, "unchanged": 1}
    assert sorted(fake.copies) == [
        ("loansight/gold/a/y.parquet", "loansight/production/gold/a/y.parquet"),
        ("loansight/gold/b/z.parquet", "loansight/production/gold/b/z.parquet"),
    ]
    assert fake.objects["loansight/production/gold/a/stale.parquet"] == "e9"
