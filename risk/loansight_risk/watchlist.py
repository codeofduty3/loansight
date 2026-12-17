"""The payment-trouble list with each tier in its order, and list movement (docs/model.md 6).

``gold.watchlist`` has one row per payment-trouble (R9) loan and release:

- ``tier`` and ``reason`` come from the rules (``rules.py``).
- ``order_source`` is the tier's order at the release, from ``retrain.order_sources``: ``rule`` or
  ``model``, the same for every loan in the tier.
- ``rank_in_tier`` is the loan's place in its tier under that order: the r2 rule order, or
  ``loan_scores.rank_in_tier`` (by ``pd_calibrated``, highest first). ``rule_rank_in_tier`` is its
  place under the rule order whatever the tier used, so the rule's first 50 can be counted in a tier
  the model orders.
- ``rank`` is the place in the whole list: by tier, then ``rank_in_tier``.
- ``previous_tier``, ``previous_rank`` and ``change_since_previous`` compare with the list of the
  release before (three months earlier).

The review queue is not stored: the API builds each tier's queue on each request from
``rank_in_tier`` and the reviews.

``gold.list_movement`` counts loans by their status at the previous release (a tier, or not listed)
and now (a tier, off the list, defaulted, or exited), with their balance at the previous release.

Like ``rules.py``, the definitions are DuckDB SQL over gold tables, so the pipeline, notebooks and
the fixture build (``tests/fixtures/build_fixture.py``) run the same code. The ``*_sql`` functions
take table or view names; ``build_watchlist`` and ``build_list_movement`` take DataFrames or
anything DuckDB can select from, for one release. pandas is imported only when those run, so the
fixture build can use the SQL without it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import duckdb

from loansight_common.releases import parse_release, previous_release
from loansight_common.schemas import LIST_MOVEMENT, ORDER_SOURCES, SERVICER_NOT_REPORTED, TIERS, WATCHLIST
from loansight_risk import rules

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    import pandas as pd

RULE_ORDER = dict.fromkeys(TIERS, "rule")


def check_order_sources(order_sources: Mapping[int, str]) -> dict[int, str]:
    """``order_sources`` as a dict with every tier and only ``rule`` or ``model``; raises otherwise."""
    got = {int(t): s for t, s in order_sources.items()}
    if sorted(got) != list(TIERS):
        raise ValueError(f"order_sources needs tiers {list(TIERS)}, got {sorted(got)}")
    bad = {t: s for t, s in got.items() if s not in ORDER_SOURCES}
    if bad:
        raise ValueError(f"order_sources must be {ORDER_SOURCES}, got {bad}")
    return got


def _release_list(releases: Iterable[str]) -> str:
    return ", ".join(f"DATE '{parse_release(r).isoformat()}'" for r in releases)


# ------------------------------------------------------------------------------------ watchlist


def watchlist_now_sql(snapshots: str, scores: str | None, order_sources: Mapping[int, str]) -> str:
    """SELECT of every R9 loan in ``snapshots`` with its tier, both orders, ``rank`` and ``reason``.

    Every release in ``snapshots`` is ranked on its own, with the same ``order_sources``. ``scores``
    is a table of ``gold.loan_scores`` rows, or None when no model scored the release; then
    ``pd_calibrated`` is null and every tier must use the rule. A loan in a model-ordered tier with
    no score gets a null ``rank_in_tier``, which :func:`build_watchlist` and the serving check refuse.
    """
    src = check_order_sources(order_sources)
    if scores is None and "model" in src.values():
        raise ValueError("a tier is ordered by the model, but no loan_scores were given")
    source_case = "CASE r.tier " + " ".join(f"WHEN {t} THEN '{s}'" for t, s in src.items()) + " END"
    score_join = (
        f"LEFT JOIN {scores} sc USING (loan_id, release_month)"
        if scores is not None
        else "LEFT JOIN (SELECT NULL::VARCHAR AS loan_id, NULL::DATE AS release_month, "
        "NULL::BIGINT AS rank_in_tier, NULL::DOUBLE AS pd_calibrated) sc USING (loan_id, release_month)"
    )
    return f"""
        WITH r AS (
            SELECT r.*,
                   row_number() OVER (PARTITION BY r.release_month, r.tier ORDER BY r.rank)
                       AS rule_rank_in_tier
            FROM ({rules.trouble_ranks_sql(snapshots)}) r
        ),
        why AS (SELECT loan_id, release_month, {rules.TIER_REASON} AS reason FROM {snapshots}),
        o AS (
            SELECT r.loan_id, r.release_month, r.tier, {source_case} AS order_source,
                   CASE WHEN {source_case} = 'model' THEN sc.rank_in_tier
                        ELSE r.rule_rank_in_tier END AS rank_in_tier,
                   r.rule_rank_in_tier, sc.pd_calibrated
            FROM r {score_join}
        )
        SELECT o.loan_id, o.release_month,
               row_number() OVER (PARTITION BY o.release_month ORDER BY o.tier, o.rank_in_tier, o.loan_id)
                   AS rank,
               o.tier, o.rank_in_tier, o.order_source, o.rule_rank_in_tier, o.pd_calibrated, why.reason
        FROM o JOIN why USING (loan_id, release_month)"""  # noqa: S608 - table names, not user input


def watchlist_sql(now: str, previous: str | None) -> str:
    """SELECT of ``gold.watchlist`` rows: ``now`` (from :func:`watchlist_now_sql`) and the change.

    ``previous`` holds the list of earlier releases (``gold.watchlist`` rows, or ``now`` itself when
    it covers the release before); each row is compared with the release three months before it.
    With ``previous`` None, or no row for a loan there, the loan is ``new``.
    """
    prev = (
        f"(SELECT loan_id, release_month, tier, rank FROM {previous})"  # noqa: S608
        if previous is not None
        else "(SELECT NULL::VARCHAR AS loan_id, NULL::DATE AS release_month, NULL::BIGINT AS tier, "
        "NULL::BIGINT AS rank)"
    )
    cols = ", ".join(f"w.{c}" for c in WATCHLIST.names[: WATCHLIST.names.index("previous_tier")])
    return f"""
        SELECT {cols}, p.tier AS previous_tier, p.rank AS previous_rank,
               CASE WHEN p.rank IS NULL THEN 'new'
                    WHEN w.rank < p.rank THEN 'moved_up'
                    WHEN w.rank > p.rank THEN 'moved_down'
                    ELSE 'same' END AS change_since_previous
        FROM {now} w
        LEFT JOIN {prev} p
            ON p.loan_id = w.loan_id AND p.release_month = (w.release_month - INTERVAL 3 MONTH)::DATE"""  # noqa: S608


def _view(con: duckdb.DuckDBPyConnection, name: str, obj: pd.DataFrame | str, where: str | None) -> str:
    """A temp view over a DataFrame or a selectable, filtered by ``where``; returns its name.

    The view is ``name``, or ``name_in`` when the input is itself a view called ``name``: a view
    selecting from itself fails ("infinite recursion detected").
    """
    if isinstance(obj, str):
        src = obj
        if src == name:
            name = f"{name}_in"
    else:
        con.register(f"{name}_df", obj)
        src = f"{name}_df"
    filt = f"WHERE {where}" if where else ""
    con.execute(f"CREATE OR REPLACE TEMP VIEW {name} AS SELECT * FROM {src} {filt}")  # noqa: S608
    return name


def build_watchlist(
    release: str,
    snapshots: pd.DataFrame | str,
    order_sources: Mapping[int, str],
    *,
    scores: pd.DataFrame | str | None = None,
    previous: pd.DataFrame | str | None = None,
    con: duckdb.DuckDBPyConnection | None = None,
) -> pd.DataFrame:
    """``gold.watchlist`` for release R, in the gold column order, sorted by ``rank``.

    ``snapshots`` and ``scores`` (``gold.loan_snapshots``, ``gold.loan_scores``) may hold other
    releases; only R's rows are read. ``order_sources`` is ``retrain.order_sources(registry, R)``.
    ``previous`` is ``gold.watchlist`` for the release before (other releases are ignored); leave
    it None only for the first release ever listed, where every loan is ``new``. A ``previous``
    with no rows for the release before raises, like :func:`build_list_movement`, rather than
    marking every loan ``new``.
    """
    con = con if con is not None else duckdb.connect()
    month = f"release_month = DATE '{parse_release(release).isoformat()}'"
    prev_month = f"release_month = DATE '{parse_release(previous_release(release)).isoformat()}'"
    snap = _view(con, "_wl_snapshots", snapshots, month)
    sc = _view(con, "_wl_scores", scores, month) if scores is not None else None
    prev = _view(con, "_wl_previous", previous, prev_month) if previous is not None else None
    if prev is not None and con.execute(f"SELECT count(*) FROM {prev}").fetchone()[0] == 0:  # noqa: S608
        raise ValueError(
            f"previous has no watchlist rows for {previous_release(release)}; pass None only for the "
            "first release ever listed"
        )
    con.execute(f"CREATE OR REPLACE TEMP TABLE _wl_now AS {watchlist_now_sql(snap, sc, order_sources)}")
    df = con.execute(watchlist_sql("_wl_now", prev) + " ORDER BY rank").df()
    if df.empty:
        raise ValueError(f"no payment-trouble loans in {release}: are its snapshots loaded?")
    unscored = df["rank_in_tier"].isna()
    if unscored.any():
        tiers = sorted(df.loc[unscored, "tier"].unique().tolist())
        raise ValueError(
            f"{int(unscored.sum())} loans in model-ordered tiers {tiers} have no loan_scores row "
            f"for {release}"
        )
    for c in ("rank", "tier", "rank_in_tier", "rule_rank_in_tier"):
        df[c] = df[c].astype("int64")
    for c in ("previous_tier", "previous_rank"):
        df[c] = df[c].astype("Int64")
    df["loan_id"] = df["loan_id"].astype(str)
    return df[list(WATCHLIST.names)].reset_index(drop=True)


# ------------------------------------------------------------------------------------ movement


def list_movement_sql(
    snapshots: str, outcomes: str, releases: Iterable[str], balances: str | None = None
) -> str:
    """SELECT of ``gold.list_movement`` rows for ``releases``.

    For release R and the release P before it, every loan on the list at P or at R:

    - ``from_status``: its tier at P, or ``not_listed``.
    - ``to_status``: its tier at R; ``off_list`` if it is active at R without payment trouble;
      ``defaulted`` if it left the book by defaulting (``loan_outcomes`` at P has a
      ``default_month`` up to R); otherwise ``exited`` (prepaid or another exit).
    - ``upb``: ``current_upb`` at P. A loan with no snapshot at P (in default then, 90+ days late
      and not in forbearance, and since cured; or not yet acquired) takes its balance in month P from
      ``balances`` (monthly rows with ``loan_id``, ``month`` and ``current_upb``: silver
      ``fannie_performance``), or 0 without it or a row there.

    ``snapshots`` must hold P and R, ``outcomes`` P.
    """
    rel = _release_list(releases)
    bal_join = (
        f"LEFT JOIN {balances} hb ON hb.loan_id = l.loan_id AND hb.month = l.prev_month"
        if balances is not None
        else "LEFT JOIN (SELECT NULL::DOUBLE AS current_upb) hb ON false"
    )
    return f"""
        WITH flags AS (
            SELECT loan_id, release_month, {rules.TIER} AS tier, current_upb, servicer
            FROM {snapshots}
        ),
        pairs AS (
            SELECT release_month, (release_month - INTERVAL 3 MONTH)::DATE AS prev_month
            FROM (SELECT unnest([{rel}]) AS release_month)
        ),
        loans AS (
            SELECT p.release_month, p.prev_month, f.loan_id
            FROM pairs p JOIN flags f ON f.release_month IN (p.release_month, p.prev_month)
            WHERE f.tier IS NOT NULL
            GROUP BY ALL
        ),
        st AS (
            SELECT l.release_month, fp.tier AS prev_tier, fn.tier AS now_tier,
                   fn.loan_id IS NOT NULL AS in_snapshot_now,
                   coalesce(o.default_month <= l.release_month, false) AS defaulted,
                   coalesce(fp.current_upb, hb.current_upb, 0) AS prev_upb,
                   coalesce(fn.servicer, fp.servicer, '{SERVICER_NOT_REPORTED}') AS servicer
            FROM loans l
            LEFT JOIN flags fp ON fp.loan_id = l.loan_id AND fp.release_month = l.prev_month
            LEFT JOIN flags fn ON fn.loan_id = l.loan_id AND fn.release_month = l.release_month
            LEFT JOIN {outcomes} o ON o.loan_id = l.loan_id AND o.release_month = l.prev_month
            {bal_join}
        )
        SELECT release_month,
               coalesce('tier_' || prev_tier, 'not_listed') AS from_status,
               CASE WHEN now_tier IS NOT NULL THEN 'tier_' || now_tier
                    WHEN in_snapshot_now THEN 'off_list'
                    WHEN defaulted THEN 'defaulted'
                    ELSE 'exited' END AS to_status,
               servicer,
               count(*) AS loans,
               sum(prev_upb)::DOUBLE AS upb
        FROM st
        GROUP BY ALL"""  # noqa: S608 - table names, not user input


def build_list_movement(
    release: str,
    snapshots: pd.DataFrame | str,
    outcomes: pd.DataFrame | str,
    *,
    balances: pd.DataFrame | str | None = None,
    con: duckdb.DuckDBPyConnection | None = None,
) -> pd.DataFrame:
    """``gold.list_movement`` for release R, in the gold column order.

    ``snapshots`` must hold R and the release before it, ``outcomes`` the release before it;
    ``balances`` as in :func:`list_movement_sql`.
    """
    con = con if con is not None else duckdb.connect()
    prev = previous_release(release)
    months = f"release_month IN ({_release_list([prev, release])})"
    snap = _view(con, "_lm_snapshots", snapshots, months)
    out = _view(con, "_lm_outcomes", outcomes, f"release_month = DATE '{parse_release(prev).isoformat()}'")
    found = {str(v)[:7] for (v,) in con.execute(f"SELECT DISTINCT release_month FROM {snap}").fetchall()}  # noqa: S608
    missing = [r for r in (prev, release) if r not in found]
    if missing:
        raise ValueError(f"list_movement for {release} needs snapshots of {missing}")
    prev_day = parse_release(prev).isoformat()
    bal = _view(con, "_lm_balances", balances, f"month = DATE '{prev_day}'") if balances is not None else None
    df = con.execute(list_movement_sql(snap, out, [release], bal) + " ORDER BY ALL").df()
    return df[list(LIST_MOVEMENT.names)].reset_index(drop=True)
