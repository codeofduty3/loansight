"""Silver job for one Fannie Mae acquisition quarter (D3, issue #15).

Input:  the quarter's zip from bronze (or an already-extracted folder), which
        holds the quarter's FULL history up to the release's last month.
Output: two typed silver tables, partitioned by acquisition quarter:
          silver/fannie_origination/acq_quarter=<Q>/   one row per loan
          silver/fannie_performance/acq_quarter=<Q>/   one row per loan-month
        plus silver/_state/fannie_mae/<Q>.json: per-month row counts and
        fingerprints, what reconcile_months compares the next release against.

Checks, in order (proposal 5.3 task table):
  gate_layout      every row's field count must match the layout picked from
                   layouts.yaml -> exit 2, nothing written.
  reconcile_months past months vs silver (row counts + order-independent
                   fingerprints). All equal -> append only the new months.
                   <= --max-changed-pct of past rows changed -> rewrite the
                   quarter (a Fannie Mae correction). More changed, a past
                   month missing, new months not contiguous, or an active loan
                   vanished -> exit 4, silver untouched.
  dq_silver        on the candidate output: row count matches the file, one
                   row per loan-month, nulls under their limits, values in
                   range -> exit 5, silver untouched.

Writes go to silver/_tmp/... and are moved into place only after dq_silver
passes, so a failed run never leaves a half-written partition.

spark-submit silver_fannie_mae.py --zip /opt/shared/landing/fannie_mae/<r>/2019Q1.zip \
    --quarter 2019Q1 --release <r> --layout-version 114-glossary-2026-11 \
    --layouts /opt/airflow/spark_jobs/layouts.yaml \
    --silver s3a://bucket/silver --work-dir /opt/shared/staging/fannie_mae/<r>/2019Q1 \
    --metrics-out /opt/shared/staging/fannie_mae/<r>/_silver_2019Q1.json
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import yaml
from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F
from pyspark.sql.window import Window

from common import build_spark, local_uri, write_metrics

EXIT_LAYOUT = 2
EXIT_RECONCILE = 4
EXIT_DQ = 5

# Data-quality limits, from the team audit (research/notebooks/02): credit
# score is missing for 0.05% of loans and DTI for 0.006%; everything else
# checked was fully populated. The limits leave room without letting a broken
# file through. Ranges are the notebook's: score 300-850, LTV 1-200, DTI 0-65,
# rate 0-15%, UPB > 0.
NULL_LIMITS_PCT = {"credit_score_borrower": 1.0, "dti": 1.0}
RANGES = {
    "credit_score_borrower": (300, 850),
    "orig_ltv": (1, 200),
    "dti": (0, 65),
    "orig_interest_rate": (0, 15),
    "orig_upb": (0.01, float("inf")),
}
# months_delinquent is "XX" (null after typing) only in a loan's exit month.
DLQ_ORPHAN_LIMIT_PCT = 0.1

SQL_TYPES = {"string": "string", "int": "int", "money": "decimal(12,2)", "rate": "decimal(6,3)"}


def load_layout(layouts_path: str, version: str) -> dict:
    doc = yaml.safe_load(Path(layouts_path).read_text())
    for layout in doc["layouts"]:
        if layout["version"] == version:
            return layout
    raise SystemExit(f"layout version {version!r} not in {layouts_path}")


def typed(parts, name: str, spec: dict):
    """One typed column from the raw split line. Blanks become null."""
    raw = F.trim(parts.getItem(spec["pos"] - 1))
    col = F.when(raw == "", None).otherwise(raw)
    kind = spec["type"]
    if kind == "month":  # MMYYYY -> DATE, first of the month
        mm, yyyy = F.substring(col, 1, 2), F.substring(col, 3, 4)
        col = F.try_to_date(F.concat(yyyy, F.lit("-"), mm, F.lit("-01")))
    elif kind == "msa":
        col = F.lpad(col, 5, "0")
    else:
        # try_cast: Spark 4 runs in ANSI mode, where a plain cast of a non-number
        # (delinquency "XX" in exit months) would fail the job instead of giving
        # null. Nulls are what we want; dq_silver then checks them.
        col = col.try_cast(SQL_TYPES[kind])
    return col.alias(name)


def row_hash(cols: list[str]):
    """Order-independent per-row hash: null-safe, stable across runs."""
    parts = [F.coalesce(F.col(c).cast("string"), F.lit("\x00")) for c in cols]
    return F.xxhash64(F.concat_ws("\x1f", *parts))


def month_profile(df: DataFrame, hash_cols: list[str]) -> dict[str, dict]:
    """Per reporting month: row count and a fingerprint (sum of row hashes,
    so it does not depend on row order)."""
    rows = (
        df.withColumn("_m", F.date_format("period", "yyyy-MM"))
        .withColumn("_h", row_hash(hash_cols).cast("decimal(38,0)"))
        .groupBy("_m")
        .agg(F.count("*").alias("rows"), F.sum("_h").alias("fp"))
        .collect()
    )
    return {r["_m"]: {"rows": r["rows"], "fingerprint": str(r["fp"])} for r in rows}


def next_month(m: str) -> str:
    y, mo = int(m[:4]), int(m[5:7])
    y, mo = (y + 1, 1) if mo == 12 else (y, mo + 1)
    return f"{y:04d}-{mo:02d}"


# ---------------------------------------------------------------- Hadoop FS --
# The same code must work on s3a:// (the lake) and file:// (the integration
# test), so all moves go through Hadoop's FileSystem instead of boto3/os.


class Fs:
    def __init__(self, spark: SparkSession, root_uri: str):
        self.jvm = spark._jvm
        self._path = self.jvm.org.apache.hadoop.fs.Path
        self.fs = self._path(root_uri).getFileSystem(spark._jsc.hadoopConfiguration())

    def path(self, uri: str):
        return self._path(uri)

    def exists(self, uri: str) -> bool:
        return self.fs.exists(self.path(uri))

    def delete(self, uri: str) -> None:
        self.fs.delete(self.path(uri), True)

    def replace(self, tmp_uri: str, live_uri: str) -> None:
        """Move a finished tmp directory into place (the swap)."""
        live = self.path(live_uri)
        self.fs.delete(live, True)
        self.fs.mkdirs(live.getParent())
        if not self.fs.rename(self.path(tmp_uri), live):
            raise RuntimeError(f"rename failed: {tmp_uri} -> {live_uri}")

    def move_files_into(self, tmp_uri: str, live_uri: str) -> int:
        """Append: move the tmp directory's data files into the live partition.
        Spark part-file names contain a per-job UUID, so they never collide."""
        live = self.path(live_uri)
        self.fs.mkdirs(live)
        moved = 0
        for status in self.fs.listStatus(self.path(tmp_uri)):
            name = status.getPath().getName()
            if name.startswith("_"):  # _SUCCESS marker
                continue
            if not self.fs.rename(status.getPath(), self._path(live, name)):
                raise RuntimeError(f"rename failed: {name} -> {live_uri}")
            moved += 1
        self.fs.delete(self.path(tmp_uri), True)
        return moved

    def read_json(self, uri: str) -> dict | None:
        if not self.exists(uri):
            return None
        stream = self.fs.open(self.path(uri))
        try:
            text = self.jvm.org.apache.commons.io.IOUtils.toString(stream, "UTF-8")
        finally:
            stream.close()
        return json.loads(text)

    def write_json(self, uri: str, body: dict) -> None:
        self.fs.mkdirs(self.path(uri).getParent())
        out = self.fs.create(self.path(uri), True)
        try:
            out.write(bytearray(json.dumps(body, indent=2, default=str).encode()))
        finally:
            out.close()


# ------------------------------------------------------------------- the job --


def fail(metrics_out: str, metrics: dict, status: str, code: int, message: str) -> int:
    metrics["status"] = status
    metrics["error"] = message
    write_metrics(metrics_out, metrics)
    print(f"{metrics.get('quarter', '?')}: {status}: {message}", file=sys.stderr)
    return code


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--zip", help="the quarter's zip from bronze; extracted to --work-dir")
    src.add_argument("--input-dir", help="already-extracted folder (tests)")
    ap.add_argument("--quarter", required=True)
    ap.add_argument("--release", required=True)
    ap.add_argument("--layouts", required=True)
    ap.add_argument("--layout-version", required=True)
    ap.add_argument("--silver", required=True, help="silver root URI (s3a://bucket/silver or file:///...)")
    ap.add_argument("--work-dir", help="scratch space for the extracted file (required with --zip)")
    ap.add_argument("--metrics-out", required=True)
    ap.add_argument("--max-changed-pct", type=float, default=1.0)
    ap.add_argument("--max-new-months", type=int, default=3)
    args = ap.parse_args(argv)

    layout = load_layout(args.layouts, args.layout_version)
    keys, orig_spec, perf_spec = layout["keys"], layout["origination"], layout["performance"]
    perf_cols = ["loan_id", "period", *perf_spec]  # fingerprint + silver column order
    silver = args.silver.rstrip("/")
    live_perf = f"{silver}/fannie_performance/acq_quarter={args.quarter}"
    live_orig = f"{silver}/fannie_origination/acq_quarter={args.quarter}"
    # One scratch dir per (release, quarter): two quarters run side by side,
    # so a job may only ever delete its own.
    tmp_root = f"{silver}/_tmp/{args.release}_{args.quarter}"
    tmp_perf = f"{tmp_root}/performance"
    tmp_orig = f"{tmp_root}/origination"
    state_uri = f"{silver}/_state/fannie_mae/{args.quarter}.json"

    unzipped = None
    if args.zip:
        if not args.work_dir:
            ap.error("--work-dir is required with --zip")
        unzipped = Path(args.work_dir, "unzipped")
        shutil.rmtree(unzipped, ignore_errors=True)
        unzipped.mkdir(parents=True)
        with zipfile.ZipFile(args.zip) as zf:
            zf.extractall(unzipped)  # bronze zips, downloaded by this pipeline itself
        input_dir = str(unzipped)
    else:
        input_dir = args.input_dir

    spark = build_spark(f"silver_fannie_mae_{args.quarter}")
    metrics: dict = {
        "quarter": args.quarter,
        "release": args.release,
        "layout_version": args.layout_version,
        "started_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    try:
        raw = (
            spark.read.option("recursiveFileLookup", "true")
            .option("pathGlobFilter", "*.[cCtT][sSxX][vVtT]")  # .csv / .txt
            .text(local_uri(input_dir))
        )
        parts = F.split(F.col("value"), r"\|", -1)  # -1 keeps trailing empty fields

        # -- gate_layout: the whole file, not a sample ------------------------
        profile = {
            int(r["n"]): int(r["count"])
            for r in raw.select(F.size(parts).alias("n")).groupBy("n").count().collect()
        }
        file_rows = sum(profile.values())
        bad = sum(c for n, c in profile.items() if n != layout["field_count"])
        metrics["row_count"] = file_rows
        metrics["field_count_profile"] = {str(k): v for k, v in sorted(profile.items())}
        if file_rows == 0 or bad:
            return fail(
                args.metrics_out,
                metrics,
                "failed_layout_gate",
                EXIT_LAYOUT,
                f"{bad} of {file_rows} rows do not have {layout['field_count']} fields: "
                "new layout: map it in layouts.yaml",
            )

        # -- type the fields --------------------------------------------------
        key_cols = [typed(parts, n, s) for n, s in keys.items()]
        perf = raw.select(*key_cols, *[typed(parts, n, s) for n, s in perf_spec.items()])
        if perf.filter(F.col("loan_id").isNull() | F.col("period").isNull()).count():
            return fail(args.metrics_out, metrics, "failed_dq", EXIT_DQ, "null loan_id or period")
        new_profile = month_profile(perf, perf_cols)
        file_months = sorted(new_profile)

        # -- reconcile_months -------------------------------------------------
        fs = Fs(spark, silver)
        state = fs.read_json(state_uri)
        changed_months: list[str] = []
        changed_row_pct = 0.0
        if state is None:
            mode = "initial"
            new_months = file_months
        else:
            stored = state["months"]
            missing = sorted(set(stored) - set(new_profile))
            if missing:
                return fail(
                    args.metrics_out,
                    metrics,
                    "failed_reconcile",
                    EXIT_RECONCILE,
                    f"past months missing from the file: {', '.join(missing)}",
                )
            changed_months = sorted(m for m in stored if new_profile[m] != stored[m])
            new_months = [m for m in file_months if m > state["last_month"]]
            expect = state["last_month"]
            for m in new_months:
                expect = next_month(expect)
                if m != expect:
                    return fail(
                        args.metrics_out,
                        metrics,
                        "failed_reconcile",
                        EXIT_RECONCILE,
                        f"new months {new_months} are not contiguous after {state['last_month']}",
                    )
            if len(new_months) > args.max_new_months:
                return fail(
                    args.metrics_out,
                    metrics,
                    "failed_reconcile",
                    EXIT_RECONCILE,
                    f"{len(new_months)} new months after {state['last_month']}; "
                    f"a release should add at most {args.max_new_months}",
                )
            if changed_months:
                old = spark.read.parquet(live_perf).select(*perf_cols)
                in_changed = F.date_format("period", "yyyy-MM").isin(changed_months)
                changed_rows = (
                    perf.select(*perf_cols).filter(in_changed).exceptAll(old.filter(in_changed)).count()
                )
                past_rows = sum(v["rows"] for v in stored.values())
                changed_row_pct = 100.0 * changed_rows / past_rows if past_rows else 100.0
                metrics["changed_rows"] = changed_rows
                if changed_row_pct > args.max_changed_pct:
                    return fail(
                        args.metrics_out,
                        metrics,
                        "failed_reconcile",
                        EXIT_RECONCILE,
                        f"{changed_rows} past rows ({changed_row_pct:.2f}%) changed in "
                        f"{', '.join(changed_months)}; over {args.max_changed_pct}% looks like "
                        "a bad file, not a correction",
                    )
                mode = "rewrite"
            elif new_months:
                mode = "append"
            else:
                mode = "unchanged"
            if new_months:  # every loan active at the last loaded month must continue or have exited
                active = (
                    spark.read.parquet(live_perf)
                    .filter(F.date_format("period", "yyyy-MM") == state["last_month"])
                    .filter(F.col("zero_balance_code").isNull())
                    .select("loan_id")
                )
                vanished = active.join(
                    perf.filter(F.date_format("period", "yyyy-MM") == new_months[0]).select("loan_id"),
                    "loan_id",
                    "left_anti",
                ).count()
                if vanished:
                    return fail(
                        args.metrics_out,
                        metrics,
                        "failed_reconcile",
                        EXIT_RECONCILE,
                        f"{vanished} loans active in {state['last_month']} have no row in "
                        f"{new_months[0]} and no zero-balance code",
                    )
        metrics.update(mode=mode, new_months=new_months, changed_months=changed_months)
        metrics["changed_row_pct"] = round(changed_row_pct, 4)
        if mode == "unchanged":
            metrics["status"] = "ok"
            write_metrics(args.metrics_out, metrics)
            print(f"{args.quarter}: nothing new ({len(file_months)} months already in silver)")
            return 0

        # -- write the candidate to the temporary path ------------------------
        if mode == "append":
            out_perf = perf.filter(F.date_format("period", "yyyy-MM").isin(new_months))
            expected_perf = sum(new_profile[m]["rows"] for m in new_months)
        else:
            out_perf = perf
            expected_perf = file_rows
        fs.delete(tmp_root)
        (
            out_perf.repartitionByRange(F.col("loan_id"))
            .sortWithinPartitions("loan_id", "period")
            .write.mode("overwrite")
            .option("compression", "snappy")
            .parquet(tmp_perf)
        )
        wrote_orig = mode in ("initial", "rewrite")
        if wrote_orig:
            first = F.row_number().over(Window.partitionBy("loan_id").orderBy("period"))
            orig = (
                raw.select(*key_cols, *[typed(parts, n, s) for n, s in orig_spec.items()])
                .withColumn("_rn", first)
                .filter(F.col("_rn") == 1)
                .drop("_rn", "period")
            )
            (
                orig.repartitionByRange(4, F.col("loan_id"))
                .sortWithinPartitions("loan_id")
                .write.mode("overwrite")
                .option("compression", "snappy")
                .parquet(tmp_orig)
            )

        # -- dq_silver, on what actually landed in the temporary path ---------
        check_perf = spark.read.parquet(tmp_perf)
        dq: dict = {"perf_rows_written": check_perf.count(), "perf_rows_expected": expected_perf}
        problems = []
        if dq["perf_rows_written"] != expected_perf:
            problems.append(f"wrote {dq['perf_rows_written']} rows, the file has {expected_perf}")
        dup_scope = check_perf if mode != "append" else spark.read.parquet(live_perf).unionByName(check_perf)
        dq["duplicate_loan_months"] = (
            dup_scope.groupBy("loan_id", "period").count().filter("count > 1").count()
        )
        if dq["duplicate_loan_months"]:
            problems.append(f"{dq['duplicate_loan_months']} duplicate loan-months")
        orphans = check_perf.filter(
            F.col("months_delinquent").isNull() & F.col("zero_balance_code").isNull()
        ).count()
        dq["dlq_null_without_exit"] = orphans
        if 100.0 * orphans / max(dq["perf_rows_written"], 1) > DLQ_ORPHAN_LIMIT_PCT:
            problems.append(f"{orphans} rows with null delinquency and no zero-balance code")
        if wrote_orig:
            check_orig = spark.read.parquet(tmp_orig)
            n_loans = check_orig.count()
            dq["orig_rows_written"] = n_loans
            distinct_loans = perf.select("loan_id").distinct().count()
            if n_loans != distinct_loans:
                problems.append(f"origination has {n_loans} rows for {distinct_loans} loans")
            for col, limit in NULL_LIMITS_PCT.items():
                pct = 100.0 * check_orig.filter(F.col(col).isNull()).count() / max(n_loans, 1)
                dq[f"null_pct_{col}"] = round(pct, 4)
                if pct > limit:
                    problems.append(f"{col} is null in {pct:.2f}% of loans (limit {limit}%)")
            for col, (lo, hi) in RANGES.items():
                n_bad = check_orig.filter((F.col(col) < lo) | (F.col(col) > hi)).count()
                dq[f"out_of_range_{col}"] = n_bad
                if n_bad:
                    problems.append(f"{n_bad} loans with {col} outside {lo}-{hi}")
        metrics["dq"] = dq
        if problems:
            fs.delete(tmp_root)
            return fail(args.metrics_out, metrics, "failed_dq", EXIT_DQ, "; ".join(problems))

        # -- all checks passed: move into place, then record the fingerprints -
        if mode == "append":
            fs.move_files_into(tmp_perf, live_perf)
            fs.delete(tmp_root)
        else:
            fs.replace(tmp_perf, live_perf)
            fs.replace(tmp_orig, live_orig)
            fs.delete(tmp_root)
        fs.write_json(
            state_uri,
            {
                "quarter": args.quarter,
                "release": args.release,
                "last_month": file_months[-1],
                "months": new_profile,
                "written_at": datetime.now(UTC).isoformat(timespec="seconds"),
            },
        )
        metrics["status"] = "ok"
        metrics["finished_at"] = datetime.now(UTC).isoformat(timespec="seconds")
        write_metrics(args.metrics_out, metrics)
        print(
            f"{args.quarter}: {mode}, {dq['perf_rows_written']:,} performance rows"
            + (f", {dq['orig_rows_written']:,} loans" if wrote_orig else "")
            + f" -> {silver}"
        )
        return 0
    finally:
        spark.stop()
        if unzipped is not None:
            shutil.rmtree(unzipped, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
