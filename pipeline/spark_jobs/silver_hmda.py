"""Silver job for one HMDA year (D6, issue #18): silver/hmda_clean.

Input:  bronze raw Parquet for one (year, version) — every LAR column as a
        string, partitioned by state_code.
Keeps:  the application universe the project studies: conventional
        (loan_type 1) home-purchase and refinance (loan_purpose 1, 31, 32)
        applications with an outcome (action_taken 1-5), one row per
        application, typed, keeping `applicant_age_above_62` exactly as HMDA
        reports it (Yes / No / 8888 / NA; the gold job decides what counts as
        known). Category codes stay codes.
Output: silver/hmda_clean/hmda_year=<y>/, written to a temp path and swapped
        in only after the checks pass, plus a metrics JSON.

Exit codes follow the other jobs: 2 required columns missing, 4 written rows
do not match, 5 a data-quality check failed.

spark-submit silver_hmda.py --bronze s3a://bucket/bronze/hmda/raw_parquet/year=2024/version=abc \
    --year 2024 --version abc --silver s3a://bucket/silver --metrics-out /tmp/_silver_abc.json
"""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, datetime

from pyspark.sql import functions as F

from common import Fs, build_spark, write_metrics

EXIT_LAYOUT = 2
EXIT_RECONCILE = 4
EXIT_DQ = 5

REQUIRED = (
    "activity_year",
    "state_code",
    "county_code",
    "derived_msa-md",
    "action_taken",
    "loan_type",
    "loan_purpose",
    "derived_race",
    "derived_ethnicity",
    "applicant_age_above_62",
)

CONVENTIONAL = "1"
PURCHASE_AND_REFI = ("1", "31", "32")  # home purchase, cash-out refi, refi
WITH_OUTCOME = ("1", "2", "3", "4", "5")  # action_taken: decided or withdrawn


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bronze", required=True, help="raw Parquet dir for one (year, version)")
    ap.add_argument("--year", required=True, type=int)
    ap.add_argument("--version", required=True)
    ap.add_argument("--silver", required=True, help="root of the silver layer")
    ap.add_argument("--metrics-out", required=True)
    args = ap.parse_args(argv)

    spark = build_spark(f"silver_hmda_{args.year}")
    metrics = {
        "year": args.year,
        "version": args.version,
        "started_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }

    df = spark.read.parquet(args.bronze)
    missing = [c for c in REQUIRED if c not in df.columns]
    if missing:
        metrics.update(status="failed_missing_columns", missing_columns=missing)
        write_metrics(args.metrics_out, metrics)
        print(f"Missing HMDA columns: {missing}", file=sys.stderr)
        spark.stop()
        return EXIT_LAYOUT

    c = F.col
    kept = df.filter(
        (c("loan_type") == CONVENTIONAL)
        & c("loan_purpose").isin(*PURCHASE_AND_REFI)
        & c("action_taken").isin(*WITH_OUTCOME)
    ).select(
        c("activity_year").cast("int").alias("hmda_year"),
        "state_code",
        "county_code",
        c("`derived_msa-md`").alias("msa"),
        "action_taken",
        "loan_purpose",
        "derived_race",
        "derived_ethnicity",
        "applicant_age_above_62",
        "_hmda_version",
    )
    kept.persist()

    bronze_rows = df.count()
    n = kept.count()
    wrong_year = kept.filter(c("hmda_year") != args.year).count()
    null_msa = kept.filter(c("msa").isNull()).count()
    metrics.update(bronze_row_count=bronze_rows, row_count=n)
    problems = []
    if n == 0:
        problems.append("no rows left after the loan filters")
    if wrong_year:
        problems.append(f"{wrong_year} rows with hmda_year != {args.year}")
    if null_msa:
        problems.append(f"{null_msa} rows with a null msa")
    if problems:
        metrics.update(status="failed_dq", problems=problems)
        write_metrics(args.metrics_out, metrics)
        print(f"HMDA silver {args.year} checks failed: {problems}", file=sys.stderr)
        spark.stop()
        return EXIT_DQ

    fs = Fs(spark, args.silver)
    tmp = f"{args.silver}/_tmp/hmda_clean_{args.year}"
    live = f"{args.silver}/hmda_clean/hmda_year={args.year}"
    (
        kept.drop("hmda_year")  # the partition directory carries it
        .repartition(4)
        .sortWithinPartitions("state_code", "msa")
        .write.mode("overwrite")
        .option("compression", "snappy")
        .parquet(tmp)
    )
    written = spark.read.parquet(tmp).count()
    if written != n:
        metrics.update(status="failed_row_reconciliation", parquet_row_count=written)
        write_metrics(args.metrics_out, metrics)
        fs.delete(tmp)
        print(f"Row reconciliation failed: kept {n}, wrote {written}", file=sys.stderr)
        spark.stop()
        return EXIT_RECONCILE
    fs.replace(tmp, live)

    metrics.update(
        status="ok",
        parquet_row_count=written,
        output=live,
        finished_at=datetime.now(UTC).isoformat(timespec="seconds"),
    )
    write_metrics(args.metrics_out, metrics)
    spark.stop()
    print(f"HMDA silver {args.year}: kept {n:,} of {bronze_rows:,} bronze rows -> {live}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
