"""Silver job: model-ready loan stack from the 20% Fannie Mae samples.

Input:  <samples-dir>/*_sample.parquet (f1..f114 strings, one row per loan-month)
        <rates-csv> mapping (msa, state, oy) -> hmda_denial_rate, hmda_source
Output: train_stack parquet - one row per loan: origination features, 36-month
        default label (def36), prepay/no-data flags, HMDA denial rate by MSA.
Same label and feature rules as the team prototype's build_stack.py.

spark-submit train_stack.py --samples-dir /opt/shared/samples/fannie_mae \
    --rates-csv /opt/shared/samples/hmda_raw/hmda_rates.csv \
    --output /opt/shared/samples/train_stack_spark \
    --metrics-out /opt/shared/samples/_train_stack_metrics.json
"""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, datetime

from common import build_spark, local_uri, write_metrics


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--samples-dir", required=True)
    ap.add_argument("--rates-csv", required=True)
    ap.add_argument("--output", required=True)
    ap.add_argument("--metrics-out", required=True)
    ap.add_argument("--columns", default="", help="comma-separated final column list; empty keeps all")
    args = ap.parse_args(argv)

    spark = build_spark("train_stack")
    started = datetime.now(UTC)

    perf = spark.read.parquet(local_uri(f"{args.samples_dir}/*_sample.parquet")).selectExpr(
        "*", "regexp_extract(input_file_name(), '([0-9]{4}Q[0-9])', 1) AS vintage"
    )
    perf.createOrReplaceTempView("perf")
    rates = spark.read.option("header", True).csv(local_uri(args.rates_csv))
    rates.createOrReplaceTempView("rates")

    # Label: age = months since first payment + 1; same event rules as the prototype.
    spark.sql("""CREATE OR REPLACE TEMP VIEW ev AS SELECT f2 AS loan_id, f40, f44, f102,
      (try_cast(substr(f3,3,4) AS INT)*12+try_cast(substr(f3,1,2) AS INT))
      -(try_cast(substr(f15,3,4) AS INT)*12+try_cast(substr(f15,1,2) AS INT))+1 AS age
      FROM perf""")
    spark.sql("""CREATE OR REPLACE TEMP VIEW lab AS SELECT loan_id, max(age) AS maxage,
      coalesce(bool_or((try_cast(f40 AS INT)>=3 AND coalesce(f102,'')<>'F' AND age<=36)
            OR (f44 IN ('02','03','09','15') AND age<=36)), false) AS def36,
      coalesce(bool_or(f44='01' AND age<=36), false) AS pre36,
      coalesce(bool_or(f44 IN ('06','16','96') AND age<=36), false) AS nd36
      FROM ev GROUP BY loan_id""")

    # Origination row = earliest reporting period per loan.
    spark.sql("""CREATE OR REPLACE TEMP VIEW orig AS
      WITH ranked AS (SELECT *, row_number() OVER
          (PARTITION BY f2 ORDER BY substr(f3,3,4)||substr(f3,1,2)) AS rn FROM perf)
      SELECT f2 AS loan_id, vintage,
      try_cast(f8 AS DOUBLE) AS orig_rate, try_cast(f10 AS DOUBLE) AS orig_upb,
      try_cast(f13 AS DOUBLE) AS term, try_cast(f24 AS DOUBLE) AS credit_score,
      try_cast(f25 AS DOUBLE) AS co_credit_score, try_cast(f22 AS DOUBLE) AS n_borrowers,
      try_cast(f20 AS DOUBLE) AS ltv, try_cast(f21 AS DOUBLE) AS ocltv,
      try_cast(f23 AS DOUBLE) AS dti,
      f26 AS fthb, f27 AS purpose, f28 AS ptype, try_cast(f29 AS DOUBLE) AS units,
      f30 AS occ, f31 AS state, lpad(trim(f32),5,'0') AS msa, f4 AS channel,
      try_cast(f34 AS DOUBLE) AS mi_pct, f35 AS amort, f36 AS prepay_pen, f79 AS special,
      try_cast(substr(f14,3,4) AS INT) AS oy,
      substr(f14,3,4)||'-'||substr(f14,1,2) AS orig_month
      FROM ranked WHERE rn = 1""")

    out = spark.sql("""SELECT o.*, l.maxage, l.def36, l.pre36, l.nd36,
      try_cast(r.hmda_denial_rate AS DOUBLE) AS hmda_denial_rate,
      coalesce(r.hmda_source, 'null_prior_year_unavailable') AS hmda_source,
      (l.def36 OR (l.maxage >= 36 AND NOT l.pre36 AND NOT l.nd36)) AS in_pop,
      CAST(l.def36 AS INT) AS y
      FROM orig o
      JOIN lab l USING (loan_id)
      LEFT JOIN rates r ON r.msa = o.msa AND r.state = o.state
                       AND try_cast(r.oy AS INT) = o.oy""")
    if args.columns.strip():
        wanted = [c.strip() for c in args.columns.split(",") if c.strip()]
        unknown = [c for c in wanted if c not in out.columns]
        if unknown:
            print(
                f"Unknown columns in TRAIN_STACK_COLUMNS: {unknown}. Available: {out.columns}",
                file=sys.stderr,
            )
            spark.stop()
            return 3
        # vintage/in_pop/y are needed by the metrics and the model split; keep them.
        keep = list(dict.fromkeys([*wanted, "vintage", "in_pop", "y"]))
        out = out.select(*keep)
    out.write.mode("overwrite").option("compression", "snappy").parquet(local_uri(args.output))

    written = spark.read.parquet(local_uri(args.output))
    written.createOrReplaceTempView("stack")
    summary = [
        r.asDict()
        for r in spark.sql(
            """SELECT vintage, count(*) AS loans, sum(CAST(in_pop AS INT)) AS population,
           sum(CASE WHEN in_pop THEN y ELSE 0 END) AS defaults,
           round(100*avg(CASE WHEN in_pop THEN CAST(y AS DOUBLE) END), 2) AS default_rate_pct
           FROM stack GROUP BY vintage ORDER BY vintage"""
        ).collect()
    ]
    total = written.count()
    metrics = {
        "row_count": total,
        "by_vintage": summary,
        "output": args.output,
        "started_at": started.isoformat(timespec="seconds"),
        "finished_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "status": "ok" if total else "failed_empty",
    }
    write_metrics(args.metrics_out, metrics)
    print(f"train_stack: {total:,} loans -> {args.output}")
    for row in summary:
        print(" ", row)
    spark.stop()
    return 0 if total else 2


if __name__ == "__main__":
    sys.exit(main())
