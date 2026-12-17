"""The risk steps and the serving export, as called by the DAGs (D7, #19).

Each function runs one step for one release, with DuckDB reading the gold and silver
parquet straight from S3 (httpfs; the instance role signs the reads) and the results
written back as one parquet file per release partition:

- ``run_rules``: ``rules.loan_flags_sql`` over the release's snapshots -> ``gold/loan_flags``.
- ``run_retrain``: ``retrain.retrain`` (refit, champion check, order check: one call,
  docs/model.md 9) -> a ``gold/model_registry`` row and ``models/{version}/model.json``.
- ``run_scores``: the model in use scores the payment-trouble loans -> ``gold/loan_scores``.
- ``run_watchlist``: ``watchlist.build_watchlist`` and ``build_list_movement`` ->
  ``gold/watchlist``, ``gold/list_movement``.
- ``run_fairness``: ``fairness.build_fairness_report`` with the HMDA bands ->
  ``gold/fairness_report``.
- ``run_export``: the ten serving tables into ``serving/{release}/loansight.duckdb``
  (shared SQL in ``loansight_common.serving_sql``), checked by ``check_duckdb``, then
  ``serving/{release}/pointer.json`` and ``serving/staging.json`` last. Production reads
  ``serving/production.json``, which only ``serving_promote.promote`` writes.

Every write replaces its whole partition, so a rerun of any step is safe; only
``run_retrain`` appends (a registry row per retrain), so it skips itself when the
release already has one (``model_version`` ``{release}_r1``) unless ``force``.

``loansight_risk`` and its dependencies import lazily, so parsing the DAGs stays cheap.
"""

from __future__ import annotations

import hashlib
import logging
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from loansight import storage
from loansight.config import Settings, get_settings

if TYPE_CHECKING:
    import duckdb
    import pandas as pd

log = logging.getLogger(__name__)

# The releases around Fannie Mae's move to the 2023 metro codes (docs/data.md, HMDA context):
# loans seen under both codes in these two releases give the old-to-new metro map.
MSA_SWITCH_RELEASES = ("2025-06", "2026-06")
MSA_CROSSWALK_MIN_LOANS = 50
# The pointer staging's API reads (the newest build). Production: serving/production.json.
STAGING_POINTER = "staging.json"


# ----------------------------------------------------------------------- paths and connections


def _gold_key(cfg: Settings, *parts: str) -> str:
    return cfg.path(cfg.gold_prefix, *parts)


def _gold_uri(cfg: Settings, *parts: str) -> str:
    return f"s3://{cfg.s3_bucket}/{_gold_key(cfg, *parts)}"


def _gold_glob(cfg: Settings, table: str) -> str:
    return f"{_gold_uri(cfg, table)}/release=*/*.parquet"


def _silver_glob(cfg: Settings, table: str) -> str:
    return f"s3://{cfg.s3_bucket}/{cfg.path(cfg.silver_prefix, table)}/*/*.parquet"


def _tmp_dir(cfg: Settings) -> Path:
    d = Path(cfg.shared_dir, "risk_tmp")
    d.mkdir(parents=True, exist_ok=True)
    return d


def connect(cfg: Settings) -> duckdb.DuckDBPyConnection:
    """A DuckDB connection that can read and write the lake over S3.

    ``credential_chain`` picks up the instance role on EC2 and env keys locally;
    ``S3_ENDPOINT_URL`` (the local stack's fake S3) is honoured when set.
    """
    import duckdb

    con = duckdb.connect()
    con.execute("INSTALL httpfs; LOAD httpfs;")
    endpoint = ""
    if cfg.s3_endpoint_url:
        host = cfg.s3_endpoint_url.split("://", 1)[-1].rstrip("/")
        use_ssl = str(cfg.s3_endpoint_url.startswith("https")).lower()
        endpoint = f", ENDPOINT '{host}', URL_STYLE 'path', USE_SSL {use_ssl}"
    con.execute(
        "CREATE OR REPLACE SECRET loansight "
        f"(TYPE s3, PROVIDER credential_chain, REGION '{cfg.aws_region}'{endpoint})"
    )
    con.execute(f"SET temp_directory = '{_tmp_dir(cfg) / 'duckdb'}'")
    return con


