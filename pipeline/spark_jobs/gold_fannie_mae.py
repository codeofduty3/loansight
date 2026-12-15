"""Gold job for one release month t (D4, issue #16): snapshots, outcomes, dq_gold.

Reads silver, writes:
  gold/loan_snapshots/release=<t>/   one row per eligible loan (active, not in
                                     default at t), described as of t only
  gold/loan_outcomes/release=<t'>/   for the four releases before t (and any
                                     release named in --corrected-releases):
                                     what happened in the 12 months after t',
                                     `so_far` until the window closes

The label and feature DEFINITIONS live in common/loansight_common (labels.py,
features.py). This job mirrors them with Spark aggregations for scale, and
dq_gold recomputes a sample of loans with the common functions — reading only
months up to t, so later months are blanked by construction — and requires an
exact match. One check, two guarantees: the point-in-time rule holds, and the
Spark mirror cannot drift from the shared definition.

Writes go to gold/_tmp/<t>/ and move into place only after dq_gold passes.

spark-submit gold_fannie_mae.py --silver s3a://bucket/silver --gold s3a://bucket/gold \
    --release 2026-06 --metrics-out /opt/shared/staging/fannie_mae/_gold_2026-06.json
"""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, date, datetime

from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F
from pyspark.sql.window import Window
from pyspark.storagelevel import StorageLevel

from common import Fs, build_spark, write_metrics
from loansight_common import labels
from loansight_common.features import (
    LOOKBACK_MONTHS,
    OUTCOME_COLUMNS,
    SNAPSHOT_COLUMNS,
    WORST_DQ_CAP,
    behavior_features,
)
from loansight_common.features import snapshot_origination as py_origination
from loansight_common.releases import format_release, parse_release, previous_release

EXIT_DQ = 5
FIRST_RELEASE = "2019-03"
OUTCOME_RELEASES_BACK = 4  # t-3m .. t-12m get their outcomes refreshed each run

# The silver performance columns gold reads: the snapshot's status and behavior
# columns (which include the outcome refresh's four) and the partition column.
# Only these are cached; the rest of silver's ~30 columns are never read.
PERF_COLUMNS = (
    "loan_id",
    "period",
    "acq_quarter",
    "months_delinquent",
    "borrower_assistance",
    "zero_balance_code",
    "modified",
    "loan_age",
    "current_interest_rate",
    "current_upb",
    "servicer_name",
)


def month_diff(later, earlier):
    """Whole months between two date columns (later - earlier)."""
    return (F.year(later) - F.year(earlier)) * 12 + (F.month(later) - F.month(earlier))


def default_cond(dlq, assist, zb):
    """Spark mirror of labels.is_default_month."""
    delinquent = (dlq >= labels.DEFAULT_DELINQUENCY) & (
        F.coalesce(assist, F.lit("")) != labels.FORBEARANCE_CODE
    )
    # Both sides coalesced: a null zb or dlq must read as False, not SQL NULL,
    # or ~default_cond(...) silently drops every active loan.
    return F.coalesce(zb.isin(*labels.DEFAULT_ZB_CODES), F.lit(False)) | F.coalesce(delinquent, F.lit(False))


def eligible_at_t(perf_at_t: DataFrame) -> DataFrame:
    """Spark mirror of labels.is_eligible: active (no zero-balance code) and
    not in default at t."""
    c = F.col
    return perf_at_t.filter(
        c("zero_balance_code").isNull()
        & ~default_cond(c("months_delinquent"), c("borrower_assistance"), c("zero_balance_code"))
    )


def read_performance(spark: SparkSession, silver: str) -> DataFrame:
    """Silver performance, every quarter's columns merged. A quarter written before
    servicer_name joined the layout lacks it; gold must not run until silver is
    rebuilt (docs/data.md, "Corrections and layout changes")."""
    perf = spark.read.option("mergeSchema", "true").parquet(f"{silver}/fannie_performance")
    if "servicer_name" not in perf.columns:
        raise SystemExit("silver fannie_performance has no servicer_name: rebuild silver first")
    return perf


