"""Promote a built release to production: production gets its own copy of the data, then its pointer.

Staging and production used to share one set of gold, silver and serving files. Now production has
its own folder, ``cfg.production_root`` (``loansight/production/``), and only promotion writes to it:

1. ``storage.sync_prefix`` copies gold and silver from staging to production on S3's side. Objects
   already there with the same ETag are skipped, so a later promotion copies only what changed. Nothing
   is deleted, so releases production already lists stay.
2. The release's serving file is copied the same way.
3. ``serving/production.json`` is written last, so production never names a file that isn't there.
4. Production's API is asked to reload (``API_RELOAD_PRODUCTION_URL``). That is best effort: without
   it production switches on its 15-minute timer.

The release's pointer is ``serving/{release}/pointer.json``. Builds before that file existed have
only ``serving/staging.json``; it is used when it names the same release (the first promotion).
"""

from __future__ import annotations

import logging
from typing import Any

from loansight import storage
from loansight.api_reload import reload_api
from loansight.config import Settings, get_settings

log = logging.getLogger(__name__)

PRODUCTION_POINTER = "production.json"
STAGING_POINTER = "staging.json"
COPIED_TREES = ("gold", "silver")


def _pointer_for(release: str, cfg: Settings) -> dict[str, Any] | None:
    pointer = storage.get_json(cfg, cfg.path("serving", release, "pointer.json"))
    if pointer is None:
        staging = storage.get_json(cfg, cfg.path("serving", STAGING_POINTER))
        if staging is not None and staging.get("live_release") == release:
            pointer = staging
    return pointer


def promote(release: str, cfg: Settings | None = None) -> dict[str, Any]:
    """Make ``release`` the production release. Raises when it was never built or names another release."""
    cfg = cfg or get_settings()
    pointer = _pointer_for(release, cfg)
    if pointer is None:
        raise RuntimeError(f"no serving file was built for {release}: run its export first")
    if pointer.get("live_release") != release:
        raise RuntimeError(
            f"the pointer for {release} names {pointer.get('live_release')}; refusing to promote it"
        )

    copies = {
        name: storage.sync_prefix(cfg, cfg.path(name), f"{cfg.production_root}/{name}")
        for name in COPIED_TREES
    }
    serving_file = pointer["path"]  # relative to the folder that holds serving/, the same on both sides
    storage.copy_object(cfg, cfg.path(serving_file), f"{cfg.production_root}/{serving_file}")
    storage.put_json(cfg, f"{cfg.production_root}/serving/{PRODUCTION_POINTER}", pointer)
    log.info("production serves release %s (%s); copied %s", release, pointer.get("sha256", "")[:12], copies)

    reload = reload_api(cfg, production=True)
    return {"release": release, "pointer": pointer, "copies": copies, "reload": reload}