def _dates(releases: list[str]) -> str:
    from loansight_common.releases import parse_release

    return ", ".join(f"DATE '{parse_release(r).isoformat()}'" for r in releases)


def gold_view(
    con: duckdb.DuckDBPyConnection,
    cfg: Settings,
    table: str,
    name: str,
    releases: list[str] | None = None,
) -> str:
    """A view over a gold table's partitions, optionally only the given releases."""
    where = f"WHERE release_month IN ({_dates(releases)})" if releases else ""
    con.execute(
        f"CREATE OR REPLACE TEMP VIEW {name} AS "  # noqa: S608 - internal table names, no user input
        f"SELECT * FROM read_parquet('{_gold_glob(cfg, table)}', union_by_name = true) {where}"
    )
    return name


def hmda_view(con: duckdb.DuckDBPyConnection, cfg: Settings, name: str) -> str:
    """gold/hmda_context, every year. It is laid out by year, not release
    (gold_hmda.py writes hmda_context/hmda_year=<y>/), and the year is only in
    the folder name, so it comes from the path."""
    con.execute(
        f"CREATE OR REPLACE TEMP VIEW {name} AS "  # noqa: S608 - internal names, no user input
        f"SELECT * REPLACE (CAST(hmda_year AS INTEGER) AS hmda_year) FROM read_parquet("
        f"'{_gold_uri(cfg, 'hmda_context')}/hmda_year=*/*.parquet', hive_partitioning = true)"
    )
    return name


def registry_view(con: duckdb.DuckDBPyConnection, cfg: Settings, name: str) -> str:
    """gold/model_registry: one file per model version (run_retrain writes
    model_registry/<version>.parquet), not release partitions."""
    con.execute(
        f"CREATE OR REPLACE TEMP VIEW {name} AS "  # noqa: S608 - internal names, no user input
        f"SELECT * FROM read_parquet('{_gold_uri(cfg, 'model_registry')}/*.parquet', union_by_name = true)"
    )
    return name


def performance_view(con: duckdb.DuckDBPyConnection, cfg: Settings, name: str) -> str:
    """Silver fannie_performance in the shape loansight_common.serving_sql expects.

    Field 102 (borrower_assistance) is empty in the months before Fannie Mae filled it (2019 to
    early 2020) and field 42 (modified) is empty on some rows: an empty code is not in forbearance
    and not modified, as gold reads it (in_forbearance_now in gold_fannie_mae.py). loan_history's
    in_forbearance is NOT NULL in the contract.
    """
    con.execute(
        f"""CREATE OR REPLACE TEMP VIEW {name} AS
        SELECT loan_id, period AS month, months_delinquent,
               coalesce(borrower_assistance = 'F', false) AS in_forbearance,
               coalesce(modified = 'Y', false) AS modified,
               current_upb, current_interest_rate, zero_balance_code, zero_balance_date,
               acq_quarter AS acquisition_quarter
        FROM read_parquet('{_silver_glob(cfg, "fannie_performance")}', hive_partitioning = true)"""  # noqa: S608
    )
    return name


def typed_select(table: str, source_sql: str) -> str:
    """``source_sql`` with every column cast to its type in GOLD_TABLES[table], in schema order.

    Written from a DataFrame, a column that is null on every row of one release has no type,
    and Parquet stores it as NULL. Reading several releases then fails when such a file comes
    first ("failed to cast column ... from BIGINT to NULL": the 2022-03_r1 registry row's
    champion columns, risk-backfill-3, Dec 15 2026). Casting to the contract types makes every
    file of a table agree.
    """
    from loansight_common.schemas import GOLD_TABLES

    cols = ", ".join(f'CAST("{c.name}" AS {c.type.duckdb}) AS "{c.name}"' for c in GOLD_TABLES[table].columns)
    return f"SELECT {cols} FROM ({source_sql})"  # noqa: S608 - schema names, no user input