def window_start(t: date, outcome_months: list[date]) -> date:
    """The oldest month any pass of a build reads: t-36 for the snapshot (its
    reach, features.py), or the first month after an outcome release t' whose
    window starts earlier (a corrected release far back)."""
    starts = [labels.add_months(t, -LOOKBACK_MONTHS)]
    starts += [labels.add_months(t_prime, 1) for t_prime in outcome_months]
    return min(starts)


def build_snapshot(spark: SparkSession, silver: str, t: date, perf_to_t: DataFrame) -> DataFrame:
    c = F.col
    t_lit = F.lit(t)
    # t-36 .. t: the window is t-35 .. t; month t-36 is read only as the month before a
    # cure in t-35 (features.py).
    reach_start = labels.add_months(t, -LOOKBACK_MONTHS)
    reach = perf_to_t.filter((c("period") >= F.lit(reach_start)) & (c("period") <= t_lit))
    prev_dq = F.lag("months_delinquent").over(Window.partitionBy("loan_id").orderBy("period"))
    reach = reach.withColumn("_cure", (F.coalesce(c("months_delinquent"), F.lit(0)) == 0) & (prev_dq >= 1))
    perf = reach.filter(month_diff(t_lit, c("period")) < LOOKBACK_MONTHS)

    at_t = eligible_at_t(perf.filter(c("period") == t_lit))

    diff = month_diff(t_lit, c("period"))
    late = c("months_delinquent") >= 1
    forb = c("borrower_assistance") == labels.FORBEARANCE_CODE
    current = F.coalesce(c("months_delinquent"), F.lit(0)) == 0

    def count_if(cond):
        return F.sum(F.when(cond, 1).otherwise(0))

    hist = perf.groupBy("loan_id").agg(
        count_if(late & (diff < 6)).alias("late_months_6m"),
        count_if(late & (diff < 12)).alias("late_months_12m"),
        (count_if(late) > 0).alias("ever_late_3y"),
        F.coalesce(F.min(F.when(late, diff)), F.lit(LOOKBACK_MONTHS)).alias("months_since_last_late"),
        (count_if(forb & (diff < 6)) > 0).alias("forbearance_6m"),
        (count_if(forb) > 0).alias("ever_forbearance_3y"),
        F.coalesce(F.min(F.when(forb, diff)), F.lit(LOOKBACK_MONTHS)).alias("months_since_forbearance"),
        # L_trouble_v2 inputs; consec_late is finished below, once months_delinquent_now is known.
        F.coalesce(F.min(F.when(current, diff)), F.lit(LOOKBACK_MONTHS)).alias("_since_current"),
        F.least(
            F.coalesce(F.max(F.when(diff < 12, F.coalesce(c("months_delinquent"), F.lit(0)))), F.lit(0)),
            F.lit(WORST_DQ_CAP),
        ).alias("worst_dq_12m"),
        count_if(c("_cure")).alias("cures_36m"),
        count_if(forb & (diff < 12)).alias("forb_months_12m"),
    )

    orig = spark.read.parquet(f"{silver}/fannie_origination")
    orig_cols = orig.select(
        "loan_id",
        "property_state",
        "msa",
        F.least("credit_score_borrower", "credit_score_coborrower").alias("credit_score"),
        c("credit_score_coborrower").isNotNull().alias("has_co_borrower"),
        "num_borrowers",
        "orig_ltv",
        "orig_cltv",
        "dti",
        "orig_interest_rate",
        "orig_upb",
        "orig_loan_term",
        "loan_purpose",
        "occupancy_status",
        "property_type",
        "num_units",
        "first_time_homebuyer",
        "channel",
        "special_eligibility",
        F.coalesce("mi_pct", F.lit(0)).alias("mi_pct"),
        F.coalesce(c("high_balance") == "Y", F.lit(False)).alias("high_balance"),
        "amortization_type",
        "prepayment_penalty",
    )

    status = at_t.select(
        "loan_id",
        "acq_quarter",
        F.coalesce("months_delinquent", F.lit(0)).alias("months_delinquent_now"),
        # coalesce: a null code must compare as False, as in the common/ functions
        F.coalesce(c("borrower_assistance") == labels.FORBEARANCE_CODE, F.lit(False)).alias(
            "in_forbearance_now"
        ),
        F.coalesce(c("modified") == "Y", F.lit(False)).alias("modified"),
        "loan_age",
        "current_interest_rate",
        "current_upb",
        c("servicer_name").alias("servicer"),
    )

    snap = (
        status.join(hist, "loan_id")
        .join(orig_cols, "loan_id")
        .withColumn("release_month", t_lit)
        .withColumn("acquisition_quarter", c("acq_quarter"))
        .withColumn(
            "rate_change",
            F.round(c("current_interest_rate").cast("double") - c("orig_interest_rate").cast("double"), 3),
        )
        .withColumn(
            "consec_late",
            F.when(
                c("months_delinquent_now") >= 1, F.least(c("_since_current"), F.lit(LOOKBACK_MONTHS))
            ).otherwise(0),
        )
    )
    return snap.select(*SNAPSHOT_COLUMNS)


