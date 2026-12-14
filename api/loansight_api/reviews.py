"""Analyst reviews in SQLite, and the review queues they empty (issue P2).

Every decision is a row of ``reviews`` in the API's SQLite file (``LOANSIGHT_SQLITE_PATH``, beside the
agents' ``llm_calls``); a later decision on the same loan and release replaces the earlier one, which is
kept. The queues are not stored: each tier's queue is its ``QUEUE_SIZE`` loans with the lowest
``rank_in_tier`` that have no review for the release, computed on each request from the serving file's
``watchlist`` and the reviews.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from loansight_api.lists import LIST_FROM, ROW_SELECT, WATCHLIST, code_labels, records, watchlist_row
from loansight_api.models import QueueItem, Review, ReviewQueue, TierQueue
from loansight_common.releases import parse_release
from loansight_common.schemas import SERVING_TABLES

QUEUE_SIZE = 50  # review_queue_size: loans per tier's queue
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


def _queue_where(tier: int | None) -> str:
    """Loans of the release with no review, the first ``QUEUE_SIZE`` of each tier by ``rank_in_tier``.
    Parameters: the release month and the reviewed loan IDs (and the tier when given)."""
    by_tier = " AND w.tier = ?" if tier is not None else ""
    return f"""w.release_month = ? AND NOT list_contains(?::VARCHAR[], w.loan_id){by_tier}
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
    cur: Any, release: str, is_live: bool, latest: dict[str, Review], tier: int | None
) -> ReviewQueue:
    """One queue per tier (or only ``tier``), tier 1 first, each in ``queue_rank`` order, with the tier's
    loan and review counts for the release."""
    month = parse_release(release)
    params: list[Any] = [month, sorted(latest)] + ([tier] if tier is not None else [])
    found = records(
        cur,
        f"SELECT {ROW_SELECT} FROM {LIST_FROM} WHERE {_queue_where(tier)} ORDER BY w.tier, w.rank_in_tier",  # noqa: S608
        params,
    )
    labels = code_labels(cur)
    items: dict[int, list[QueueItem]] = {}
    for r in found:
        row = watchlist_row(r, labels, is_live, queued={r["loan_id"]})
        queue = items.setdefault(row.tier, [])
        queue.append(QueueItem(**row.model_dump(exclude_unset=True), queue_rank=len(queue) + 1))

    tiers_of = dict(
        cur.execute(
            f"""SELECT loan_id, tier FROM {WATCHLIST}
                WHERE release_month = ? AND list_contains(?::VARCHAR[], loan_id)""",  # noqa: S608
            [month, sorted(latest)],
        ).fetchall()
    )
    out = []
    for t, source, n in cur.execute(
        f"""SELECT tier, any_value(order_source), count(*) FROM {WATCHLIST}
            WHERE release_month = ? GROUP BY tier ORDER BY tier""",  # noqa: S608
        [month],
    ).fetchall():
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
