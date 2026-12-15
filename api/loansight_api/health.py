"""``/health``: the serving file, S3, SQLite and the LLM, each checked cheaply on every call.

- ``serving_file``: a release is loaded and answers a query. If not, ``status`` is ``down`` (HTTP 503).
- ``s3``: ``HeadBucket`` on the bucket (``LOANSIGHT_S3_BUCKET``, else the pointer's). Left out when
  neither is set, as in dev and tests with the fixture.
- ``sqlite``: the database opens and answers a query; ``restored`` when it was rebuilt from the S3
  backup at startup, ``error`` also when that restore failed. ``last_backup_at``: the newest copy in S3.
- ``llm``: which provider keys are set, without calling a model: OpenAI or Groq -> ``ok``, OpenRouter only ->
  ``fallback``, none -> ``unavailable`` (the agents then return their template answers).

Any check other than the serving file failing makes ``status`` ``degraded``: the app can still show data.
"""

from __future__ import annotations

import logging
import sqlite3
from pathlib import Path

from loansight_api.backup import Backups
from loansight_api.config import Settings
from loansight_api.models import Health
from loansight_api.serving import ServingState

log = logging.getLogger(__name__)


def check_serving(state: ServingState) -> tuple[str, str | None]:
    live = state.current
    if live is None:
        return "missing", None
    try:
        live.cursor().execute("SELECT 1").fetchone()
    except Exception as exc:
        log.warning("serving file check failed: %s", exc)
        return "missing", live.pointer.live_release
    return "ok", live.pointer.live_release


def check_s3(state: ServingState) -> str | None:
    bucket = state.s3_bucket()
    if bucket is None:
        return None
    try:
        state.s3().head_bucket(Bucket=bucket)
    except Exception as exc:
        log.warning("S3 check failed on %s: %s", bucket, exc)
        return "unreachable"
    return "ok"


def check_sqlite(settings: Settings) -> str:
    path = Path(settings.sqlite_path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(path, timeout=2)
        try:
            con.execute("SELECT count(*) FROM sqlite_master").fetchone()
        finally:
            con.close()
    except Exception as exc:
        log.warning("SQLite check failed on %s: %s", path, exc)
        return "error"
    return "ok"


def check_llm(settings: Settings) -> str:
    def has(key) -> bool:
        return key is not None and bool(key.get_secret_value().strip())

    if has(settings.openai_api_key) or has(settings.groq_api_key):
        return "ok"
    if has(settings.openrouter_api_key):
        return "fallback"
    return "unavailable"


def health(state: ServingState, settings: Settings, backups: Backups) -> Health:
    serving_file, live_release = check_serving(state)
    s3 = check_s3(state)
    sqlite = check_sqlite(settings)
    if backups.restore_failed:
        sqlite = "error"
    elif sqlite == "ok" and backups.restored:
        sqlite = "restored"
    llm = check_llm(settings)
    if serving_file != "ok":
        status = "down"
    elif s3 == "unreachable" or sqlite == "error" or llm == "unavailable":
        status = "degraded"
    else:
        status = "ok"
    return Health(
        status=status,
        live_release=live_release,
        serving_file=serving_file,
        s3=s3,
        sqlite=sqlite,
        last_backup_at=backups.last_backup_at.isoformat() if backups.last_backup_at else None,
        llm=llm,
    )
