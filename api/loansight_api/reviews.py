"""Analyst reviews in SQLite, the review queues they empty, and the reviewed loans (issue P2).

Every decision is a row of ``reviews`` in the API's SQLite file (``LOANSIGHT_SQLITE_PATH``, beside the
agents' ``llm_calls``); a later decision on the same loan and release replaces the earlier one, which is
kept. The queues are not stored: each tier's queue is its ``QUEUE_SIZE`` loans with the lowest
``rank_in_tier`` that have no review for the release, computed on each request from the serving file's
``watchlist`` and the reviews.
"""

from __future__ import annotations

import csv
import io
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from loansight_api.lists import (
    GROUPS,
    LIST_FROM,
    PAGE_SIZE,
    ROW_SELECT,
    WATCHLIST,
    code_labels,
    drivers,
    records,
    watchlist_row,
)
from loansight_api.models import (
    AtReview,
    LiveStatus,
    OutcomeSoFar,
    QueueItem,
    Review,
    ReviewedLoan,
    ReviewedLoansPage,
    ReviewQueue,
    TierQueue,
)
from loansight_common.releases import format_release, parse_release
from loansight_common.schemas import REVIEW_QUEUE_SIZE, SERVING_TABLES

QUEUE_SIZE = REVIEW_QUEUE_SIZE  # review_queue_size: loans per tier's queue
LOAN_INDEX = SERVING_TABLES["loan_index"].name
TABLE = "reviews"
SCHEMA = f"""
    CREATE TABLE IF NOT EXISTS {TABLE} (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        loan_id TEXT NOT NULL,
        release TEXT NOT NULL,
        decision TEXT NOT NULL CHECK (decision IN ('confirm', 'dismiss')),
        reason TEXT,
        reviewer TEXT NOT NULL,
        decided_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS {TABLE}_release_loan ON {TABLE} (release, loan_id);
    CREATE INDEX IF NOT EXISTS {TABLE}_loan ON {TABLE} (loan_id);
"""
COLUMNS = "loan_id, release, decision, reason, reviewer, decided_at"


def _review(row: tuple) -> Review:
    return Review(**dict(zip(COLUMNS.split(", "), row, strict=True)))


class ReviewStore:
    """The ``reviews`` table. Each call opens the file, so a file restored in its place is read next."""

    def __init__(self, path: str) -> None:
        self.path = Path(path)

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(self.path, timeout=5)
        con.executescript(SCHEMA)
        return con

    def latest(self, release: str) -> dict[str, Review]:
        """Each loan's current decision for the release."""
        con = self._connect()
        try:
            rows = con.execute(
                f"""SELECT {COLUMNS} FROM {TABLE} WHERE id IN (
                        SELECT max(id) FROM {TABLE} WHERE release = ? GROUP BY loan_id)""",  # noqa: S608
                [release],
            ).fetchall()
        finally:
            con.close()
        return {r[0]: _review(r) for r in rows}

    def current(self, decision: str | None, release: str | None, reviewer: str | None) -> list[Review]:
        """Each loan and release's current decision, newest first; filters left None are not applied."""
        where, params = "", []
        for column, value in (("decision", decision), ("release", release), ("reviewer", reviewer)):
            if value is not None:
                where += f" AND {column} = ?"
                params.append(value)
        con = self._connect()
        try:
            rows = con.execute(
                f"""SELECT {COLUMNS} FROM {TABLE}
                    WHERE id IN (SELECT max(id) FROM {TABLE} GROUP BY loan_id, release){where}
                    ORDER BY id DESC""",  # noqa: S608
                params,
            ).fetchall()
        finally:
            con.close()
        return [_review(r) for r in rows]

    def latest_for_loan(self, loan_id: str) -> Review | None:
        """The loan's most recent decision, for any release."""
        con = self._connect()
        try:
            row = con.execute(
                f"SELECT {COLUMNS} FROM {TABLE} WHERE loan_id = ? ORDER BY id DESC LIMIT 1",  # noqa: S608
                [loan_id],
            ).fetchone()
        finally:
            con.close()
        return _review(row) if row else None

    def add(self, loan_id: str, release: str, decision: str, reason: str | None, reviewer: str) -> Review:
        review = Review(
            loan_id=loan_id,
            release=release,
            decision=decision,
            reason=reason,
            reviewer=reviewer,
            decided_at=datetime.now(UTC),
        )
        con = self._connect()
        try:
            with con:
                con.execute(
                    f"INSERT INTO {TABLE} ({COLUMNS}) VALUES (?, ?, ?, ?, ?, ?)",  # noqa: S608
                    [loan_id, release, decision, reason, reviewer, review.decided_at.isoformat()],
                )
        finally:
            con.close()
        return review


