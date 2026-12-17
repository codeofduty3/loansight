"""Tell the API to read serving/current.json now (issue D7 follow-up: no wait for its 15-minute timer).

``run_export`` calls ``reload_api`` once the pointer is written. The export has already succeeded by
then, so a failed reload is logged and the task still succeeds: the API reads the pointer on its own
timer and switches within one interval. Unset ``API_RELOAD_URL`` skips the call (the default, so a
run without the API's address and key works as before).
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

from loansight.config import Settings, get_settings

log = logging.getLogger(__name__)
TIMEOUT_SECONDS = 900  # the API downloads the file when it is new: about 1.5 GB at the moment


def reload_api(cfg: Settings | None = None) -> dict[str, Any]:
    """POST ``{API_RELOAD_URL}`` with the API key. Returns what happened; never raises."""
    cfg = cfg or get_settings()
    if not cfg.api_reload_url:
        log.info("API_RELOAD_URL is not set: the API picks up the new file on its refresh timer")
        return {"status": "skipped"}
    try:
        response = httpx.post(
            cfg.api_reload_url,
            headers={"X-API-Key": cfg.api_reload_key},
            timeout=TIMEOUT_SECONDS,
        )
        response.raise_for_status()
    except httpx.HTTPError as exc:  # the secret never goes into the log: the URL and error only
        log.warning("API reload failed; it will switch on its refresh timer: %s", exc)
        return {"status": "failed", "error": str(exc)}
    body = response.json()
    log.info("API reload: changed=%s, serving release %s", body.get("changed"), body.get("live_release"))
    return {"status": "ok", **body}
