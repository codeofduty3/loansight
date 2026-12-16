"""Bronze job for one HMDA year.

Input:  the per-state CSV files downloaded from the Data Browser API for one year.
Checks: every file must parse as CSV with the same columns (FAILFAST), and the
        key columns must be present.
Output: raw Parquet in S3 (all columns kept as strings), partitioned by state_code,
        plus lineage columns. Metrics JSON with row counts per state.
"""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, datetime

from pyspark.sql import functions as F

from common import build_spark, local_uri, write_metrics

REQUIRED = (
    "activity_year",
    "lei",
    "state_code",
    "county_code",
    "derived_msa-md",
    "action_taken",
    "loan_type",
)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input-dir", required=True)
    ap.add_argument("--year", required=True, type=int)
    ap.add_argument("--version", required=True)
    ap.add_argument("--output", required=True)
    ap.add_argument("--metrics-out", required=True)
    args = ap.parse_args(argv)

    spark = build_spark(f"bronze_hmda_{args.year}")
    started = datetime.now(UTC)

    df = (
        spark.read.option("header", "true")
        .option("inferSchema", "false")
        .option("mode", "FAILFAST")
        .option("multiLine", "false")
        .option("pathGlobFilter", "*.csv")
        .csv(local_uri(args.input_dir))
    )
    missing = [c for c in REQUIRED if c not in df.columns]
    metrics = {
        "year": args.year,
        "version": args.version,
        "column_count": len(df.columns),
        "output": args.output,
        "started_at": started.isoformat(timespec="seconds"),
    }
    if missing:
        metrics.update(status="failed_missing_columns", missing_columns=missing)
        write_metrics(args.metrics_out, metrics)
        print(f"Missing HMDA columns: {missing}", file=sys.stderr)
        spark.stop()
        return 2

    df = df.withColumn("_source_file", F.input_file_name())
    by_state = {r["state_code"]: int(r["count"]) for r in df.groupBy("state_code").count().collect()}
    rows = sum(by_state.values())
    wrong_year = df.filter(F.col("activity_year") != str(args.year)).limit(1).count()
    if rows == 0 or wrong_year:
        metrics.update(status="failed_checks", row_count=rows, wrong_year_rows=bool(wrong_year))
        write_metrics(args.metrics_out, metrics)
        print(f"HMDA {args.year} checks failed: rows={rows}, wrong_year={bool(wrong_year)}", file=sys.stderr)
        spark.stop()
        return 3

    out = df.withColumn("_hmda_version", F.lit(args.version)).withColumn(
        "_ingested_at", F.current_timestamp()
    )
    out.write.mode("overwrite").partitionBy("state_code").option("compression", "snappy").parquet(args.output)
    written = spark.read.parquet(args.output).count()

    metrics.update(
        row_count=rows,
        parquet_row_count=written,
        rows_by_state={k or "NA": v for k, v in sorted(by_state.items(), key=lambda kv: kv[0] or "")},
        finished_at=datetime.now(UTC).isoformat(timespec="seconds"),
    )
    metrics["status"] = "ok" if written == rows else "failed_row_reconciliation"
    write_metrics(args.metrics_out, metrics)
    spark.stop()
    if written != rows:
        print(f"Row reconciliation failed: read {rows}, wrote {written}", file=sys.stderr)
        return 3
    print(f"HMDA {args.year}: {rows:,} rows -> {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
