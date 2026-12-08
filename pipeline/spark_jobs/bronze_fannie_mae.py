"""Bronze job for one Fannie Mae quarterly file.

Input:  the extracted pipe-delimited file(s) for one quarter (no header row).
Checks: layout gate - every row must have exactly --expected-fields fields (114).
Output: raw Parquet in S3, one string column per field (field_001..field_114),
        plus lineage columns. No typing, no renaming, no sampling: that is silver.
Writes a metrics JSON (row count, field-count profile) for the manifest.

spark-submit bronze_fannie_mae.py --input-dir /opt/shared/staging/fannie_mae/<release>/2019Q1 \
    --quarter 2019Q1 --release <release> --output s3a://bucket/bronze/fannie_mae/raw_parquet/... \
    --metrics-out /opt/shared/staging/.../_metrics.json
"""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, datetime

from pyspark.sql import functions as F

from common import build_spark, local_uri, write_metrics


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input-dir", required=True)
    ap.add_argument("--quarter", required=True)
    ap.add_argument("--release", required=True)
    ap.add_argument("--output", required=True)
    ap.add_argument("--metrics-out", required=True)
    ap.add_argument("--expected-fields", type=int, default=114)
    args = ap.parse_args(argv)

    spark = build_spark(f"bronze_fannie_mae_{args.quarter}")
    started = datetime.now(UTC)

    # Read every non-metrics file in the quarter's folder as raw lines.
    raw = (
        spark.read.option("recursiveFileLookup", "true")
        .option("pathGlobFilter", "*.[cCtT][sSxX][vVtT]")  # .csv / .txt
        .text(local_uri(args.input_dir))
        .withColumn("_source_file", F.input_file_name())
    )
    parts = F.split(F.col("value"), r"\|", -1)  # -1 keeps trailing empty fields

    # Layout gate: profile field counts across the whole file.
    profile = {
        int(r["n"]): int(r["count"])
        for r in raw.select(F.size(parts).alias("n")).groupBy("n").count().collect()
    }
    rows = sum(profile.values())
    bad_rows = sum(c for n, c in profile.items() if n != args.expected_fields)
    metrics = {
        "quarter": args.quarter,
        "release": args.release,
        "row_count": rows,
        "expected_fields": args.expected_fields,
        "field_count_profile": {str(k): v for k, v in sorted(profile.items())},
        "bad_rows": bad_rows,
        "output": args.output,
        "started_at": started.isoformat(timespec="seconds"),
    }
    if rows == 0 or bad_rows:
        metrics["status"] = "failed_layout_gate"
        write_metrics(args.metrics_out, metrics)
        print(f"LAYOUT GATE FAILED for {args.quarter}: rows={rows}, profile={profile}", file=sys.stderr)
        spark.stop()
        return 2

    cols = [parts.getItem(i).alias(f"field_{i + 1:03d}") for i in range(args.expected_fields)]
    out = raw.select(
        *cols,
        F.lit(args.quarter).alias("_acq_quarter"),
        F.lit(args.release).alias("_release"),
        F.col("_source_file"),
        F.current_timestamp().alias("_ingested_at"),
    )
    out.write.mode("overwrite").option("compression", "snappy").parquet(args.output)

    written = spark.read.parquet(args.output).count()  # reconcile what landed in S3
    metrics.update(parquet_row_count=written, finished_at=datetime.now(UTC).isoformat(timespec="seconds"))
    if written != rows:
        metrics["status"] = "failed_row_reconciliation"
        write_metrics(args.metrics_out, metrics)
        print(f"Row reconciliation failed: read {rows}, wrote {written}", file=sys.stderr)
        spark.stop()
        return 3

    metrics["status"] = "ok"
    write_metrics(args.metrics_out, metrics)
    print(f"{args.quarter}: {rows:,} rows -> {args.output}")
    spark.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