def build_outcomes(spark: SparkSession, gold: str, t_prime: date, t: date, perf_to_t: DataFrame) -> DataFrame:
    """The loan_outcomes rows for the loans snapshotted at t_prime, seen with
    data through t. Spark mirror of labels.outcome_for_loan."""
    c = F.col
    window_end = labels.add_months(t_prime, labels.OUTCOME_WINDOW_MONTHS)
    ids = spark.read.parquet(f"{gold}/loan_snapshots/release={format_release(t_prime)}").select("loan_id")

    # Capped at t, the release's data horizon: a run must never read months
    # after its own release, even when silver already holds them (backfill).
    perf = perf_to_t.filter((c("period") > F.lit(t_prime)) & (c("period") <= F.lit(min(window_end, t))))
    is_default = default_cond(c("months_delinquent"), c("borrower_assistance"), c("zero_balance_code"))
    # min_by skips rows whose ordering value is null, so keying on the
    # exit-row period picks the code of the FIRST exit row, not of the
    # loan's earliest month.
    exit_period = F.when(c("zero_balance_code").isNotNull(), c("period"))
    window = perf.groupBy("loan_id").agg(
        F.min(F.when(is_default, c("period"))).alias("default_month"),
        F.min(exit_period).alias("exit_month"),
        F.min_by(c("zero_balance_code"), exit_period).alias("exit_code"),
    )

    months_observed = max(0, min(labels.months_between(t_prime, t), labels.OUTCOME_WINDOW_MONTHS))
    out = (
        ids.join(window, "loan_id", "left")
        .withColumn("release_month", F.lit(t_prime))
        .withColumn("default_next_12m", c("default_month").isNotNull())
        .withColumn(
            "outcome",
            F.when(c("default_month").isNotNull(), "defaulted")
            .when(c("exit_code") == labels.PREPAY_ZB_CODE, "prepaid")
            .when(c("exit_code").isNotNull(), "other_exit")
            .otherwise("active"),
        )
        .withColumn(
            "outcome_month",
            F.when(c("default_month").isNotNull(), c("default_month")).otherwise(c("exit_month")),
        )
        .withColumn("months_observed", F.lit(months_observed))
        .withColumn(
            "outcome_status",
            F.lit("complete" if months_observed >= labels.OUTCOME_WINDOW_MONTHS else "so_far"),
        )
        .withColumn("updated_release", F.lit(t))
    )
    return out.select(*OUTCOME_COLUMNS)


# ------------------------------------------------------------------ dq_gold --


def _collect_sample(spark, silver: str, snap_uri: str, t: date, n: int, perf_to_t):
    """A deterministic sample of written snapshot rows, with every month of
    the build's window for those loans: the same rows the Spark passes read.
    perf_to_t holds no month after t, so the recomputation is blind to them by
    construction, and none before the window, which no feature or outcome
    looks at (features.py, labels.py)."""
    snap = spark.read.parquet(snap_uri)
    sample_rows = snap.orderBy(F.xxhash64("loan_id")).limit(n).collect()
    ids = [r["loan_id"] for r in sample_rows]
    perf = perf_to_t.filter(F.col("loan_id").isin(ids)).collect()
    orig = spark.read.parquet(f"{silver}/fannie_origination").filter(F.col("loan_id").isin(ids)).collect()
    return sample_rows, perf, orig


def _num(x):
    return float(x) if x is not None else None


