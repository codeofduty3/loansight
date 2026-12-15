"""What ``/model/queue-results`` returns: for each served release whose outcomes are complete, the
defaults in each tier's first ``QUEUE_SIZE`` loans by the chosen order, the r2 rule order and the model.

Read from the ``queue_results`` serving table, which ``export_serving`` builds from ``watchlist`` and
``listed_loans`` (``loansight_common.serving_sql.queue_results_sql``), so the page does no counting
per request. The model's count is null when no model scored the release.
"""

from __future__ import annotations

from typing import Any

from loansight_api.models import QueueResults, ReleaseQueueResults, TierQueueResult
from loansight_common.releases import format_release
from loansight_common.schemas import REVIEW_QUEUE_SIZE, SERVING_TABLES

QUEUE_SIZE = REVIEW_QUEUE_SIZE  # review_queue_size: loans in each tier's review queue
TABLE = SERVING_TABLES["queue_results"].name


def read_queue_results(cur: Any, models: dict[str, str | None]) -> QueueResults:
    """One entry per release with complete outcomes, newest first; ``models`` maps a release to the
    model that scored it (``/releases``' ``model_version``)."""
    rows = cur.execute(
        f"""SELECT release_month, tier, order_source, trouble_loans, defaults, defaults_chosen,
                   defaults_rule, defaults_model, complete
            FROM {TABLE} ORDER BY release_month DESC, tier"""  # noqa: S608 - the table name is a constant
    ).fetchall()
    tiers: dict[str, list[TierQueueResult]] = {}
    complete: dict[str, bool] = {}
    for month, tier, source, loans, defaults, chosen, rule, model, done in rows:
        release = format_release(month)
        complete[release] = bool(done)
        tiers.setdefault(release, []).append(
            TierQueueResult(
                tier=tier,
                order_source=source,
                trouble_loans=loans,
                defaults=defaults,
                defaults_chosen=chosen,
                defaults_rule=rule,
                defaults_model=model,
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