def _write_release_parquet(
    con: duckdb.DuckDBPyConnection, cfg: Settings, table: str, release: str, source_sql: str
) -> int:
    """COPY the SELECT to one parquet file and replace the release's partition with it."""
    from loansight_common.releases import parse_release

    month = parse_release(release).isoformat()[:7]
    local = _tmp_dir(cfg) / f"{table}_{month}.parquet"
    con.execute(f"COPY ({typed_select(table, source_sql)}) TO '{local}' (FORMAT PARQUET, COMPRESSION ZSTD)")
    rows = con.execute(f"SELECT count(*) FROM read_parquet('{local}')").fetchone()[0]  # noqa: S608
    prefix = f"{_gold_key(cfg, table)}/release={month}/"
    storage.delete_prefix(cfg, prefix)
    storage.upload_file(cfg, str(local), f"{prefix}part-00000.parquet")
    local.unlink(missing_ok=True)
    log.info("gold/%s/release=%s: %s rows", table, month, rows)
    return int(rows)


def latest_gold_release(cfg: Settings | None = None) -> str:
    """The newest release in gold/loan_snapshots, as YYYY-MM."""
    from loansight_common.releases import format_release

    cfg = cfg or get_settings()
    con = connect(cfg)
    row = con.execute(
        f"SELECT max(release_month) FROM read_parquet('{_gold_glob(cfg, 'loan_snapshots')}')"  # noqa: S608
    ).fetchone()
    return format_release(row[0])


# ------------------------------------------------------------------------------- the registry


def registry_df(con: duckdb.DuckDBPyConnection, cfg: Settings) -> pd.DataFrame | None:
    """Every model_registry row, oldest retrain first; None when there has been none."""
    keys = [
        k for k in storage.list_keys(cfg, _gold_key(cfg, "model_registry") + "/") if k.endswith(".parquet")
    ]
    if not keys:
        return None
    uris = ", ".join(f"'s3://{cfg.s3_bucket}/{k}'" for k in keys)
    # union_by_name: rows written before every file was typed (typed_select) may hold a NULL-typed
    # column; matching by name lets the typed files set the type.
    return con.execute(
        f"SELECT * FROM read_parquet([{uris}], union_by_name = true) ORDER BY trained_at"  # noqa: S608
    ).df()


def model_in_use(registry: pd.DataFrame | None) -> tuple[str, str] | None:
    """(model_version, artifact_path) of the model in use after every champion check so far."""
    if registry is None or registry.empty:
        return None
    in_use: tuple[str, str] | None = None
    for row in registry.sort_values("trained_at").itertuples():
        if bool(row.promoted) or in_use is None:
            in_use = (str(row.model_version), str(row.artifact_path))
    return in_use


def scoring_model(release: str, registry: pd.DataFrame | None) -> tuple[str, str] | None:
    """(model_version, artifact_path) that scores ``release``: its own model when that was promoted.

    When the release's own model is missing or was not promoted, the newest promoted model trained
    on this release or an earlier one scores it (never a model from a later release). A model from
    a later release did not exist when the release was scored, so using it would be a look-ahead.
    """
    if registry is None or registry.empty:
        return None
    own = registry[registry["model_version"] == f"{release}_r1"].sort_values("trained_at")
    if not own.empty and bool(own.iloc[-1]["promoted"]):
        return (str(own.iloc[-1]["model_version"]), str(own.iloc[-1]["artifact_path"]))
    earlier = registry[
        registry["model_version"].str.split("_").str[0].le(release) & registry["promoted"].astype(bool)
    ]
    if earlier.empty:
        return None
    last = earlier.sort_values("trained_at").iloc[-1]
    return (str(last["model_version"]), str(last["artifact_path"]))


def _load_model(cfg: Settings, artifact_path: str):
    from loansight_risk.model import Model

    key = artifact_path.split(f"{cfg.s3_bucket}/", 1)[-1].rstrip("/") + "/model.json"
    local = _tmp_dir(cfg) / "model_in_use.json"
    if not storage.download_file(cfg, key, str(local)):
        raise FileNotFoundError(f"model file missing: s3://{cfg.s3_bucket}/{key}")
    return Model.load(local)


# ------------------------------------------------------------------------------- the six steps


def run_rules(release: str, cfg: Settings | None = None) -> dict[str, Any]:
    """gold/loan_flags for the release, from rules.loan_flags_sql over its snapshots."""
    from loansight_risk import rules

    cfg = cfg or get_settings()
    con = connect(cfg)
    snap = gold_view(con, cfg, "loan_snapshots", "_rt_snapshots", [release])
    rows = _write_release_parquet(con, cfg, "loan_flags", release, rules.loan_flags_sql(snap))
    flagged = con.execute(
        f"SELECT count(*) FROM ({rules.loan_flags_sql(snap)}) WHERE payment_trouble"  # noqa: S608
    ).fetchone()[0]
    return {"rows": rows, "payment_trouble": int(flagged)}