def dq_snapshot_sample(spark, silver: str, snap_uri: str, t: date, n: int, perf_to_t) -> list[str]:
    """Recompute each sampled loan with the common/ functions and compare
    every snapshot column. Returns human-readable mismatches."""
    from loansight_common.features import BehaviorMonth

    sample_rows, perf, orig = _collect_sample(spark, silver, snap_uri, t, n, perf_to_t)
    perf_by_loan: dict[str, list] = {}
    for r in perf:
        perf_by_loan.setdefault(r["loan_id"], []).append(
            BehaviorMonth(
                month=r["period"],
                months_delinquent=r["months_delinquent"],
                borrower_assistance=r["borrower_assistance"],
                modified=r["modified"],
                loan_age=r["loan_age"],
                current_interest_rate=_num(r["current_interest_rate"]),
                current_upb=_num(r["current_upb"]),
                servicer=r["servicer_name"],
            )
        )
    orig_by_loan = {r["loan_id"]: r.asDict() for r in orig}

    problems = []
    for row in sample_rows:
        loan = row["loan_id"]
        expected = py_origination(orig_by_loan[loan])
        expected.update(
            behavior_features(
                perf_by_loan[loan], t, orig_interest_rate=_num(orig_by_loan[loan]["orig_interest_rate"])
            )
        )
        expected["loan_id"] = loan
        expected["release_month"] = t
        expected["acquisition_quarter"] = row["acquisition_quarter"]  # lineage, not a feature
        for col in SNAPSHOT_COLUMNS:
            got, want = row[col], expected[col]
            if isinstance(want, float) or isinstance(got, float):
                ok = (got is None) == (want is None) and (got is None or abs(_num(got) - want) < 1e-9)
            else:
                ok = (_num(got) == _num(want)) if hasattr(got, "as_integer_ratio") else (got == want)
            if not ok:
                problems.append(f"{loan}.{col}: wrote {got!r}, common/ computes {want!r}")
    return problems


def dq_outcome_sample(spark, out_uri: str, t_prime: date, t: date, n: int, perf_to_t) -> list[str]:
    from loansight_common.labels import MonthRow

    rows = spark.read.parquet(out_uri).orderBy(F.xxhash64("loan_id")).limit(n).collect()
    ids = [r["loan_id"] for r in rows]
    perf = perf_to_t.filter(F.col("loan_id").isin(ids)).collect()
    by_loan: dict[str, list] = {}
    for r in perf:
        by_loan.setdefault(r["loan_id"], []).append(
            MonthRow(r["period"], r["months_delinquent"], r["borrower_assistance"], r["zero_balance_code"])
        )
    problems = []
    for row in rows:
        want = labels.outcome_for_loan(by_loan.get(row["loan_id"], []), t_prime, data_through=t)
        for col, value in want.items():
            if row[col] != value:
                problems.append(f"{row['loan_id']}.{col}: wrote {row[col]!r}, common/ computes {value!r}")
    return problems


# ------------------------------------------------------------------- the job --


