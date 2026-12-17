"""What ``/watchlist``, ``/watchlist/summary`` and ``/watchlist/movement`` return, read from the serving
file (issue P2).

The list is ``watchlist`` (rank, tier, order) joined to ``listed_loans`` (the loan's details) for one
release. Every query takes the release as a parameter; filters are bound, never pasted into the SQL.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass, fields
from typing import Any

from loansight_ai.mcp_server.labels import driver_label
from loansight_api.models import (
    Driver,
    Movement,
    MovementCell,
    Outcome,
    SummaryGroup,
    WatchlistPage,
    WatchlistRow,
    WatchlistSummary,
)
from loansight_common.labels import add_months
from loansight_common.releases import parse_release, previous_release
from loansight_common.schemas import (
    FROM_STATUSES,
    SERVICER_NOT_REPORTED,
    SERVING_TABLES,
    TIERS,
    TO_STATUSES,
    ColType,
)

WATCHLIST = SERVING_TABLES["watchlist"].name
LISTED_LOANS = SERVING_TABLES["listed_loans"]
PORTFOLIO = SERVING_TABLES["portfolio_summary"].name
MOVEMENT = SERVING_TABLES["list_movement"].name
CODE_LABELS = SERVING_TABLES["code_labels"].name
CODE_COLUMNS = frozenset(c.name for c in LISTED_LOANS.columns if c.type is ColType.CODE)
PAGE_SIZE = 100  # WatchlistPage.page_size in openapi.yaml

LIST_FROM = f"{WATCHLIST} w JOIN {LISTED_LOANS.name} l USING (loan_id, release_month)"
# The columns watchlist_row reads, from LIST_FROM
ROW_SELECT = """l.*, w.rank AS list_rank, w.tier AS list_tier, w.rank_in_tier AS list_rank_in_tier,
                w.order_source AS list_order_source, w.rule_rank_in_tier AS list_rule_rank_in_tier,
                w.reason AS list_reason,
                w.pd_calibrated AS list_pd_calibrated, w.change_since_previous AS list_change"""
# group_by -> its value on a listed loan, its value in portfolio_summary (None: portfolio_summary has no
# such column, so there are no active-loan counts), and its code_labels field (None: not a code).
GROUPS: dict[str, tuple[str, str | None, str | None]] = {
    "state": ("l.property_state", "property_state", None),
    "acq_year": ("left(l.acquisition_quarter, 4)", "CAST(acquisition_year AS VARCHAR)", None),
    "channel": ("l.channel", None, "channel"),
    "purpose": ("l.loan_purpose", None, "loan_purpose"),
    "msa": ("l.msa", "msa", None),
    # The servicer Fannie Mae reports (field 6); a blank one groups as SERVICER_NOT_REPORTED, as
    # portfolio_summary does. Only /portfolio/summary takes it: /watchlist/summary's enum omits it.
    "servicer": (f"coalesce(l.servicer, '{SERVICER_NOT_REPORTED}')", "servicer", None),
}
CSV_COLUMNS = (
    *(name for name in WatchlistRow.model_fields if name not in ("top_drivers", "outcome")),
    "top_drivers",
    *Outcome.model_fields,
)


@dataclass(frozen=True)
class ListFilters:
    """The ``/watchlist`` query filters; None means not filtered."""

    tier: int | None = None
    state: str | None = None
    acq_year: int | None = None
    channel: str | None = None
    purpose: str | None = None
    msa: str | None = None
    change: str | None = None
    from_status: str | None = None
    loan_id: str | None = None
    servicer: str | None = None

    def sql(self) -> tuple[str, list[Any]]:
        """`` AND ...`` clauses for the filters that are set, and their parameters."""
        columns = {
            "tier": "w.tier",
            "state": "l.property_state",
            "channel": "l.channel",
            "purpose": "l.loan_purpose",
            "msa": "l.msa",
            "change": "w.change_since_previous",
            "loan_id": "w.loan_id",
            "servicer": f"coalesce(l.servicer, '{SERVICER_NOT_REPORTED}')",
        }
        clauses, params = [], []
        for f in fields(self):
            value = getattr(self, f.name)
            if value is None:
                continue
            if f.name in columns:
                clauses.append(f"{columns[f.name]} = ?")
                params.append(value)
            elif f.name == "acq_year":
                clauses.append(f"{GROUPS['acq_year'][0]} = ?")
                params.append(str(value))
            elif value == "not_listed":  # from_status: the loan's status at the previous release
                clauses.append("w.previous_tier IS NULL")
            else:
                clauses.append("w.previous_tier = ?")
                params.append(int(value.removeprefix("tier_")))
        return "".join(f" AND {c}" for c in clauses), params


def code_labels(cur: Any) -> dict[str, dict[str, str]]:
    """``code_labels`` as {field: {code: text}}."""
    out: dict[str, dict[str, str]] = {}
    for field, code, label in cur.execute(f"SELECT field, code, label FROM {CODE_LABELS}").fetchall():  # noqa: S608
        out.setdefault(field, {})[code] = label
    return out


def records(cur: Any, sql: str, params: list[Any]) -> list[dict[str, Any]]:
    result = cur.execute(sql, params)
    names = [d[0] for d in result.description]
    return [dict(zip(names, row, strict=True)) for row in result.fetchall()]


def drivers(r: dict[str, Any], labels: dict[str, dict[str, str]]) -> list[Driver]:
    """A ``listed_loans`` row's ``top_drivers``, each labelled from the loan's own value."""
    out = []
    for d in r["top_drivers"] or []:
        feature, value = d["feature"], r.get(d["feature"])
        text = labels.get(feature, {}).get(value) if feature in CODE_COLUMNS else None
        out.append(
            Driver(feature=feature, label=driver_label(feature, value, text), contribution=d["contribution"])
        )
    return out


def watchlist_row(
    r: dict[str, Any], labels: dict[str, dict[str, str]], is_live: bool, queued: set[str]
) -> WatchlistRow:
    """A ``ROW_SELECT`` row as a ``WatchlistRow``; ``queued`` is the release's review queues."""
    late = r["months_since_last_late"]
    last_late = add_months(r["release_month"], -late).isoformat() if r["ever_late_3y"] else None
    row = WatchlistRow(
        loan_id=r["loan_id"],
        rank=r["list_rank"],
        tier=r["list_tier"],
        rank_in_tier=r["list_rank_in_tier"],
        order_source=r["list_order_source"],
        rule_rank_in_tier=r["list_rule_rank_in_tier"],
        reason=r["list_reason"],
        pd_calibrated=r["list_pd_calibrated"],
        top_drivers=drivers(r, labels),
        months_delinquent_now=r["months_delinquent_now"],
        last_late_month=last_late,
        credit_score=r["credit_score"],
        state=r["property_state"],
        loan_age=r["loan_age"],
        change_since_previous=r["list_change"],
        in_review_queue=r["loan_id"] in queued,
    )
    if not is_live:  # the live release's 12-month window hasn't started
        row.outcome = Outcome(
            default_next_12m=r["default_next_12m"], outcome=r["outcome"], outcome_status=r["outcome_status"]
        )
    return row