def run_retrain(release: str, cfg: Settings | None = None, *, force: bool = False) -> dict[str, Any]:
    """One retrain for the release: refit, champion and order checks, registry row, model file."""
    from loansight_risk import retrain as rt

    cfg = cfg or get_settings()
    con = connect(cfg)
    registry = registry_df(con, cfg)
    if registry is not None and not force:
        mine = registry["model_version"].astype(str).str.startswith(f"{release}_r")
        if mine.any():
            version = registry.loc[mine, "model_version"].iloc[-1]
            log.info("retrain for %s already in the registry (%s): skipping", release, version)
            current = model_in_use(registry)
            return {"model_version": str(version), "in_use": current[0], "skipped": True}

    current = model_in_use(registry)
    model = _load_model(cfg, current[1]) if current else None
    releases = [*rt.training_releases(release), rt.holdout_for(release)]
    snap = gold_view(con, cfg, "loan_snapshots", "_rt_snapshots", releases)
    out = gold_view(con, cfg, "loan_outcomes", "_rt_outcomes", releases)
    result = rt.retrain(
        release,
        snap,
        out,
        model,
        registry=registry,
        con=con,
        artifact_root=f"s3://{cfg.s3_bucket}/{cfg.path('models')}",
        code_commit=os.environ.get("LOANSIGHT_PIPELINE_SHA", ""),
    )

    version = result.registry_row["model_version"]
    local_dir = _tmp_dir(cfg) / version
    saved = result.refit.save(local_dir)
    storage.upload_file(cfg, str(saved), cfg.path("models", version, "model.json"))
    row = rt.registry_frame([result.registry_row])
    con.register("_rt_registry_row", row)
    local = _tmp_dir(cfg) / f"registry_{version}.parquet"
    typed = typed_select("model_registry", "SELECT * FROM _rt_registry_row")
    con.execute(f"COPY ({typed}) TO '{local}' (FORMAT PARQUET)")
    storage.upload_file(cfg, str(local), _gold_key(cfg, "model_registry", f"{version}.parquet"))
    local.unlink(missing_ok=True)
    return {
        "model_version": version,
        "in_use": result.in_use.model_version,
        "promoted": result.registry_row["promoted"],
        "decision": result.registry_row["decision"],
        "holdout_pr_auc": result.metrics["holdout_pr_auc"],
        "train_rows": result.metrics["train_rows"],
    }


def run_scores(release: str, cfg: Settings | None = None) -> dict[str, Any]:
    """gold/loan_scores for the release, scored by the model that scored it (see :func:`scoring_model`)."""
    from loansight_risk import retrain as rt

    cfg = cfg or get_settings()
    con = connect(cfg)
    current = scoring_model(release, registry_df(con, cfg))
    if current is None:
        raise RuntimeError(f"no model in the registry: run retrain before scoring {release}")
    model = _load_model(cfg, current[1])
    snap = gold_view(con, cfg, "loan_snapshots", "_sc_snapshots", [release])
    scores = rt.score_trouble_loans(model, release, snap, con=con)
    con.register("_sc_scores", scores)
    rows = _write_release_parquet(con, cfg, "loan_scores", release, "SELECT * FROM _sc_scores")
    return {"rows": rows, "model_version": current[0]}


