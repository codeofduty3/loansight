"""Tell an API to read its serving pointer now (issue D7 follow-up: no wait for its 15-minute timer).

``run_export`` calls ``reload_api`` for staging once staging.json is written; ``serving_promote.promote``
calls it for production once production.json is written. The export has already succeeded by
then, so a failed reload is logged and the task still succeeds: the API reads the pointer on its own
timer and switches within one interval. An unset URL skips its call (the default, so a run without the
API's address and key works as before).
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

from loansight.config import Settings, get_settings

log = logging.getLogger(__name__)
TIMEOUT_SECONDS = 900  # the API downloads the file when it is new: about 1.5 GB at the moment


def reload_api(cfg: Settings | None = None, *, production: bool = False) -> dict[str, Any]:
    """POST the environment's reload URL with its key. Returns what happened; never raises.

    ``production=False`` is staging (``API_RELOAD_URL``, called after every export). ``production=True``
    is production (``API_RELOAD_PRODUCTION_URL``), called only when a release is promoted.
    """
    cfg = cfg or get_settings()
    url = cfg.api_reload_production_url if production else cfg.api_reload_url
    key = cfg.api_reload_production_key if production else cfg.api_reload_key
    name = "API_RELOAD_PRODUCTION_URL" if production else "API_RELOAD_URL"
    if not url:
        log.info("%s is not set: the API picks up the new file on its refresh timer", name)
        return {"status": "skipped"}
    try:
        response = httpx.post(
            url,
            headers={"X-API-Key": key},
            timeout=TIMEOUT_SECONDS,
        )
        response.raise_for_status()
    except httpx.HTTPError as exc:  # the secret never goes into the log: the URL and error only
        log.warning("API reload failed; it will switch on its refresh timer: %s", exc)
        return {"status": "failed", "error": str(exc)}
    body = response.json()
    log.info("API reload: changed=%s, serving release %s", body.get("changed"), body.get("live_release"))
    return {"status": "ok", **body}