def read_watchlist(
    cur: Any, release: str, is_live: bool, filters: ListFilters, page: int | None, queued: set[str]
) -> tuple[WatchlistPage, list[WatchlistRow]]:
    """The loans matching ``filters`` in list order: one page of ``PAGE_SIZE``, or all when ``page`` is
    None (the CSV). ``queued`` is the loans in the release's review queues. Returns the page (``items``
    empty when ``page`` is None) and the rows."""
    month = parse_release(release)
    where, params = filters.sql()
    total = cur.execute(
        f"SELECT count(*) FROM {LIST_FROM} WHERE w.release_month = ?{where}",  # noqa: S608
        [month, *params],
    ).fetchone()[0]
    limit = "" if page is None else f" LIMIT {PAGE_SIZE} OFFSET {(page - 1) * PAGE_SIZE}"
    found = records(
        cur,
        f"""SELECT {ROW_SELECT}
            FROM {LIST_FROM} WHERE w.release_month = ?{where} ORDER BY w.rank{limit}""",  # noqa: S608
        [month, *params],
    )
    labels = code_labels(cur)
    rows = [watchlist_row(r, labels, is_live, queued) for r in found]
    tier_order = {
        str(tier): source
        for tier, source in cur.execute(
            f"SELECT tier, any_value(order_source) FROM {WATCHLIST} WHERE release_month = ? GROUP BY tier",  # noqa: S608
            [month],
        ).fetchall()
    }
    out = WatchlistPage(
        release=release,
        tier_order=dict(sorted(tier_order.items())),
        total=total,
        page=page or 1,
        page_size=PAGE_SIZE,
        items=rows if page is not None else [],
    )
    return out, rows


def watchlist_csv(rows: list[WatchlistRow]) -> str:
    """One line per loan; ``top_drivers`` as their labels joined with ``; ``."""
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=CSV_COLUMNS, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    for row in rows:
        rec = row.model_dump(exclude={"top_drivers", "outcome"})
        rec["top_drivers"] = "; ".join(d.label or d.feature for d in row.top_drivers)
        rec |= row.outcome.model_dump() if row.outcome else {}
        writer.writerow(rec)
    return buf.getvalue()