def run_watchlist(release: str, cfg: Settings | None = None) -> dict[str, Any]:
    """gold/watchlist and gold/list_movement for the release."""
    from loansight_common.releases import parse_release, previous_release
    from loansight_risk import retrain as rt
    from loansight_risk import watchlist as wl

    cfg = cfg or get_settings()
    con = connect(cfg)
    prev = previous_release(release)
    registry = registry_df(con, cfg)
    sources = rt.order_sources(registry, release) if registry is not None else dict(wl.RULE_ORDER)

    snap = gold_view(con, cfg, "loan_snapshots", "_wl_snapshots", [prev, release])
    scores = gold_view(con, cfg, "loan_scores", "_wl_scores", [release])
    prev_keys = list(storage.list_keys(cfg, f"{_gold_key(cfg, 'watchlist')}/release={prev}/"))
    previous = gold_view(con, cfg, "watchlist", "_wl_previous", [prev]) if prev_keys else None
    listed = wl.build_watchlist(release, snap, sources, scores=scores, previous=previous, con=con)
    con.register("_wl_listed", listed)
    rows = _write_release_parquet(con, cfg, "watchlist", release, "SELECT * FROM _wl_listed")

    out = gold_view(con, cfg, "loan_outcomes", "_wl_outcomes", [prev])
    perf = performance_view(con, cfg, "_wl_performance")
    prev_day = parse_release(prev).isoformat()
    con.execute(
        f"CREATE OR REPLACE TEMP VIEW _wl_balances AS "  # noqa: S608 - internal view name and date
        f"SELECT loan_id, month, current_upb FROM {perf} WHERE month = DATE '{prev_day}'"
    )
    moved = wl.build_list_movement(release, snap, out, balances="_wl_balances", con=con)
    con.register("_wl_moved", moved)
    moved_rows = _write_release_parquet(con, cfg, "list_movement", release, "SELECT * FROM _wl_moved")
    return {
        "listed": rows,
        "movement_rows": moved_rows,
        "order_sources": {str(k): v for k, v in sources.items()},
    }


def bands_view(con: duckdb.DuckDBPyConnection, cfg: Settings, name: str) -> str:
    """hmda_context's bands, plus a banded row for each old metro code a release still uses.

    Fannie Mae moved to the 2023 metro codes during late 2025 (docs/data.md, HMDA context). The
    old-to-new map comes from loans seen under both codes in the releases around the switch; an
    old code's counts are summed over its new metros and banded against that year's thirds, the
    same way the fixture build does it.
    """
    hmda = hmda_view(con, cfg, "_fb_hmda")
    snap_glob = _gold_glob(cfg, "loan_snapshots")
    before, after = (f"DATE '{r}-01'" for r in MSA_SWITCH_RELEASES)
    con.execute(
        f"""CREATE OR REPLACE TEMP VIEW {name} AS
        WITH moved AS (
            SELECT b.msa AS old_msa, a.msa AS new_msa, count(*) AS loans
            FROM read_parquet('{snap_glob}') b
            JOIN read_parquet('{snap_glob}') a USING (loan_id)
            WHERE b.release_month = {before} AND a.release_month = {after}
              AND b.msa <> a.msa AND b.msa <> '00000' AND a.msa <> '00000'
            GROUP BY 1, 2
            HAVING count(*) >= {MSA_CROSSWALK_MIN_LOANS}
        ),
        cuts AS (
            SELECT hmda_year,
                   quantile_cont(minority_share, [1.0/3, 2.0/3]) AS m_cuts,
                   quantile_cont(age62_share, [1.0/3, 2.0/3]) AS a_cuts
            FROM {hmda} GROUP BY 1
        ),
        old_codes AS (
            SELECT m.old_msa AS msa, h.hmda_year,
                   sum(h.minority) / nullif(sum(h.race_known), 0) AS m_share,
                   sum(h.age62) / nullif(sum(h.age_known), 0) AS a_share
            FROM moved m JOIN {hmda} h ON h.msa = m.new_msa
            GROUP BY 1, 2
        )
        SELECT msa, hmda_year, minority_band, age62_band FROM {hmda}
        UNION ALL
        SELECT o.msa, o.hmda_year,
               CASE WHEN o.m_share IS NULL THEN NULL
                    WHEN o.m_share <= c.m_cuts[1] THEN 'low'
                    WHEN o.m_share <= c.m_cuts[2] THEN 'middle' ELSE 'high' END,
               CASE WHEN o.a_share IS NULL THEN NULL
                    WHEN o.a_share <= c.a_cuts[1] THEN 'low'
                    WHEN o.a_share <= c.a_cuts[2] THEN 'middle' ELSE 'high' END
        FROM old_codes o JOIN cuts c USING (hmda_year)"""  # noqa: S608
    )
    return name


