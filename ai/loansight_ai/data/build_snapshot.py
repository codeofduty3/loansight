"""Build the serving snapshot the agents query (one self-contained DuckDB file per data version).

    serving/loansight_{data_version}.duckdb   tables: loan_features, loan_scores, vintage_summary,
                                              [hmda_context], data_dictionary, snapshot_meta
    serving/current.json                      {"data_version", "path", "model_version", "built_at"}

Why a materialized file rather than views over Parquet: the query engine can then run with
external file access disabled, and a refresh is an atomic pointer flip; running queries keep the
old file until they finish. ``data_version`` is a hash of the input partition manifests and the
model version, so cached agent answers are invalidated exactly when the data changes.

Usage:
    python -m loansight_ai.data.build_snapshot
"""

from __future__ import annotations

import argparse
import hashlib
import logging
from datetime import UTC, datetime
from pathlib import Path

import duckdb

from loansight_ai.config import get_settings
from loansight_ai.contracts import GOLD_LOAN_FEATURES
from loansight_ai.data.build_gold import sql_literal
from loansight_ai.models.registry import atomic_write_json, champion_version

log = logging.getLogger(__name__)
KEEP_SNAPSHOTS = 3

TABLE_DESCRIPTIONS = {
    "loan_features": "One row per sampled loan (20% of Fannie Mae acquisitions): origination "
    "attributes and the 36-month default outcome.",
    "loan_scores": "One row per loan: champion model probability of default, risk decile and top 3 "
    "drivers. Join to loan_features on loan_id.",
    "vintage_summary": "Pre-aggregated by acquisition_quarter x property_state: loan counts, default "
    "rates and average risk. Prefer this table for rates by quarter or state.",
    "hmda_context": "HMDA home-purchase denial rates by metro x year. Context only, not a model input.",
}

COLUMN_DESCRIPTIONS = {
    "loan_scores": {
        "loan_id": "Loan identifier; joins to loan_features.loan_id",
        "acquisition_quarter": "Acquisition quarter, e.g. '2020Q1'",
        "model_version": "Model that produced the score",
        "pd_raw": "Uncalibrated model probability",
        "pd_calibrated": "Calibrated probability of default within 36 months (0-1)",
        "risk_decile": "1 = lowest risk ... 10 = highest risk (watchlist candidates)",
        "driver_1_feature": "Feature with the largest absolute contribution to this loan's score",
        "driver_1_logodds": "Contribution of driver 1 to log-odds (positive = raises risk)",
        "driver_2_feature": "Second largest driver",
        "driver_2_logodds": "Contribution of driver 2",
        "driver_3_feature": "Third largest driver",
        "driver_3_logodds": "Contribution of driver 3",
        "scored_at": "UTC time the score was computed",
    },
    "vintage_summary": {
        "acquisition_quarter": "Acquisition quarter, e.g. '2020Q1'",
        "property_state": "Two-letter property state",
        "loans": "Number of sampled loans",
        "conditional_loans": "Loans in the conditional (primary) population",
        "defaults": "Loans that defaulted within 36 months",
        "default_rate_conditional": "defaults / conditional_loans (0-1); the primary default rate",
        "default_rate_unconditional": "defaults / loans (0-1); prepaid loans count as non-defaults",
        "mean_pd_calibrated": "Average model probability of default (0-1)",
        "avg_credit_score": "Average credit score",
        "avg_ltv": "Average original LTV, percent",
        "avg_dti": "Average DTI, percent",
        "avg_interest_rate": "Average note rate, percent",
    },
}


def _partition_digest(root: Path) -> list[str]:
    return sorted(
        str(p.relative_to(root)) + ":" + hashlib.sha256(p.read_bytes()).hexdigest()
        for p in root.glob("*/*/manifest.json")
    )


def compute_data_version(gold_dir: Path, model_version: str) -> str:
    h = hashlib.sha256(model_version.encode())
    for table in ("loan_features", "loan_scores", "hmda_context"):
        for line in _partition_digest(gold_dir / table):
            h.update(line.encode())
    return h.hexdigest()[:12]


