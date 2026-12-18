"""Gold job for one HMDA year (D6, issue #18): gold/hmda_context.

One row per metro for the year: counts, shares, and the low / middle / high
bands. This is THE definition of the fairness context — the serving fixture
reads this table instead of recomputing it (tests/fixtures/build_fixture.py).

Definitions (from the S2 audit of the source, now canonical):
  * Applications outside any metro (msa 99999) are left out.
  * minority: among applications whose race is known (race_known leaves out
    'Race Not Available' and 'Free Form Text Only'), derived_ethnicity is
    'Hispanic or Latino' or derived_race is anything but 'White'.
    minority_share = minority / race_known, so it is always within [0, 1];
    the S2 stopgap also counted Hispanic applications with no race, which
    pushed the share past 1 in a few heavily Hispanic metros.
  * age_known: applicant_age_above_62 is 'Yes' or 'No' — an application with
    no age (8888 / NA) is left out. age62_share = 'Yes' / age_known.
  * Bands: thirds of the year's metros by share, split at the exact 1/3 and
    2/3 percentiles (linear interpolation); a metro with no share gets no band.

Output: gold/hmda_context/hmda_year=<y>/, written to a temp path and swapped
in only after the checks pass, plus a metrics JSON. Exit code 5 = a check
failed; the live partition is left untouched.

spark-submit gold_hmda.py --silver s3a://bucket/silver --gold s3a://bucket/gold \
    --year 2024 --version abc --metrics-out /tmp/_gold_abc.json
"""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, datetime

from pyspark.sql import functions as F

from common import Fs, build_spark, write_metrics

EXIT_DQ = 5

OUTSIDE_METRO = "99999"
RACE_UNKNOWN = ("Race Not Available", "Free Form Text Only")
TERTILES = f"array({1 / 3!r}, {2 / 3!r})"
BANDS = ("low", "middle", "high")


