"""The fairness report: how the list and the review queues fall across states and metro bands.

``gold.fairness_report`` has one row per release, scope and group (docs/evaluation.md, Fairness):

- **Loans counted:** every active loan of the release (``gold.loan_snapshots``).
- **Scope:** ``list``, the loans on the payment-trouble list; ``queue``, the first
  ``queue_size`` (50) of each tier by ``rank_in_tier``: the review queues before any review.
- **Groups:** ``state`` (``property_state``); ``hmda_minority`` and ``hmda_age62``. For these, the
  loan's metro is ``above_median`` when its share (minority applicants, or applicants 62+) is above
  the median share of the year's metros, else ``at_or_below_median``. The shares come from
  ``gold.hmda_context``. The HMDA year is the latest the bands table holds up to the year before the
  release's year (:func:`hmda_year_for`), so a year HMDA hasn't published or ``hmda_bronze`` hasn't
  loaded yet falls back to the one before, and each row records the year it used. A loan whose metro
  has no share (``00000``, or a code HMDA doesn't use) is left out of the band groups, not of ``state``.
- **Measures:** ``flag_rate`` = flagged / active; ``precision`` = flagged loans that defaulted
  within 12 months / flagged; ``recall`` = flagged defaults / the group's defaults; ``mean_pd`` and
  ``actual_rate`` of the flagged loans. ``actual_rate`` equals ``precision``; it is kept to sit
  beside ``mean_pd``. Outcome measures are null until every loan in the group has a complete
  12-month outcome.

The groups are metro-level: Fannie Mae publishes no borrower race, ethnicity or age, so the report
says how the list behaves across types of areas, not how any individual was treated. It is an
aggregate only, never a model input.

DuckDB SQL over gold tables, like ``rules.py`` and ``watchlist.py``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import duckdb

from loansight_common.releases import parse_release
from loansight_common.schemas import FAIRNESS_REPORT

if TYPE_CHECKING:
    from collections.abc import Iterable

    import pandas as pd

QUEUE_SIZE = 50  # review_queue_size: the queue scope is each tier's first 50
HMDA_LAG_YEARS = 1  # HMDA year N is published in the spring or summer of N + 1


def hmda_year_for(release: str) -> int:
    """The newest HMDA year a release may use: the year before the release's year.

    The report uses the latest year the bands table holds up to this one. A release runs when
    Fannie Mae publishes it, about six months after its data month, so year R − 1 is normally
    published and loaded by then; an older year is the fallback when it isn't.
    """
    return parse_release(release).year - HMDA_LAG_YEARS


def fairness_report_sql(
    snapshots: str,
    outcomes: str,
    watchlist: str,
    bands: str,
    releases: Iterable[str],
    *,
    queue_size: int = QUEUE_SIZE,
) -> str:
    """SELECT of ``gold.fairness_report`` rows for ``releases``.

    ``bands`` has ``msa``, ``hmda_year``, ``minority_share`` and ``age62_share``: ``gold.hmda_context``,
    plus a row for each old metro code a release still uses (Fannie Mae moved to the 2023 metro
    codes in late 2025; docs/data.md, HMDA context). The median of each share is taken over the
    ``bands`` rows of that HMDA year, so an old code's row counts as a metro too.
    """
    rel = ", ".join(f"DATE '{parse_release(r).isoformat()}'" for r in releases)
    return f"""
        WITH yr AS (
            SELECT r.release_month,
                   (SELECT max(hmda_year) FROM {bands}
                     WHERE hmda_year <= year(r.release_month) - {HMDA_LAG_YEARS}) AS hmda_year
            FROM (SELECT unnest([{rel}]) AS release_month) r
        ),
        cuts AS (
            SELECT hmda_year,
                   median(minority_share) AS minority_median,
                   median(age62_share) AS age62_median
            FROM {bands} GROUP BY hmda_year
        ),
        base AS (
            SELECT s.release_month, s.property_state, yr.hmda_year,
                   b.minority_share, b.age62_share, c.minority_median, c.age62_median,
                   w.loan_id IS NOT NULL AS in_list,
                   coalesce(w.rank_in_tier <= {int(queue_size)}, false) AS in_queue,
                   w.pd_calibrated,
                   coalesce(o.default_next_12m, false) AS defaulted,
                   coalesce(o.outcome_status = 'complete', false) AS complete
            FROM {snapshots} s
            LEFT JOIN {outcomes} o USING (loan_id, release_month)
            LEFT JOIN {watchlist} w USING (loan_id, release_month)
            JOIN yr USING (release_month)
            LEFT JOIN {bands} b ON b.msa = s.msa AND b.hmda_year = yr.hmda_year
            LEFT JOIN cuts c ON c.hmda_year = yr.hmda_year
            WHERE s.release_month IN ({rel})
        ),
        grouped AS (
            SELECT release_month, 'state' AS group_type, property_state AS group_value,
                   NULL::BIGINT AS hmda_year, in_list, in_queue, pd_calibrated, defaulted, complete
            FROM base
            UNION ALL
            SELECT release_month, 'hmda_minority',
                   CASE WHEN minority_share > minority_median THEN 'above_median'
                        ELSE 'at_or_below_median' END, hmda_year,
                   in_list, in_queue, pd_calibrated, defaulted, complete
            FROM base WHERE minority_share IS NOT NULL
            UNION ALL
            SELECT release_month, 'hmda_age62',
                   CASE WHEN age62_share > age62_median THEN 'above_median'
                        ELSE 'at_or_below_median' END, hmda_year,
                   in_list, in_queue, pd_calibrated, defaulted, complete
            FROM base WHERE age62_share IS NOT NULL
        ),
        scoped AS (
            SELECT *, 'list' AS scope, in_list AS flagged FROM grouped
            UNION ALL
            SELECT *, 'queue', in_queue FROM grouped
        ),
        agg AS (
            SELECT release_month, scope, group_type, group_value, any_value(hmda_year) AS hmda_year,
                   count(*) AS active_loans,
                   count(*) FILTER (WHERE flagged) AS flagged_loans,
                   count(*) FILTER (WHERE flagged AND defaulted) AS flagged_defaults,
                   count(*) FILTER (WHERE defaulted) AS defaults,
                   avg(pd_calibrated) FILTER (WHERE flagged) AS mean_pd,
                   bool_and(complete) AS complete
            FROM scoped
            GROUP BY release_month, scope, group_type, group_value
        )
        SELECT release_month, scope, group_type, group_value, hmda_year, active_loans, flagged_loans,
               flagged_loans / active_loans AS flag_rate,
               CASE WHEN complete THEN flagged_defaults / nullif(flagged_loans, 0) END AS precision,
               CASE WHEN complete THEN flagged_defaults / nullif(defaults, 0) END AS recall,
               mean_pd,
               CASE WHEN complete THEN flagged_defaults / nullif(flagged_loans, 0) END AS actual_rate,
               CASE WHEN complete THEN 'complete' ELSE 'so_far' END AS outcome_status
        FROM agg"""  # noqa: S608 - table names, not user input


def build_fairness_report(
    release: str,
    snapshots: pd.DataFrame | str,
    outcomes: pd.DataFrame | str,
    watchlist: pd.DataFrame | str,
    bands: pd.DataFrame | str,
    *,
    queue_size: int = QUEUE_SIZE,
    con: duckdb.DuckDBPyConnection | None = None,
) -> pd.DataFrame:
    """``gold.fairness_report`` for release R, in the gold column order.

    ``snapshots``, ``outcomes`` and ``watchlist`` are the gold tables (other releases are ignored);
    ``bands`` as in :func:`fairness_report_sql`. Raises if ``bands`` holds no HMDA year up to
    :func:`hmda_year_for`, rather than writing a report with no band rows.
    """
    con = con if con is not None else duckdb.connect()
    names = {}
    for name, obj in (
        ("snapshots", snapshots),
        ("outcomes", outcomes),
        ("watchlist", watchlist),
        ("bands", bands),
    ):
        if isinstance(obj, str):
            names[name] = obj
        else:
            names[name] = f"_fr_{name}"
            con.register(names[name], obj)
    newest = hmda_year_for(release)
    (found,) = con.execute(
        f"SELECT max(hmda_year) FROM {names['bands']} WHERE hmda_year <= {newest}"  # noqa: S608
    ).fetchone()
    if found is None:
        raise ValueError(f"no HMDA bands for {newest} or earlier: is gold/hmda_context loaded?")
    df = con.execute(
        fairness_report_sql(**names, releases=[release], queue_size=queue_size) + " ORDER BY ALL"
    ).df()
    if df.empty:
        raise ValueError(f"no active loans in {release}: are its snapshots loaded?")
    return df[list(FAIRNESS_REPORT.names)].reset_index(drop=True)