def _list_counts(cur: Any, expr: str, release: str, servicer: str | None = None) -> dict[str, dict[str, Any]]:
    """Per group of the release's list: on_list, by_tier, new_this_release, defaulted. ``servicer``
    keeps only the loans of one servicer."""
    tiers = ", ".join(f"count(*) FILTER (w.tier = {t})" for t in TIERS)
    clause = "" if servicer is None else f" AND {GROUPS['servicer'][0]} = ?"
    params = [parse_release(release), *([] if servicer is None else [servicer])]
    out = {}
    for group, on_list, new, defaulted, *by_tier in cur.execute(
        f"""SELECT {expr}, count(*), count(*) FILTER (w.change_since_previous = 'new'),
                   count(*) FILTER (l.default_next_12m), {tiers}
            FROM {LIST_FROM} WHERE w.release_month = ?{clause} GROUP BY 1""",  # noqa: S608
        params,
    ).fetchall():
        out[str(group)] = {
            "on_list": on_list,
            "new": new,
            "defaulted": defaulted,
            "by_tier": {str(t): n for t, n in zip(TIERS, by_tier, strict=True)},
        }
    return out


def _active(cur: Any, expr: str, release: str, servicer: str | None = None) -> dict[str, int]:
    clause = "" if servicer is None else " AND servicer = ?"
    params = [parse_release(release), *([] if servicer is None else [servicer])]
    return {
        str(group): int(n)
        for group, n in cur.execute(
            f"SELECT {expr}, sum(active_loans) FROM {PORTFOLIO} WHERE release_month = ?{clause} GROUP BY 1",  # noqa: S608
            params,
        ).fetchall()
    }


def _share(on_list: int, active: int | None) -> float | None:
    return on_list / active if active else None


def read_summary(
    cur: Any,
    release: str,
    live_release: str,
    served: list[str],
    group_by: str,
    servicer: str | None = None,
) -> WatchlistSummary:
    """One row per group, highest share on the list first (most loans on the list first when the
    serving file has no active-loan counts for the grouping). ``servicer`` narrows every group, and
    the previous release's comparison, to one servicer's loans."""
    list_expr, portfolio_expr, code_field = GROUPS[group_by]
    now = _list_counts(cur, list_expr, release, servicer)
    active = _active(cur, portfolio_expr, release, servicer) if portfolio_expr else {}
    prev, prev_active = {}, {}
    previous = previous_release(release)
    if portfolio_expr and previous in served:
        prev = _list_counts(cur, list_expr, previous, servicer)
        prev_active = _active(cur, portfolio_expr, previous, servicer)
    labels = code_labels(cur).get(code_field, {}) if code_field else {}
    empty = {"on_list": 0, "new": 0, "defaulted": 0, "by_tier": {str(t): 0 for t in TIERS}}

    groups = []
    for group in sorted(set(now) | set(active)):
        c = now.get(group, empty)
        n_active = active.get(group) if portfolio_expr else None
        share = _share(c["on_list"], n_active)
        before = _share(prev.get(group, empty)["on_list"], prev_active.get(group))
        groups.append(
            SummaryGroup(
                group=group,
                label=labels.get(group),
                active_loans=n_active,
                on_list=c["on_list"],
                share_on_list=share,
                share_change_points=None if share is None or before is None else 100 * (share - before),
                by_tier=c["by_tier"],
                new_this_release=c["new"],
                default_rate=c["defaulted"] / c["on_list"]
                if release != live_release and c["on_list"]
                else None,
            )
        )
    groups.sort(key=lambda g: (g.share_on_list is None, -(g.share_on_list or 0), -g.on_list, g.group))
    return WatchlistSummary(release=release, group_by=group_by, groups=groups)


def read_movement(cur: Any, release: str, servicer: str | None = None) -> Movement:
    """``list_movement`` for the release, in status order, added up over servicers unless ``servicer``
    keeps one. The previous release is the quarter before, whether or not the serving file serves it."""
    clause = "" if servicer is None else " AND servicer = ?"
    params = [parse_release(release), *([] if servicer is None else [servicer])]
    rows = cur.execute(
        f"""SELECT from_status, to_status, sum(loans), sum(upb) FROM {MOVEMENT}
            WHERE release_month = ?{clause} GROUP BY 1, 2""",  # noqa: S608
        params,
    ).fetchall()
    rows.sort(key=lambda r: (FROM_STATUSES.index(r[0]), TO_STATUSES.index(r[1])))
    return Movement(
        release=release,
        previous_release=previous_release(release),
        cells=[MovementCell(from_status=f, to_status=t, loans=n, upb=u) for f, t, n, u in rows],
    )
