"""Which release months the fannie_backfill DAG replays (D7, #19).

The backfill (proposal 5.3, "Backfill"; docs/operations.md) loads silver from
the live release, then replays every past release month, oldest first: each
replay is a fannie_release run with the `release` param set, which builds that
month's gold tables (and, once D7 wires them, its risk scores and export).
Oldest first matters: a release's gold run refreshes the outcome windows of
the four releases before it, so those must already exist.

This module holds the plan so it can be tested without Airflow:
quarter_ends() lists every month the DAG has a task for, and plan() picks the
ones a run replays from its from_month / to_month params.
"""

from __future__ import annotations

import re

from loansight import storage
from loansight.config import Settings
from loansight.release import LATEST_KEY

QUARTER_END = re.compile(r"\d{4}-(03|06|09|12)")


def quarter_end(quarter: str) -> str:
    """'2019Q1' -> '2019-03': the release month a quarter's data runs up to."""
    year, q = int(quarter[:4]), int(quarter[-1])
    return f"{year:04d}-{q * 3:02d}"


def quarter_ends(quarters: list[str]) -> list[str]:
    """Every quarter-end month of the configured quarters, oldest first."""
    return sorted({quarter_end(q) for q in quarters})


def newest_ingested_month(cfg: Settings) -> str | None:
    """The quarter-end of the newest quarter in the ingested release's manifest
    (manifests/latest.json -> manifests/{release}.json), or None before the
    first release is loaded."""
    latest = storage.get_json(cfg, cfg.path(LATEST_KEY))
    if not latest or not latest.get("manifest"):
        return None
    manifest = storage.get_json(cfg, cfg.path(latest["manifest"])) or {}
    quarters = [q["quarter"] for q in manifest.get("quarters", [])]
    return quarter_end(max(quarters)) if quarters else None


def plan(cfg: Settings, from_month: str = "", to_month: str = "") -> dict:
    """The months to replay, oldest first.

    from_month defaults to the first quarter-end (2019-03) and to_month to the
    newest month in silver. A month past the newest in silver has no data to
    build, so asking for one fails here rather than in the Spark job.
    """
    every = quarter_ends(cfg.fannie_quarters)
    newest = newest_ingested_month(cfg)
    if newest is None:
        raise RuntimeError("No release is loaded (manifests/latest.json is missing): load silver first")
    start = (from_month or "").strip() or every[0]
    end = (to_month or "").strip() or newest
    for name, month in (("from_month", start), ("to_month", end)):
        if not QUARTER_END.fullmatch(month):
            raise ValueError(f"{name} {month!r} is not a quarter-end month like 2019-03")
    if end > newest:
        raise ValueError(f"to_month {end} is past the newest month in silver ({newest})")
    if start > end:
        raise ValueError(f"from_month {start} is after to_month {end}")
    months = [m for m in every if start <= m <= end]
    return {"from_month": start, "to_month": end, "months": months}


def risk_range(planned: dict) -> dict | None:
    """The releases risk_backfill runs after the gold replay: the planned months
    from FIRST_SERVED_RELEASE on (the list and the model start there; earlier
    months are training history only). None when the plan ends before it."""
    from loansight_common.schemas import FIRST_SERVED_RELEASE

    start = max(planned["from_month"], FIRST_SERVED_RELEASE)
    end = planned["to_month"]
    if end < start:
        return None
    return {"start_release": start, "end_release": end}