def run_fairness(release: str, cfg: Settings | None = None) -> dict[str, Any]:
    """gold/fairness_report for the release."""
    from loansight_risk import fairness as fr

    cfg = cfg or get_settings()
    con = connect(cfg)
    snap = gold_view(con, cfg, "loan_snapshots", "_fr_snapshots", [release])
    out = gold_view(con, cfg, "loan_outcomes", "_fr_outcomes", [release])
    watch = gold_view(con, cfg, "watchlist", "_fr_watchlist", [release])
    bands = bands_view(con, cfg, "_fr_bands")
    report = fr.build_fairness_report(release, snap, out, watch, bands, con=con)
    con.register("_fr_report", report)
    rows = _write_release_parquet(con, cfg, "fairness_report", release, "SELECT * FROM _fr_report")
    return {"rows": rows, "hmda_year": fr.hmda_year_for(release)}


# The releases whose fairness_report each run rebuilds: the same four whose
# loan_outcomes gold refreshes (OUTCOME_RELEASES_BACK in gold_fannie_mae.py).
FAIRNESS_RELEASES_BACK = 4


def fairness_refresh_releases(release: str) -> list[str]:
    """The four releases before ``release`` that can have a fairness report, oldest first."""
    from loansight_common.releases import parse_release, previous_release
    from loansight_common.schemas import FIRST_SERVED_RELEASE

    out: list[str] = []
    r = release
    for _ in range(FAIRNESS_RELEASES_BACK):
        r = previous_release(r)
        if parse_release(r) < parse_release(FIRST_SERVED_RELEASE):
            break
        out.append(r)
    return out[::-1]


def refresh_previous_fairness(release: str, cfg: Settings | None = None) -> dict[str, Any]:
    """Rebuild gold/fairness_report for the four releases before ``release``.

    Their loan_outcomes were just refreshed by gold, so precision, recall and
    actual_rate fill in as each outcome window completes, and the HMDA year
    moves to a newer one once it is loaded. Written once at their own run,
    they would stay null for good (#19). A release with no watchlist yet has
    nothing to report on and is skipped.
    """
    cfg = cfg or get_settings()
    refreshed: dict[str, Any] = {}
    for r in fairness_refresh_releases(release):
        if not any(True for _ in storage.list_keys(cfg, f"{_gold_key(cfg, 'watchlist')}/release={r}/")):
            log.info("fairness refresh: %s has no watchlist; skipping", r)
            continue
        refreshed[r] = run_fairness(r, cfg)
    return refreshed


# ------------------------------------------------------------------------------------- export


def served_releases(con: duckdb.DuckDBPyConnection, cfg: Settings, release: str) -> list[str]:
    """Every release in gold/watchlist up to ``release``, oldest first; raises on gaps."""
    from loansight_common.releases import format_release, parse_release, previous_release
    from loansight_common.schemas import FIRST_SERVED_RELEASE

    rows = con.execute(
        f"SELECT DISTINCT release_month FROM read_parquet('{_gold_glob(cfg, 'watchlist')}') "  # noqa: S608
        f"WHERE release_month <= DATE '{parse_release(release).isoformat()}' ORDER BY 1"
    ).fetchall()
    served = [format_release(r[0]) for r in rows]
    expected: list[str] = []
    r = release
    while parse_release(r) >= parse_release(FIRST_SERVED_RELEASE):
        expected.append(r)
        r = previous_release(r)
    expected.reverse()
    if served != expected:
        raise RuntimeError(f"watchlist releases {served} do not match the expected {expected}")
    return served