def band(share, cuts):
    """low / middle / high by the year's exact tertile cuts; null share -> no band."""
    return (
        F.when(share.isNull(), F.lit(None).cast("string"))
        .when(share < cuts[0], F.lit("low"))
        .when(share < cuts[1], F.lit("middle"))
        .otherwise(F.lit("high"))
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--silver", required=True, help="root of the silver layer")
    ap.add_argument("--gold", required=True, help="root of the gold layer")
    ap.add_argument("--year", required=True, type=int)
    ap.add_argument("--version", required=True)
    ap.add_argument("--metrics-out", required=True)
    args = ap.parse_args(argv)

    spark = build_spark(f"gold_hmda_{args.year}")
    metrics = {
        "year": args.year,
        "version": args.version,
        "started_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }

    c = F.col
    clean = spark.read.parquet(f"{args.silver}/hmda_clean").filter(c("hmda_year") == args.year)
    silver_rows = clean.count()
    outside = clean.filter(c("msa") == OUTSIDE_METRO).count()

    def count_if(cond):
        return F.sum(F.when(cond, 1).otherwise(0))

    race_known = ~c("derived_race").isin(*RACE_UNKNOWN)
    minority = race_known & (
        (c("derived_ethnicity") == "Hispanic or Latino") | (c("derived_race") != "White")
    )
    age_known = c("applicant_age_above_62").isin("Yes", "No")

    counts = (
        clean.filter(c("msa") != OUTSIDE_METRO)
        .groupBy("msa")
        .agg(
            F.count(F.lit(1)).alias("applications"),
            count_if(c("action_taken") == "1").alias("originations"),
            count_if(c("action_taken") == "3").alias("denials"),
            count_if(race_known).alias("race_known"),
            count_if(minority).alias("minority"),
            count_if(age_known).alias("age_known"),
            count_if(c("applicant_age_above_62") == "Yes").alias("age62"),
            count_if((c("action_taken") == "3") & minority).alias("minority_denials"),
            count_if((c("action_taken") == "3") & (c("applicant_age_above_62") == "Yes")).alias(
                "age62_denials"
            ),
        )
        .withColumn("denial_rate", c("denials") / c("applications"))
        .withColumn("minority_share", F.when(c("race_known") > 0, c("minority") / c("race_known")))
        .withColumn("age62_share", F.when(c("age_known") > 0, c("age62") / c("age_known")))
        .withColumn("minority_denial_rate", F.when(c("minority") > 0, c("minority_denials") / c("minority")))
        .withColumn("age62_denial_rate", F.when(c("age62") > 0, c("age62_denials") / c("age62")))
    )
    counts.persist()

    cuts_row = counts.select(
        F.expr(f"percentile(minority_share, {TERTILES})").alias("m"),
        F.expr(f"percentile(age62_share, {TERTILES})").alias("a"),
    ).first()
    m_cut, a_cut = list(cuts_row["m"] or []), list(cuts_row["a"] or [])
    context = counts
    if m_cut and a_cut:
        context = counts.withColumn(
            "minority_band", band(c("minority_share"), [F.lit(v) for v in m_cut])
        ).withColumn("age62_band", band(c("age62_share"), [F.lit(v) for v in a_cut]))
    else:  # no metro has a computable share: no bands can be cut
        context = counts.withColumn("minority_band", F.lit(None).cast("string")).withColumn(
            "age62_band", F.lit(None).cast("string")
        )

    rows = context.collect()
    n_metros = len(rows)
    metrics.update(
        silver_row_count=silver_rows,
        outside_metro_applications=outside,
        metro_count=n_metros,
        applications=sum(r["applications"] for r in rows),
        minority_cuts=m_cut,
        age62_cuts=a_cut,
        minority_bands={b: sum(1 for r in rows if r["minority_band"] == b) for b in BANDS},
        age62_bands={b: sum(1 for r in rows if r["age62_band"] == b) for b in BANDS},
    )

    problems = []
    if n_metros == 0:
        problems.append("no metros")
    if metrics["applications"] + outside != silver_rows:
        problems.append(
            f"metro counts ({metrics['applications']}) + outside-metro ({outside}) "
            f"!= silver rows ({silver_rows})"
        )
    bad = [
        r["msa"]
        for r in rows
        if r["originations"] + r["denials"] > r["applications"]
        or r["minority_denials"] > r["minority"]
        or r["age62_denials"] > r["age62"]
        or not all(
            r[s] is None or 0 <= r[s] <= 1
            for s in (
                "denial_rate",
                "minority_share",
                "age62_share",
                "minority_denial_rate",
                "age62_denial_rate",
            )
        )
    ]
    if bad:
        problems.append(f"impossible counts or shares for metros {sorted(bad)[:5]}")
    banded = sum(1 for r in rows if r["minority_share"] is not None)
    if banded >= 3 and any(metrics["minority_bands"][b] == 0 for b in BANDS):
        problems.append(f"minority bands are not thirds: {metrics['minority_bands']}")
    age_banded = sum(1 for r in rows if r["age62_share"] is not None)
    if age_banded >= 3 and any(metrics["age62_bands"][b] == 0 for b in BANDS):
        problems.append(f"age62 bands are not thirds: {metrics['age62_bands']}")
    if problems:
        metrics.update(status="failed_dq", problems=problems)
        write_metrics(args.metrics_out, metrics)
        print(f"hmda_context {args.year} checks failed: {problems}", file=sys.stderr)
        spark.stop()
        return EXIT_DQ

    fs = Fs(spark, args.gold)
    tmp = f"{args.gold}/_tmp/hmda_context_{args.year}"
    live = f"{args.gold}/hmda_context/hmda_year={args.year}"
    context.coalesce(1).sortWithinPartitions("msa").write.mode("overwrite").option(
        "compression", "snappy"
    ).parquet(tmp)
    fs.replace(tmp, live)

    metrics.update(status="ok", output=live, finished_at=datetime.now(UTC).isoformat(timespec="seconds"))
    write_metrics(args.metrics_out, metrics)
    spark.stop()
    print(
        f"hmda_context {args.year}: {n_metros:,} metros, {metrics['applications']:,} applications -> {live}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
