"""Manifests: one JSON per ingested file/year in S3, recording what was loaded.

Layout under s3://<bucket>/<prefix>/_manifests/:
  fannie_mae/<quarter>.json                     latest ingested release of that quarter
  fannie_mae/history/<quarter>/<release>.json   every release ever ingested
  hmda/<year>.json                              latest ingested version of that year
  hmda/history/<year>/<version>.json

The watcher sensors compare the source's current versions with these files, so
the manifests double as the "already loaded" state. Nothing else is needed.
"""
from __future__ import annotations

from datetime import datetime, timezone

from loansight import storage
from loansight.config import Settings


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _latest_key(cfg: Settings, source: str, item: str) -> str:
    return cfg.key("_manifests", source, f"{item}.json")


def _history_key(cfg: Settings, source: str, item: str, version: str) -> str:
    return cfg.key("_manifests", source, "history", item, f"{version}.json")


def read_latest(cfg: Settings, source: str, item: str) -> dict | None:
    return storage.get_json(cfg, _latest_key(cfg, source, item))


def write(cfg: Settings, source: str, item: str, version: str, body: dict) -> str:
    body = {**body, "source": source, "item": item, "version": version, "written_at": now_iso()}
    storage.put_json(cfg, _history_key(cfg, source, item, version), body)
    return storage.put_json(cfg, _latest_key(cfg, source, item), body)