def outcome_releases(t: date, corrected: list[str]) -> list[date]:
    """The four releases before t, plus any corrected ones, oldest first."""
    wanted = set(corrected)
    release = format_release(t)
    for _ in range(OUTCOME_RELEASES_BACK):
        release = previous_release(release)
        if release >= FIRST_RELEASE:
            wanted.add(release)
    return [parse_release(r) for r in sorted(wanted)]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--silver", required=True)
    ap.add_argument("--gold", required=True)
    ap.add_argument("--release", required=True, help="data-as-of month, e.g. 2026-06 (quarter-end)")
    ap.add_argument("--corrected-releases", default="", help="comma-separated YYYY-MM to also refresh")
    ap.add_argument("--sample-n", type=int, default=200)
    ap.add_argument("--metrics-out", required=True)
    args = ap.parse_args(argv)

    t = parse_release(args.release)
    silver, gold = args.silver.rstrip("/"), args.gold.rstrip("/")
    tmp_root = f"{gold}/_tmp/{args.release}"
    corrected = [r for r in args.corrected_releases.split(",") if r]

    spark = build_spark(f"gold_fannie_mae_{args.release}")
    metrics: dict = {"release": args.release, "started_at": datetime.now(UTC).isoformat(timespec="seconds")}
    try:
        fs = Fs(spark, gold)
        fs.delete(tmp_root)

        # One read of silver performance for the whole build. Every pass
        # (snapshot, the outcome refreshes, the dq samples) reads months from
        # window_start to t and the PERF_COLUMNS, so only that is read from S3
        # and cached: a late 2026 build read ~11.5 GB from S3, twice the table,
        # with no cache (Dec 13 2026: 14.8 min on 3 cores). Caching every
        # column of every month up to t took 19.0 min on 6 cores, 9 of them
        # filling the cache; this window took 12.3 min, 3.9 filling a 4.3 GB
        # in-memory cache (Dec 14 2026; issue #19, docs/backfill-aws-report.md).
        updates_wanted = outcome_releases(t, corrected)
        start = window_start(t, updates_wanted)
        perf_to_t = (
            read_performance(spark, silver)
            .select(*PERF_COLUMNS)
            .filter((F.col("period") >= F.lit(start)) & (F.col("period") <= F.lit(t)))
            .persist(StorageLevel.MEMORY_AND_DISK)
        )
        # Fill the cache with one job before the passes use it. Left to the
        # snapshot, its branches each scan the window at once, before any of
        # it is cached, and so read parts of it from S3 more than once.
        metrics["window_start"] = start.isoformat()
        metrics["window_rows"] = perf_to_t.count()

        snap_tmp = f"{tmp_root}/loan_snapshots"
        (
            build_snapshot(spark, silver, t, perf_to_t)
            .repartitionByRange(F.col("loan_id"))
            .sortWithinPartitions("loan_id")
            .write.mode("overwrite")
            .parquet(snap_tmp)
        )
        snap = spark.read.parquet(snap_tmp)
        metrics["snapshot_rows"] = snap.count()

        updates = []
        for t_prime in updates_wanted:
            label = format_release(t_prime)
            if not fs.exists(f"{gold}/loan_snapshots/release={label}"):
                continue  # earlier than the backfill has built yet
            out_tmp = f"{tmp_root}/loan_outcomes/{label}"
            build_outcomes(spark, gold, t_prime, t, perf_to_t).repartitionByRange(
                F.col("loan_id")
            ).sortWithinPartitions("loan_id").write.mode("overwrite").parquet(out_tmp)
            updates.append((label, out_tmp))
        metrics["outcome_releases"] = [label for label, _ in updates]

        # dq_gold: structure, then the sample recomputation with common/.
        problems = []
        dup = snap.groupBy("loan_id").count().filter("count > 1").count()
        if dup:
            problems.append(f"{dup} duplicate loan_ids in the snapshot")
        n_sample = min(args.sample_n, metrics["snapshot_rows"])
        problems += dq_snapshot_sample(spark, silver, snap_tmp, t, n_sample, perf_to_t)
        if updates:
            label, out_tmp = updates[-1]
            problems += dq_outcome_sample(spark, out_tmp, parse_release(label), t, n_sample, perf_to_t)
        metrics["dq"] = {"duplicate_loan_ids": dup, "sample_size": n_sample, "mismatches": len(problems)}
        if problems:
            metrics["status"] = "failed_dq"
            metrics["problems"] = problems[:20]
            write_metrics(args.metrics_out, metrics)
            fs.delete(tmp_root)
            print("dq_gold FAILED:\n" + "\n".join(problems[:20]), file=sys.stderr)
            return EXIT_DQ

        # All checks passed: move into place (snapshot last writes never race:
        # one run at a time, max_active_runs=1 on the DAG).
        fs.replace(snap_tmp, f"{gold}/loan_snapshots/release={args.release}")
        for label, out_tmp in updates:
            fs.replace(out_tmp, f"{gold}/loan_outcomes/release={label}")
        fs.delete(tmp_root)

        metrics["status"] = "ok"
        metrics["finished_at"] = datetime.now(UTC).isoformat(timespec="seconds")
        write_metrics(args.metrics_out, metrics)
        print(
            f"{args.release}: {metrics['snapshot_rows']:,} snapshots; outcomes refreshed for "
            f"{', '.join(metrics['outcome_releases']) or 'no earlier release'}"
        )
        return 0
    finally:
        spark.stop()


if __name__ == "__main__":
    sys.exit(main())
