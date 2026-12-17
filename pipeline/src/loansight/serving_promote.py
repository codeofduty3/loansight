"""Promote a built release to production: production's API reads only what this writes.

``run_export`` builds a serving file for every release and keeps its pointer under
``serving/{release}/pointer.json``; staging's API follows the newest build through
``serving/staging.json``. Production reads ``serving/production.json``, which only ``promote``
writes, so a test build never reaches production on its own.

``promote`` copies one release's pointer there (the file it names is already in S3 and was
checked by ``check_duckdb`` at export), then tells production's API to read it now
(``api_reload.reload_api(production=True)``). The reload is best effort: without it production
switches on its 15-minute timer.
"""

from __future__ import annotations

import logging
from typing import Any

from loansight import storage
from loansight.api_reload import reload_api
from loansight.config import Settings, get_settings

log = logging.getLogger(__name__)

PRODUCTION_POINTER = "production.json"


def promote(release: str, cfg: Settings | None = None) -> dict[str, Any]:
    """Make ``release`` the production release. Raises when that release was never exported."""
    cfg = cfg or get_settings()
    pointer = storage.get_json(cfg, cfg.path("serving", release, "pointer.json"))
    if pointer is None:
        raise RuntimeError(f"no serving file was built for {release}: run its export first")
    if pointer.get("live_release") != release:
        raise RuntimeError(
            f"the pointer for {release} names {pointer.get('live_release')}; refusing to promote it"
        )
    storage.put_json(cfg, cfg.path("serving", PRODUCTION_POINTER), pointer)
    log.info("production serves release %s (%s)", release, pointer.get("sha256", "")[:12])
    reload = reload_api(cfg, production=True)
    return {"release": release, "pointer": pointer, "reload": reload}