def run_export(release: str, cfg: Settings | None = None) -> dict[str, Any]:
    """The serving file for the release, checked, uploaded, and the pointer flipped last."""
    from loansight_common import serving_sql as sv
    from loansight_common.schemas import SERVING_TABLES, ServingPointer, check_duckdb

    cfg = cfg or get_settings()
    con = connect(cfg)
    served = served_releases(con, cfg, release)
    live = f"DATE '{served[-1]}-01'"
    con.execute(
        f"CREATE OR REPLACE TEMP VIEW _ex_served AS SELECT unnest([{_dates(served)}]) AS release_month"
    )

    snap = gold_view(con, cfg, "loan_snapshots", "_ex_snapshots", served)
    flags = gold_view(con, cfg, "loan_flags", "_ex_flags", served)
    out = gold_view(con, cfg, "loan_outcomes", "_ex_outcomes", served)
    scores = gold_view(con, cfg, "loan_scores", "_ex_scores", served)
    watch = gold_view(con, cfg, "watchlist", "_ex_watchlist", served)
    moved = gold_view(con, cfg, "list_movement", "_ex_movement", served)
    fair = gold_view(con, cfg, "fairness_report", "_ex_fairness", served)
    registry = registry_view(con, cfg, "_ex_registry")
    perf = performance_view(con, cfg, "_ex_performance")
    # design_check is one file, not release partitions: the one-off upload of R4's result
    # (docs/operations.md, backfill steps 3 and 4). In the contract since U2 (SCHEMA_VERSION 5).
    con.execute(
        "CREATE OR REPLACE TEMP VIEW _ex_design AS SELECT * FROM read_parquet("  # noqa: S608
        f"'s3://{cfg.s3_bucket}/{_gold_key(cfg, 'design_check')}/*.parquet')"
    )

    con.execute(
        "CREATE TEMP TABLE _ex_listed AS "
        + sv.listed_loans_sql(watch, snap, flags, out, scores, "_ex_served", live)
    )
    sources = {
        # The names are the temp views made above, never user input.
        "watchlist": f"SELECT * FROM {watch}",  # noqa: S608
        "list_movement": f"SELECT * FROM {moved}",  # noqa: S608
        "loan_flags": f"SELECT * FROM {flags} WHERE payment_trouble",  # noqa: S608
        "fairness_report": f"SELECT * FROM {fair}",  # noqa: S608
        "model_registry": f"SELECT * FROM {registry}",  # noqa: S608
        "design_check": "SELECT * FROM _ex_design",
        "listed_loans": "SELECT * FROM _ex_listed",
        "typical_values": sv.typical_values_sql("_ex_listed"),
        "queue_results": sv.queue_results_sql(watch, "_ex_listed"),
        "loan_history": sv.loan_history_sql("_ex_listed", perf),
        "portfolio_summary": sv.portfolio_summary_sql(snap, flags, out, scores, watch, "_ex_served", live),
        "code_labels": sv.code_labels_sql(),
        "loan_index": sv.loan_index_sql(snap, perf),
    }

    out_db = _tmp_dir(cfg) / "loansight.duckdb"
    out_db.unlink(missing_ok=True)
    con.execute(f"ATTACH '{out_db}' AS out")
    for tname, table in SERVING_TABLES.items():
        con.execute(
            table.duckdb_ddl().replace(f'CREATE TABLE "{tname}"', f'CREATE TABLE out.main."{tname}"', 1)
        )
        cols = ", ".join(f'"{c}"' for c in table.names)
        con.execute(
            f'INSERT INTO out.main."{tname}" ({cols}) SELECT {cols} FROM ({sources[tname]}) ORDER BY ALL'  # noqa: S608
        )
    con.execute("DETACH out")

    import duckdb

    check_con = duckdb.connect(str(out_db), read_only=True)
    problems = check_duckdb(check_con)
    model_version = check_con.execute(
        "SELECT model_version FROM model_registry WHERE promoted ORDER BY holdout_release DESC LIMIT 1"
    ).fetchone()[0]
    check_con.close()
    if problems:
        raise RuntimeError(f"serving file failed the contract check: {problems}")

    data = out_db.read_bytes()
    file_key = cfg.path("serving", release, "loansight.duckdb")
    storage.upload_file(cfg, str(out_db), file_key)
    pointer = ServingPointer(
        live_release=release,
        served_releases=served,
        path=f"serving/{release}/loansight.duckdb",
        sha256=hashlib.sha256(data).hexdigest(),
        size_bytes=len(data),
        model_version=model_version,
        built_at=datetime.now(UTC).replace(microsecond=0),
    )
    body = pointer.model_dump(mode="json")
    # Every build is kept under its release (promote reads it from there), and staging follows the newest.
    storage.put_json(cfg, cfg.path("serving", release, "pointer.json"), body)
    storage.put_json(cfg, cfg.path("serving", STAGING_POINTER), body)
    out_db.unlink(missing_ok=True)
    log.info("serving file live on staging: %s (%s releases, model %s)", file_key, len(served), model_version)
    from loansight.api_reload import reload_api

    reload_api(cfg)  # staging's API serves the new file now; a failure only means it waits for its timer
    return body