# The servicer narrowing for queries that join listed_loans as ``l`` (LIST_FROM); a blank servicer is
# SERVICER_NOT_REPORTED, as in /portfolio/summary.
SERVICER_WHERE = f"{GROUPS['servicer'][0]} = ?"


def _queue_where(tier: int | None, servicer: bool = False) -> str:
    """Loans of the release with no review, the first ``QUEUE_SIZE`` of each tier by ``rank_in_tier``.
    Parameters: the release month, the reviewed loan IDs, then the tier and the servicer when given.
    ``servicer`` narrows to one servicer's loans, so the queue is that servicer's next 50 per tier;
    it needs the ``l`` alias (LIST_FROM)."""
    by_tier = " AND w.tier = ?" if tier is not None else ""
    by_servicer = f" AND {SERVICER_WHERE}" if servicer else ""
    return f"""w.release_month = ? AND NOT list_contains(?::VARCHAR[], w.loan_id){by_tier}{by_servicer}
               QUALIFY row_number() OVER (PARTITION BY w.tier ORDER BY w.rank_in_tier) <= {QUEUE_SIZE}"""


def queued(
    cur: Any, release: str, reviewed: set[str] | dict[str, Review], tier: int | None = None
) -> set[str]:
    """The loans in the release's review queues: every tier's, or only ``tier``'s."""
    params: list[Any] = [parse_release(release), sorted(reviewed)] + ([tier] if tier is not None else [])
    rows = cur.execute(
        f"SELECT w.loan_id FROM {WATCHLIST} w WHERE {_queue_where(tier)}",  # noqa: S608
        params,
    ).fetchall()
    return {r[0] for r in rows}


def reviewable(cur: Any, loan_id: str, release: str, latest: dict[str, Review]) -> bool | None:
    """Whether the loan can be reviewed for the release: it is in its tier's queue, or already has a
    review for the release. None when ``loan_index`` has no such loan."""
    if not cur.execute(f"SELECT 1 FROM {LOAN_INDEX} WHERE loan_id = ?", [loan_id]).fetchone():  # noqa: S608
        return None
    if loan_id in latest:
        return True
    found = cur.execute(
        f"SELECT tier FROM {WATCHLIST} WHERE loan_id = ? AND release_month = ?",  # noqa: S608
        [loan_id, parse_release(release)],
    ).fetchone()
    return found is not None and loan_id in queued(cur, release, latest, found[0])


def read_queue(
    cur: Any,
    release: str,
    is_live: bool,
    latest: dict[str, Review],
    tier: int | None,
    servicer: str | None = None,
) -> ReviewQueue:
    """One queue per tier (or only ``tier``), tier 1 first, each in ``queue_rank`` order, with the tier's
    loan and review counts for the release. ``servicer`` keeps only that servicer's loans in every count
    and queue; a reviewed loan of another servicer counts nowhere."""
    month = parse_release(release)
    by_servicer = [] if servicer is None else [servicer]
    params: list[Any] = [month, sorted(latest)] + ([tier] if tier is not None else []) + by_servicer
    found = records(
        cur,
        f"SELECT {ROW_SELECT} FROM {LIST_FROM} WHERE {_queue_where(tier, servicer is not None)} "  # noqa: S608
        "ORDER BY w.tier, w.rank_in_tier",
        params,
    )
    labels = code_labels(cur)
    items: dict[int, list[QueueItem]] = {}
    for r in found:
        row = watchlist_row(r, labels, is_live, queued={r["loan_id"]})
        queue = items.setdefault(row.tier, [])
        queue.append(QueueItem(**row.model_dump(exclude_unset=True), queue_rank=len(queue) + 1))

    # The tier of each reviewed loan on the list (of this servicer, when one is given).
    tiers_of = dict(
        cur.execute(
            f"""SELECT w.loan_id, w.tier FROM {LIST_FROM}
                WHERE w.release_month = ? AND list_contains(?::VARCHAR[], w.loan_id)
                {f"AND {SERVICER_WHERE}" if servicer is not None else ""}""",  # noqa: S608
            [month, sorted(latest), *by_servicer],
        ).fetchall()
    )
    # Every tier of the release has a queue, even one with no loans of this servicer (count 0).
    sources = dict(
        cur.execute(
            f"SELECT tier, any_value(order_source) FROM {WATCHLIST} WHERE release_month = ? GROUP BY tier",  # noqa: S608
            [month],
        ).fetchall()
    )
    counts = dict(
        cur.execute(
            f"""SELECT w.tier, count(*) FROM {LIST_FROM}
                WHERE w.release_month = ? {f"AND {SERVICER_WHERE}" if servicer is not None else ""}
                GROUP BY w.tier""",  # noqa: S608
            [month, *by_servicer],
        ).fetchall()
    )
    out = []
    for t in sorted(sources):
        source, n = sources[t], counts.get(t, 0)
        if tier is not None and t != tier:
            continue
        decisions = [r.decision for loan, r in latest.items() if tiers_of.get(loan) == t]
        out.append(
            TierQueue(
                tier=t,
                order_source=source,
                tier_loans=n,
                reviewed=len(decisions),
                confirmed=decisions.count("confirm"),
                dismissed=decisions.count("dismiss"),
                items=items.get(t, []),
            )
        )
    return ReviewQueue(release=release, size=QUEUE_SIZE, tiers=out)


