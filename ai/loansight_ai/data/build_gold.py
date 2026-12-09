"""PoC gold builder: raw 20% sample (f1..f114, all VARCHAR) -> gold.loan_features (contract C1).

The label logic is a direct port of ``research/data-prototyping/scripts/build_stack.py`` (sections 1, 2, 6)
so the PoC reproduces the notebook numbers (e.g. 2020Q1 sample conditional default rate ~4.35%).
Economic joins are omitted (they failed the decision rule); HMDA context is Julio's pipeline.

Output layout (one partition per acquisition quarter, rebuilt idempotently):
    {gold_dir}/loan_features/acq_year=YYYY/acq_quarter=Qn/part-0.parquet
    {gold_dir}/loan_features/acq_year=YYYY/acq_quarter=Qn/manifest.json

Usage:
    python -m loansight_ai.data.build_gold --quarters 2019Q1 2020Q1 [--raw-dir ~/fannie_raw]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import re
import shutil
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

import duckdb

from loansight_ai.config import get_settings
from loansight_ai.contracts import (
    CENSORED_ZB_CODES,
    DEFAULT_ZB_CODES,
    DELINQUENCY_DEFAULT_MONTHS,
    GOLD_LOAN_FEATURES,
    LABEL_WINDOW_MONTHS,
    NON_DEFAULT_EXIT_ZB_CODES,
    NUMERIC_RANGES,
    PREPAID_ZB_CODES,
    RAW,
)

log = logging.getLogger(__name__)
QUARTER_RE = re.compile(r"^(\d{4})(Q[1-4])$")


class DataQualityError(RuntimeError):
    """A gate failed; the partition is not published."""


@dataclass
class QuarterManifest:
    acquisition_quarter: str
    source_file: str
    source_sha256: str
    source_rows: int
    loans: int
    conditional_pop: int
    defaults: int
    default_rate_conditional: float
    default_rate_unconditional: float
    null_credit_score_pct: float
    out_of_range: dict[str, int]
    duckdb_version: str
    built_at: str
    builder: str = "loansight_ai.data.build_gold (PoC)"


def _sql_list(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def _mmyyyy_to_month_index(col: str) -> str:
    """MMYYYY string -> integer month index (year*12 + month)."""
    return f"(try_cast(substr({col},3,4) AS INTEGER)*12 + try_cast(substr({col},1,2) AS INTEGER))"


def _mmyyyy_to_date(col: str) -> str:
    return (
        f"try_cast(make_date(try_cast(substr({col},3,4) AS INTEGER), "
        f"try_cast(substr({col},1,2) AS INTEGER), 1) AS DATE)"
    )


def sql_literal(value: str | Path) -> str:
    """Single-quoted SQL string literal (for statements DuckDB cannot prepare, e.g. CREATE VIEW)."""
    return "'" + str(value).replace("'", "''") + "'"


def _blank(col: str) -> str:
    return f"nullif(trim({col}), '')"


def gold_sql(source_relation: str, quarter: str) -> str:
    """SQL producing one row per loan in C1 column order from a raw relation."""
    r = RAW
    age = (
        f"{_mmyyyy_to_month_index(r['reporting_period'])} - "
        f"{_mmyyyy_to_month_index(r['first_payment_date'])} + 1"
    )
    dq = f"try_cast({r['delinquency_status']} AS INTEGER)"
    zb = _blank(r["zero_balance_code"])
    fb = f"coalesce({_blank(r['borrower_assistance_plan'])}, '')"
    w = LABEL_WINDOW_MONTHS
    default_event = (
        f"(({dq} >= {DELINQUENCY_DEFAULT_MONTHS} AND {fb} <> 'F') OR {zb} IN ({_sql_list(DEFAULT_ZB_CODES)}))"
    )
    year = int(quarter[:4])

    return f"""
    WITH ev AS (
        SELECT {r["loan_id"]} AS loan_id, {age} AS age,
               {default_event} AS is_default_event, {zb} AS zb
        FROM {source_relation}
    ),
    lab AS (
        SELECT loan_id,
               max(age) AS max_loan_age,
               coalesce(bool_or(is_default_event AND age <= {w}), false) AS def36,
               min(CASE WHEN is_default_event AND age <= {w} THEN age END) AS months_to_default,
               coalesce(bool_or(zb IN ({_sql_list(PREPAID_ZB_CODES)}) AND age <= {w}), false) AS pre36,
               coalesce(bool_or(zb IN ({_sql_list(NON_DEFAULT_EXIT_ZB_CODES)}) AND age <= {w}), false)
                   AS ndx36,
               coalesce(bool_or(zb IN ({_sql_list(CENSORED_ZB_CODES)}) AND age <= {w}), false) AS cen36
        FROM ev GROUP BY loan_id
    ),
    orig AS (
        SELECT * FROM {source_relation}
        QUALIFY row_number() OVER (
            PARTITION BY {r["loan_id"]}
            ORDER BY substr({r["reporting_period"]},3,4) || substr({r["reporting_period"]},1,2)
        ) = 1
    )
    SELECT
        o.{r["loan_id"]}                                                AS loan_id,
        '{quarter}'                                                     AS acquisition_quarter,
        {year}::INTEGER                                                 AS acquisition_year,
        {_mmyyyy_to_date("o." + r["origination_date"])}                 AS origination_date,
        {_mmyyyy_to_date("o." + r["first_payment_date"])}               AS first_payment_date,
        {_blank("o." + r["property_state"])}                            AS property_state,
        lpad(coalesce({_blank("o." + r["msa"])}, '0'), 5, '0')          AS msa,
        try_cast(o.{r["credit_score"]} AS INTEGER)                      AS credit_score,
        try_cast(o.{r["orig_ltv"]} AS DOUBLE)                           AS orig_ltv,
        try_cast(o.{r["dti"]} AS DOUBLE)                                AS dti,
        try_cast(o.{r["orig_interest_rate"]} AS DOUBLE)                 AS orig_interest_rate,
        try_cast(o.{r["orig_upb"]} AS DOUBLE)                           AS orig_upb,
        try_cast(o.{r["orig_loan_term"]} AS INTEGER)                    AS orig_loan_term,
        try_cast(o.{r["num_units"]} AS INTEGER)                         AS num_units,
        coalesce(try_cast(o.{r["mi_pct"]} AS DOUBLE), 0)                AS mi_pct,
        {_blank("o." + r["first_time_homebuyer"])}                      AS first_time_homebuyer,
        {_blank("o." + r["loan_purpose"])}                              AS loan_purpose,
        {_blank("o." + r["property_type"])}                             AS property_type,
        {_blank("o." + r["occupancy_status"])}                          AS occupancy_status,
        {_blank("o." + r["channel"])}                                   AS channel,
        {_blank("o." + r["amortization_type"])}                         AS amortization_type,
        {_blank("o." + r["prepayment_penalty"])}                        AS prepayment_penalty,
        {_blank("o." + r["special_eligibility_program"])}               AS special_eligibility_program,
        l.def36                                                         AS default_flag,
        l.months_to_default                                             AS months_to_default,
        CASE WHEN l.def36 THEN 'default'
             WHEN l.pre36 THEN 'prepaid'
             WHEN l.ndx36 THEN 'non_default_exit'
             WHEN l.cen36 THEN 'censored'
             WHEN l.max_loan_age >= {w} THEN 'performing_36m'
             ELSE 'performing_short' END                                AS outcome,
        l.def36 OR (l.max_loan_age >= {w} AND NOT l.pre36 AND NOT l.ndx36 AND NOT l.cen36)
                                                                        AS in_conditional_pop,
        l.max_loan_age                                                  AS max_loan_age
    FROM orig o JOIN lab l ON l.loan_id = o.{r["loan_id"]}
    """  # noqa: S608 - trusted identifiers, escaped values


def _sha256(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while b := f.read(chunk):
            h.update(b)
    return h.hexdigest()


def _quality_gates(con: duckdb.DuckDBPyConnection, quarter: str) -> tuple[dict[str, int], float]:
    """Run gates on the temp table ``g``. Raises DataQualityError on a hard failure."""
    cols = list(GOLD_LOAN_FEATURES)
    actual = [c[0] for c in con.execute("DESCRIBE g").fetchall()]
    if actual != cols:
        raise DataQualityError(f"{quarter}: schema mismatch with contract C1: {actual}")

    n, n_ids = con.execute("SELECT count(*), count(DISTINCT loan_id) FROM g").fetchone()
    if n == 0:
        raise DataQualityError(f"{quarter}: no loans")
    if n != n_ids:
        raise DataQualityError(f"{quarter}: duplicate loan_id ({n - n_ids})")

    null_label = con.execute("SELECT count(*) FROM g WHERE default_flag IS NULL").fetchone()[0]
    if null_label:
        raise DataQualityError(f"{quarter}: {null_label} loans with NULL label")

    out_of_range = {}
    for col, rng in NUMERIC_RANGES.items():
        out_of_range[col] = con.execute(
            f"SELECT count(*) FROM g WHERE {col} IS NOT NULL AND ({col} < {rng.lo} OR {col} > {rng.hi})"  # noqa: S608 - trusted identifiers, escaped values
        ).fetchone()[0]
    # Out-of-range values become NULL (imputed at model time) but must stay rare.
    bad = {k: v for k, v in out_of_range.items() if v / n > 0.01}
    if bad:
        raise DataQualityError(f"{quarter}: >1% out-of-range values {bad}")
    for col, rng in NUMERIC_RANGES.items():
        con.execute(f"UPDATE g SET {col} = NULL WHERE {col} < {rng.lo} OR {col} > {rng.hi}")  # noqa: S608 - trusted identifiers, escaped values

    null_cs = con.execute("SELECT avg((credit_score IS NULL)::INT) FROM g").fetchone()[0] * 100
    if null_cs > 5:
        raise DataQualityError(f"{quarter}: credit score null rate {null_cs:.2f}% > 5%")
    return out_of_range, null_cs


def build_quarter(raw_file: Path, quarter: str, out_root: Path) -> QuarterManifest:
    con = duckdb.connect()
    con.execute(f"SET memory_limit='{os.environ.get('LOANSIGHT_BUILD_MEMORY', '6GB')}'")
    con.execute(f"CREATE VIEW raw AS SELECT * FROM read_parquet({sql_literal(raw_file)})")  # noqa: S608 - trusted identifiers, escaped values
    source_rows = con.execute("SELECT count(*) FROM raw").fetchone()[0]
    con.execute(f"CREATE TEMP TABLE g AS {gold_sql('raw', quarter)}")
    out_of_range, null_cs = _quality_gates(con, quarter)

    loans, pop, defaults, uncond = con.execute("""
        SELECT count(*), count(*) FILTER (in_conditional_pop),
               count(*) FILTER (default_flag), avg(default_flag::INT) FROM g""").fetchone()

    year, q = QUARTER_RE.match(quarter).groups()
    part_dir = out_root / "loan_features" / f"acq_year={year}" / f"acq_quarter={q}"
    tmp_dir = part_dir.with_name(part_dir.name + ".tmp")
    shutil.rmtree(tmp_dir, ignore_errors=True)
    tmp_dir.mkdir(parents=True)
    con.execute(f"COPY g TO {sql_literal(tmp_dir / 'part-0.parquet')} (FORMAT PARQUET, COMPRESSION ZSTD)")

    manifest = QuarterManifest(
        acquisition_quarter=quarter,
        source_file=raw_file.name,
        source_sha256=_sha256(raw_file),
        source_rows=source_rows,
        loans=loans,
        conditional_pop=pop,
        defaults=defaults,
        default_rate_conditional=round(defaults / pop, 6) if pop else 0.0,
        default_rate_unconditional=round(uncond, 6),
        null_credit_score_pct=round(null_cs, 4),
        out_of_range=out_of_range,
        duckdb_version=duckdb.__version__,
        built_at=datetime.now(UTC).isoformat(timespec="seconds"),
    )
    (tmp_dir / "manifest.json").write_text(json.dumps(asdict(manifest), indent=2))
    # Publish atomically: replace the old partition only after the new one is complete.
    if part_dir.exists():
        shutil.rmtree(part_dir)
    tmp_dir.rename(part_dir)
    con.close()
    return manifest


def check_cross_quarter(gold_root: Path) -> int:
    """A loan must appear in exactly one acquisition quarter."""
    glob = sql_literal(gold_root / "loan_features" / "*" / "*" / "*.parquet")
    with duckdb.connect() as con:
        dup = con.execute(
            f"SELECT count(*) FROM (SELECT loan_id FROM read_parquet({glob}) "  # noqa: S608 - trusted identifiers, escaped values
            f"GROUP BY loan_id HAVING count(*) > 1)"
        ).fetchone()[0]
    if dup:
        raise DataQualityError(f"{dup} loans appear in more than one quarter")
    return dup


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    s = get_settings()
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--quarters", nargs="+", required=True, help="e.g. 2019Q1 2020Q1")
    p.add_argument("--raw-dir", type=Path, default=s.raw_dir)
    p.add_argument("--out", type=Path, default=s.gold_dir)
    a = p.parse_args(argv)

    for quarter in a.quarters:
        if not QUARTER_RE.match(quarter):
            p.error(f"bad quarter {quarter!r}; expected e.g. 2020Q1")
        raw_file = a.raw_dir / f"{quarter}_sample.parquet"
        if not raw_file.exists():
            p.error(f"missing {raw_file}; run research/data-prototyping/scripts/sample_quarters.sh first")
        m = build_quarter(raw_file, quarter, a.out)
        log.info(
            "%s: %s loans, conditional pop %s, conditional rate %.2f%%, unconditional %.2f%%",
            quarter,
            f"{m.loans:,}",
            f"{m.conditional_pop:,}",
            100 * m.default_rate_conditional,
            100 * m.default_rate_unconditional,
        )
    check_cross_quarter(a.out)
    log.info("gold written to %s", a.out / "loan_features")


if __name__ == "__main__":
    main()
