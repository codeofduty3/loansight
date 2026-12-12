"""What ``/releases`` and ``/model/registry`` return, read from the serving file.

Both are small (one row per served release, one per retrain), so the release list is built once when
a serving file is loaded and the registry is read per request.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

from loansight_api.models import ModelVersion, Release
from loansight_common.labels import OUTCOME_WINDOW_MONTHS, add_months
from loansight_common.releases import format_release, parse_release
from loansight_common.schemas import SERVING_TABLES, ServingPointer

REGISTRY = SERVING_TABLES["model_registry"]
PORTFOLIO = SERVING_TABLES["portfolio_summary"].name
WATCHLIST = SERVING_TABLES["watchlist"].name
# model_registry columns the API returns: ModelVersion's fields, in the spec's order.
REGISTRY_COLUMNS = tuple(ModelVersion.model_fields)


def model_release(model_version: str) -> str | None:
    """The release a model was trained for: ``"2026-06_r1"`` -> ``"2026-06"``; None if not that form."""
    prefix = model_version.split("_r", 1)[0]
    try:
        parse_release(prefix)
    except ValueError:
        return None
    return prefix


def _month(value: date | datetime) -> str:
    return format_release(value if isinstance(value, date) else value.date())


def build_releases(cur: Any, pointer: ServingPointer) -> list[Release]:
    """One :class:`Release` per served release, newest first.

    Only fields the file has values for are set, so the route can leave the rest out
    (``response_model_exclude_unset``); ``model_version`` and ``champion_decision`` are always set.
    """
    registry = cur.execute(
        f"SELECT model_version, promoted, decision FROM {REGISTRY.name} ORDER BY trained_at, model_version"  # noqa: S608
    ).fetchall()
    counts = {
        _month(r[0]): r[1:]
        for r in cur.execute(
            f"""SELECT release_month, sum(active_loans), sum(trouble_loans),
                       bool_or(outcome_status = 'so_far')
                FROM {PORTFOLIO} GROUP BY release_month"""  # noqa: S608
        ).fetchall()
    }
    # Per release and tier: the order sources (one, as every loan in a tier has the same) and
    # whether a model scored the release (pd_calibrated is null when none did).
    tiers: dict[str, dict[str, str]] = {}
    scored: dict[str, bool] = {}
    for month, tier, sources, n_scored in cur.execute(
        f"""SELECT release_month, tier, list(DISTINCT order_source ORDER BY order_source),
                   count(pd_calibrated)
            FROM {WATCHLIST} GROUP BY release_month, tier"""  # noqa: S608
    ).fetchall():
        release = _month(month)
        if len(sources) == 1:
            tiers.setdefault(release, {})[str(tier)] = sources[0]
        scored[release] = scored.get(release, False) or n_scored > 0

    out = []
    for release in reversed(pointer.served_releases):
        is_live = release == pointer.live_release
        in_use = None
        decision = None
        for version, promoted, row_decision in registry:
            trained_for = model_release(version)
            if trained_for is None or parse_release(trained_for) > parse_release(release):
                continue
            if promoted:
                in_use = version
            if trained_for == release:
                decision = row_decision
        # No probability means no model scored the release.
        model_version = (pointer.model_version if is_live else in_use) if scored.get(release) else None
        fields: dict[str, Any] = {
            "release": release,
            "is_live": is_live,
            "outcome_window_end": format_release(add_months(parse_release(release), OUTCOME_WINDOW_MONTHS)),
            "model_version": model_version,
            "champion_decision": decision,
        }
        if release in counts:
            active, trouble, open_window = counts[release]
            fields["active_loans"] = int(active)
            fields["trouble_loans"] = int(trouble)
            fields["outcome_status"] = "so_far" if open_window else "complete"
        else:
            fields["outcome_status"] = "so_far"
        if is_live:
            fields["outcome_status"] = "unknown"
        if release in tiers:
            fields["tier_order"] = dict(sorted(tiers[release].items()))
        out.append(Release(**fields))
    return out


def read_registry(cur: Any) -> list[ModelVersion]:
    """Every retrain, newest first."""
    cols = ", ".join(REGISTRY_COLUMNS)
    rows = cur.execute(
        f"SELECT {cols} FROM {REGISTRY.name} ORDER BY trained_at DESC, model_version DESC"  # noqa: S608
    ).fetchall()
    out = []
    for row in rows:
        rec = dict(zip(REGISTRY_COLUMNS, row, strict=True))
        rec["trained_at"] = rec["trained_at"].astimezone(UTC).isoformat().replace("+00:00", "Z")
        rec["train_releases"] = [_month(m) for m in rec["train_releases"]]
        rec["holdout_release"] = _month(rec["holdout_release"])
        out.append(ModelVersion(**rec))
    return out