def read_reviews(
    cur: Any, found: list[Review], live_release: str, page: int | None
) -> tuple[ReviewedLoansPage, list[ReviewedLoan]]:
    """The reviewed loans (``ReviewStore.current``): one page of ``PAGE_SIZE``, or all when ``page`` is None
    (the CSV). Each has the loan at its review release (``watchlist``, ``listed_loans``), at the live
    release, and its outcome so far (``loan_index``). ``defaulted`` counts every matching loan whose
    ``final_outcome`` is ``defaulted``. Returns the page (``items`` empty when ``page`` is None) and the
    rows."""
    ids = sorted({r.loan_id for r in found})
    outcomes = {
        loan: OutcomeSoFar(final_outcome=final, outcome_month=month.isoformat() if month else None)
        for loan, final, month in cur.execute(
            f"""SELECT loan_id, final_outcome, outcome_month FROM {LOAN_INDEX}
                WHERE list_contains(?::VARCHAR[], loan_id)""",  # noqa: S608
            [ids],
        ).fetchall()
    }
    defaulted = sum(outcomes[r.loan_id].final_outcome == "defaulted" for r in found if r.loan_id in outcomes)
    shown = found if page is None else found[(page - 1) * PAGE_SIZE : page * PAGE_SIZE]
    shown_ids = sorted({r.loan_id for r in shown})

    labels = code_labels(cur)
    then = {
        (r["loan_id"], format_release(r["release_month"])): AtReview(
            tier=r["list_tier"],
            rank_in_tier=r["list_rank_in_tier"],
            order_source=r["list_order_source"],
            pd_calibrated=r["list_pd_calibrated"],
            top_drivers=drivers(r, labels),
        )
        for r in records(
            cur,
            f"SELECT {ROW_SELECT} FROM {LIST_FROM} WHERE list_contains(?::VARCHAR[], w.loan_id)",  # noqa: S608
            [shown_ids],
        )
    }
    now = {
        loan: (tier, pd)
        for loan, tier, pd in cur.execute(
            f"""SELECT loan_id, tier, pd_calibrated FROM {WATCHLIST}
                WHERE release_month = ? AND list_contains(?::VARCHAR[], loan_id)""",  # noqa: S608
            [parse_release(live_release), shown_ids],
        ).fetchall()
    }
    items = []
    for r in shown:
        item = ReviewedLoan(
            loan_id=r.loan_id,
            review=r,
            at_review=then.get((r.loan_id, r.release), AtReview()),
            live=LiveStatus(
                release=live_release,
                on_list=r.loan_id in now,
                tier=now.get(r.loan_id, (None, None))[0],
                pd_calibrated=now.get(r.loan_id, (None, None))[1],
            ),
        )
        if r.loan_id in outcomes:
            item.outcome_so_far = outcomes[r.loan_id]
        items.append(item)
    out = ReviewedLoansPage(
        total=len(found),
        defaulted=defaulted,
        page=page or 1,
        page_size=PAGE_SIZE,
        items=items if page is not None else [],
    )
    return out, items


CSV_COLUMNS = (
    "loan_id",
    "release",
    "decision",
    "reason",
    "reviewer",
    "decided_at",
    *(f"at_review_{name}" for name in AtReview.model_fields),
    *(f"live_{name}" for name in LiveStatus.model_fields),
    *OutcomeSoFar.model_fields,
)


def reviews_csv(items: list[ReviewedLoan]) -> str:
    """One line per reviewed loan: the review, then ``at_review_*`` and ``live_*`` fields and the outcome so
    far; ``at_review_top_drivers`` as their labels joined with ``; ``."""
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=CSV_COLUMNS, lineterminator="\n")
    writer.writeheader()
    for item in items:
        rec = item.review.model_dump(exclude={"loan_id"})
        rec["decided_at"] = item.review.decided_at.isoformat()
        then = item.at_review.model_dump(exclude={"top_drivers"})
        then["top_drivers"] = "; ".join(d.label or d.feature for d in item.at_review.top_drivers or [])
        rec |= {f"at_review_{k}": v for k, v in then.items()}
        rec |= {f"live_{k}": v for k, v in (item.live.model_dump() if item.live else {}).items()}
        rec |= item.outcome_so_far.model_dump() if item.outcome_so_far else {}
        writer.writerow({"loan_id": item.loan_id, **rec})
    return buf.getvalue()
