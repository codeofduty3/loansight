"""What ``/loans/{loan_id}`` returns, read from the serving file (issue P2).

``loan_index`` says whether the loan exists and when it was active, which gives ``status`` and the
release the data describes (``as_of_release``). A loan on the list at that release is read from
``listed_loans``, ``watchlist`` and ``loan_history``. A loan not on the list gets its snapshot and
outcome from the full gold tables (:class:`GoldTables`) and its payment history from silver
(:class:`SilverHistory`). ``latest_review`` and ``in_review_queue`` come from the reviews in SQLite.
"""

from __future__ import annotations

from typing import Any

from loansight_api.gold import GoldTables
from loansight_api.lists import CODE_COLUMNS, code_labels, drivers, records
from loansight_api.models import Flag, HistoryMonth, LoanDetail, Outcome, ReleasePoint, Score
from loansight_api.reviews import ReviewStore, queued
from loansight_api.silver import SilverHistory
from loansight_common.labels import add_months
from loansight_common.releases import format_release, parse_release
from loansight_common.schemas import GOLD_TABLES, SERVING_TABLES

LOAN_INDEX = SERVING_TABLES["loan_index"].name
LISTED_LOANS = SERVING_TABLES["listed_loans"].name
LOAN_HISTORY = SERVING_TABLES["loan_history"].name
WATCHLIST = SERVING_TABLES["watchlist"].name
SNAPSHOT_COLUMNS = GOLD_TABLES["loan_snapshots"].names
HISTORY_MONTHS = 36  # LoanDetail.payment_history: the 36 months before the release


def _snapshot(r: dict[str, Any], labels: dict[str, dict[str, str]]) -> dict[str, Any]:
    """Every ``loan_snapshots`` column; a code column also gets ``{column}_label``, its text."""
    out = {}
    for name in SNAPSHOT_COLUMNS:
        out[name] = r.get(name)
        if name in CODE_COLUMNS and r.get(name) is not None:
            out[f"{name}_label"] = labels.get(name, {}).get(r[name])
    return out


def _release_history(cur: Any, loan_id: str, served: list[str]) -> list[ReleasePoint]:
    listed = {
        format_release(month): (tier, pd)
        for month, tier, pd in cur.execute(
            f"SELECT release_month, tier, pd_calibrated FROM {WATCHLIST} WHERE loan_id = ?",  # noqa: S608
            [loan_id],
        ).fetchall()
    }
    return [
        ReleasePoint(
            release=r,
            on_list=r in listed,
            tier=listed.get(r, (None, None))[0],
            pd_calibrated=listed.get(r, (None, None))[1],
        )
        for r in served
    ]


def _payment_history(cur: Any, loan_id: str, as_of: Any) -> list[HistoryMonth]:
    months = records(
        cur,
        f"""SELECT month, months_delinquent, in_forbearance, modified, current_upb, current_interest_rate
            FROM {LOAN_HISTORY} WHERE loan_id = ? AND month > ? AND month <= ? ORDER BY month""",  # noqa: S608
        [loan_id, add_months(as_of, -HISTORY_MONTHS), as_of],
    )
    return _history(months)


def _history(months: list[dict[str, Any]]) -> list[HistoryMonth]:
    """``loan_history`` rows as ``HistoryMonth``s; a field with no value that month is left out."""
    return [
        HistoryMonth(**{k: v.isoformat() if k == "month" else v for k, v in m.items() if v is not None})
        for m in months
    ]


def read_loan(
    cur: Any,
    gold: GoldTables,
    silver: SilverHistory,
    reviews: ReviewStore,
    loan_id: str,
    release: str,
    live_release: str,
    served: list[str],
    models: dict[str, str | None],
) -> LoanDetail | None:
    """The loan at ``release``; None when ``loan_index`` has no such loan. ``models`` maps each served
    release to the model that scored it (``/releases`` ``model_version``)."""
    found = cur.execute(
        f"""SELECT acquisition_quarter, first_release, last_release, final_outcome
            FROM {LOAN_INDEX} WHERE loan_id = ?""",  # noqa: S608
        [loan_id],
    ).fetchone()
    if found is None:
        return None
    quarter, first, last, final = found
    month = parse_release(release)
    detail = LoanDetail(
        loan_id=loan_id,
        release=release,
        status="active",
        on_list=False,
        acquisition_quarter=quarter,
        release_history=_release_history(cur, loan_id, served),
        latest_review=reviews.latest_for_loan(loan_id),
    )
    if month < first:
        detail.status = "not_yet_acquired"
        return detail
    as_of = month
    if month > last:  # the loan left the book: the data is at its last active release
        detail.status = final
        as_of = last
    as_of_release = format_release(as_of)
    detail.as_of_release = as_of_release
    detail.data_as_of = as_of_release
    detail.in_review_queue = False

    listed = records(
        cur,
        f"""SELECT l.*, w.rank_in_tier AS list_rank_in_tier,
                   (SELECT count(*) FROM {WATCHLIST} t
                    WHERE t.release_month = w.release_month AND t.tier = w.tier)
                       AS list_tier_loans
            FROM {LISTED_LOANS} l JOIN {WATCHLIST} w USING (loan_id, release_month)
            WHERE l.loan_id = ? AND l.release_month = ?""",  # noqa: S608
        [loan_id, as_of],
    )
    if not listed:  # not on the list: the snapshot and outcome from gold, the payment history from silver
        snapshot, outcome = gold.loan(loan_id, as_of_release, with_outcome=as_of_release != live_release)
        if snapshot:
            detail.snapshot = _snapshot(snapshot, code_labels(cur))
        if outcome:
            detail.outcome = Outcome(
                default_next_12m=outcome["default_next_12m"],
                outcome=outcome["outcome"],
                outcome_month=outcome["outcome_month"].isoformat() if outcome["outcome_month"] else None,
                outcome_status=outcome["outcome_status"],
            )
        months = silver.months(loan_id, quarter, add_months(as_of, -HISTORY_MONTHS), as_of)
        if months is not None:
            detail.payment_history = _history(months)
        return detail
    r = listed[0]
    labels = code_labels(cur)
    detail.on_list = True
    detail.in_review_queue = loan_id in queued(cur, as_of_release, reviews.latest(as_of_release), r["tier"])
    detail.snapshot = _snapshot(r, labels)
    detail.flag = Flag(**{name: r[name] for name in Flag.model_fields})
    if r["pd_calibrated"] is not None:  # a model scored the release
        detail.score = Score(
            model_version=models.get(as_of_release),
            pd_calibrated=r["pd_calibrated"],
            rank_in_tier=r["list_rank_in_tier"],
            tier_loans=r["list_tier_loans"],
            top_drivers=drivers(r, labels),
        )
    if as_of_release != live_release:  # the live release's 12-month window hasn't started
        detail.outcome = Outcome(
            default_next_12m=r["default_next_12m"], outcome=r["outcome"], outcome_status=r["outcome_status"]
        )
    detail.payment_history = _payment_history(cur, loan_id, as_of)
    return detail