def build_snapshot(gold_dir: Path, serving_dir: Path, model_version: str) -> dict:
    lf = gold_dir / "loan_features"
    ls = gold_dir / "loan_scores"
    if not any(lf.glob("*/*/part-0.parquet")):
        raise FileNotFoundError(f"no gold loan_features in {lf}")
    if not any(ls.glob("*/*/part-0.parquet")):
        raise FileNotFoundError(f"no loan_scores in {ls}; run loansight_ai.models.score_batch")

    data_version = compute_data_version(gold_dir, model_version)
    serving_dir.mkdir(parents=True, exist_ok=True)
    final = serving_dir / f"loansight_{data_version}.duckdb"
    tmp = serving_dir / f".building_{data_version}.duckdb"
    tmp.unlink(missing_ok=True)

    con = duckdb.connect(str(tmp))

    def glob(p: Path) -> str:
        return sql_literal(p / "*" / "*" / "part-0.parquet")

    cols = ", ".join(GOLD_LOAN_FEATURES)
    con.execute(
        f"CREATE TABLE loan_features AS SELECT {cols} FROM read_parquet({glob(lf)}) "  # noqa: S608 - trusted identifiers, escaped values
        f"ORDER BY acquisition_quarter, loan_id"
    )
    con.execute(
        f"CREATE TABLE loan_scores AS SELECT * EXCLUDE (acq_year, acq_quarter) "  # noqa: S608 - trusted identifiers, escaped values
        f"FROM read_parquet({glob(ls)}, hive_partitioning=true)"
    )
    stale = con.execute(
        "SELECT count(*) FROM loan_scores WHERE model_version <> ?", [model_version]
    ).fetchone()[0]
    if stale:
        raise RuntimeError(f"{stale} scores from a non-champion model; re-run score_batch")
    con.execute("CREATE UNIQUE INDEX loan_features_pk ON loan_features (loan_id)")
    con.execute("CREATE UNIQUE INDEX loan_scores_pk ON loan_scores (loan_id)")
    orphans = con.execute(
        "SELECT count(*) FROM loan_features f ANTI JOIN loan_scores s USING (loan_id)"
    ).fetchone()[0]
    if orphans:
        raise RuntimeError(f"{orphans} loans have no score; re-run score_batch")

    con.execute("""
        CREATE TABLE vintage_summary AS
        SELECT f.acquisition_quarter, f.property_state,
               count(*)                                           AS loans,
               count(*) FILTER (f.in_conditional_pop)             AS conditional_loans,
               count(*) FILTER (f.default_flag)                   AS defaults,
               round(count(*) FILTER (f.default_flag)
                     / nullif(count(*) FILTER (f.in_conditional_pop), 0), 6) AS default_rate_conditional,
               round(avg(f.default_flag::INT), 6)                 AS default_rate_unconditional,
               round(avg(s.pd_calibrated), 6)                     AS mean_pd_calibrated,
               round(avg(f.credit_score), 1)                      AS avg_credit_score,
               round(avg(f.orig_ltv), 2)                          AS avg_ltv,
               round(avg(f.dti), 2)                               AS avg_dti,
               round(avg(f.orig_interest_rate), 3)                AS avg_interest_rate
        FROM loan_features f JOIN loan_scores s USING (loan_id)
        GROUP BY ALL ORDER BY ALL""")

    tables = ["loan_features", "loan_scores", "vintage_summary"]
    hmda = gold_dir / "hmda_context"
    if any(hmda.glob("**/*.parquet")):
        src = sql_literal(hmda / "**" / "*.parquet")
        con.execute(f"CREATE TABLE hmda_context AS SELECT * FROM read_parquet({src})")  # noqa: S608 - trusted identifiers, escaped values
        tables.append("hmda_context")

    con.execute("""CREATE TABLE data_dictionary (table_name VARCHAR, column_name VARCHAR,
                   data_type VARCHAR, description VARCHAR, example_values VARCHAR)""")
    descriptions = {"loan_features": {k: v[1] for k, v in GOLD_LOAN_FEATURES.items()}, **COLUMN_DESCRIPTIONS}
    for t in tables:
        for name, dtype in con.execute(f"SELECT column_name, column_type FROM (DESCRIBE {t})").fetchall():  # noqa: S608 - trusted identifiers, escaped values
            examples = None
            if dtype == "VARCHAR" and name not in ("loan_id", "msa"):
                vals = con.execute(
                    f'SELECT DISTINCT "{name}" FROM {t} WHERE "{name}" IS NOT NULL ORDER BY 1 LIMIT 13'  # noqa: S608 - trusted identifiers, escaped values
                ).fetchall()
                if len(vals) <= 12:
                    examples = ", ".join(str(v[0]) for v in vals)
            con.execute(
                "INSERT INTO data_dictionary VALUES (?, ?, ?, ?, ?)",
                [t, name, dtype, descriptions.get(t, {}).get(name, ""), examples],
            )
    con.execute("CREATE TABLE table_catalog (table_name VARCHAR, description VARCHAR, row_count BIGINT)")
    for t in tables:
        n = con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]  # noqa: S608 - trusted identifiers, escaped values
        con.execute("INSERT INTO table_catalog VALUES (?, ?, ?)", [t, TABLE_DESCRIPTIONS.get(t, ""), n])

    built_at = datetime.now(UTC).isoformat(timespec="seconds")
    quarters = [
        r[0]
        for r in con.execute("SELECT DISTINCT acquisition_quarter FROM loan_features ORDER BY 1").fetchall()
    ]
    meta = {
        "data_version": data_version,
        "model_version": model_version,
        "built_at": built_at,
        "quarters": ",".join(quarters),
    }
    con.execute("CREATE TABLE snapshot_meta (key VARCHAR, value VARCHAR)")
    con.executemany("INSERT INTO snapshot_meta VALUES (?, ?)", list(meta.items()))
    con.execute("CHECKPOINT")
    con.close()

    tmp.replace(final)
    pointer = {**meta, "path": final.name, "tables": tables}
    atomic_write_json(serving_dir / "current.json", pointer)

    snapshots = sorted(serving_dir.glob("loansight_*.duckdb"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in snapshots[KEEP_SNAPSHOTS:]:
        old.unlink(missing_ok=True)
    return pointer


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    s = get_settings()
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--model-version", default=None, help="default: champion")
    a = p.parse_args(argv)
    mv = a.model_version or champion_version(s.models_dir)
    if mv is None:
        p.error("no champion model; train one first")
    ptr = build_snapshot(s.gold_dir, s.serving_dir, mv)
    log.info("snapshot %s (%s) for quarters %s", ptr["data_version"], ptr["path"], ptr["quarters"])


if __name__ == "__main__":
    main()
