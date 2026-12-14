"""What ``/model/queue-results`` returns: for each served release whose outcomes are complete, the
defaults in each tier's first ``QUEUE_SIZE`` loans by the chosen order, the r2 rule order and the model.

Read from ``watchlist`` (the three orders) and ``listed_loans`` (``default_next_12m``), on every loan
on the list, the 20% development sample included. The chosen order is ``rank_in_tier`` and the rule's
is ``rule_rank_in_tier``. The model's is ``pd_calibrated`` highest first, ties by ``loan_id``: the
order of ``loan_scores.rank_in_tier``, which the serving file doesn't carry. In a tier the model
ordered it is the tier's ``rank_in_tier``.
"""

from __future__ import annotations

from typing import Any

from loansight_api.models import QueueResults, ReleaseQueueResults, TierQueueResult
from loansight_api.reviews import QUEUE_SIZE  # review_queue_size: loans in each tier's review queue
from loansight_common.releases import format_release
from loansight_common.schemas import SERVING_TABLES

WATCHLIST = SERVING_TABLES["watchlist"].name
LISTED = SERVING_TABLES["listed_loans"].name


def read_queue_results(cur: Any, models: dict[str, str | None]) -> QueueResults:
    """One entry per release with complete outcomes, newest first; ``models`` maps a release to the
    model that scored it (``/releases``' ``model_version``)."""
    rows = cur.execute(
        f"""WITH j AS (
                SELECT w.release_month, w.tier, w.order_source, w.rank_in_tier, w.rule_rank_in_tier,
                       w.pd_calibrated, l.default_next_12m AS d, l.outcome_status,
                       row_number() OVER (PARTITION BY w.release_month, w.tier
                                          ORDER BY w.pd_calibrated DESC, w.loan_id) AS model_rank
                FROM {WATCHLIST} w LEFT JOIN {LISTED} l USING (loan_id, release_month))
            SELECT release_month, tier, min(order_source), count(*), count(*) FILTER (d),
                   count(*) FILTER (d AND rank_in_tier <= $n),
                   count(*) FILTER (d AND rule_rank_in_tier <= $n),
                   count(*) FILTER (d AND model_rank <= $n), count(pd_calibrated) = count(*),
                   bool_and(outcome_status IS NOT DISTINCT FROM 'complete' AND d IS NOT NULL)
            FROM j GROUP BY release_month, tier ORDER BY release_month DESC, tier""",  # noqa: S608
        {"n": QUEUE_SIZE},
    ).fetchall()
    tiers: dict[str, list[TierQueueResult]] = {}
    complete: dict[str, bool] = {}
    for month, tier, source, loans, defaults, chosen, rule, model, scored, done in rows:
        release = format_release(month)
        complete[release] = complete.get(release, True) and bool(done)
        tiers.setdefault(release, []).append(
            TierQueueResult(
                tier=tier,
                order_source=source,
                trouble_loans=loans,
                defaults=defaults,
                defaults_chosen=chosen,
                defaults_rule=rule,
                defaults_model=model if scored else None,
            )
        )
    return QueueResults(
        queue_size=QUEUE_SIZE,
        releases=[
            ReleaseQueueResults(release=r, model_version=models.get(r), tiers=t)
            for r, t in tiers.items()
            if complete[r]
        ],
    )
