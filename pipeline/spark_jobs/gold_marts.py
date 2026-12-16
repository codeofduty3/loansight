"""Gold job (gold_marts DAG): the final, business-ready loan file.

Reads the silver train_stack and writes ONE cleaned parquet file:
  - codes decoded to glossary text ('P' -> 'Purchase', 'R' -> 'Retail', ...)
  - plain-English column names (orig_upb -> loan_amount, ...)
  - engineered buckets: credit_band, ltv_bucket, dti_bucket

Codes without a known mapping pass through unchanged. Output is coalesced to a
single parquet file under --output (read it with DuckDB:
read_parquet('<output>/*.parquet')).

spark-submit gold_marts.py --input /opt/shared/samples/train_stack_spark \
    --output /opt/shared/samples/gold --metrics-out /opt/shared/samples/_gold_metrics.json
"""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, datetime

from common import build_spark, local_uri, write_metrics


def decode(col: str, mapping: dict[str, str]) -> str:
    whens = " ".join(f"WHEN {col} = '{k}' THEN '{v}'" for k, v in mapping.items())
    return f"CASE {whens} ELSE {col} END"


# Fannie Mae Single-Family Loan Performance glossary codes.
CHANNEL = {"R": "Retail", "C": "Correspondent", "B": "Broker"}
YES_NO = {"Y": "Yes", "N": "No", "U": "Unknown"}
PURPOSE = {
    "P": "Purchase",
    "C": "Cash-Out Refinance",
    "R": "No Cash-Out Refinance",
    "U": "Refinance Not Specified",
}
PROPERTY = {
    "SF": "Single-Family",
    "CO": "Condominium",
    "CP": "Co-operative",
    "MH": "Manufactured Housing",
    "PU": "Planned Unit Development",
}
OCCUPANCY = {"P": "Principal Residence", "S": "Second Home", "I": "Investment Property", "U": "Unknown"}
AMORT = {"FRM": "Fixed Rate", "ARM": "Adjustable Rate"}
SPECIAL = {"H": "HomeReady", "F": "HFA Preferred", "R": "RefiNow", "O": "Other", "7": "Not Applicable"}

CREDIT_BAND = """CASE WHEN credit_score IS NULL THEN 'Unknown'
  WHEN credit_score < 620 THEN '< 620' WHEN credit_score < 660 THEN '620-659'
  WHEN credit_score < 700 THEN '660-699' WHEN credit_score < 740 THEN '700-739'
  WHEN credit_score < 780 THEN '740-779' ELSE '780+' END"""
LTV_BUCKET = """CASE WHEN ltv IS NULL THEN 'Unknown'
  WHEN ltv <= 60 THEN '<= 60' WHEN ltv <= 70 THEN '60-70' WHEN ltv <= 80 THEN '70-80'
  WHEN ltv <= 90 THEN '80-90' WHEN ltv <= 95 THEN '90-95' ELSE '> 95' END"""
DTI_BUCKET = """CASE WHEN dti IS NULL THEN 'Unknown'
  WHEN dti <= 20 THEN '<= 20' WHEN dti <= 30 THEN '20-30' WHEN dti <= 40 THEN '30-40'
  ELSE '> 40' END"""


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--output", required=True)
    ap.add_argument("--metrics-out", required=True)
    args = ap.parse_args(argv)

    spark = build_spark("gold_marts")
    started = datetime.now(UTC)
    spark.read.parquet(local_uri(args.input)).createOrReplaceTempView("silver")

    # S608: the CASE/bucket SQL below is built from constant mappings, never user input.
    loans = spark.sql(
        f"""SELECT
      loan_id,
      vintage                                   AS acquisition_quarter,
      state,
      orig_rate                                 AS interest_rate_pct,
      orig_upb                                  AS loan_amount,
      CAST(term AS INT)                         AS term_months,
      CAST(credit_score AS INT)                 AS credit_score,
      {CREDIT_BAND}                             AS credit_band,
      CAST(co_credit_score AS INT)              AS co_borrower_credit_score,
      CAST(n_borrowers AS INT)                  AS num_borrowers,
      ltv                                       AS ltv_pct,
      {LTV_BUCKET}                              AS ltv_bucket,
      ocltv                                     AS combined_ltv_pct,
      dti                                       AS dti_pct,
      {DTI_BUCKET}                              AS dti_bucket,
      CAST(units AS INT)                        AS num_units,
      mi_pct                                    AS mortgage_insurance_pct,
      {decode("fthb", YES_NO)}                  AS first_time_buyer,
      {decode("purpose", PURPOSE)}              AS loan_purpose,
      {decode("ptype", PROPERTY)}               AS property_type,
      {decode("occ", OCCUPANCY)}                AS occupancy,
      {decode("channel", CHANNEL)}              AS origination_channel,
      {decode("amort", AMORT)}                  AS amortization_type,
      {decode("prepay_pen", YES_NO)}            AS prepayment_penalty,
      {decode("special", SPECIAL)}              AS special_program,
      hmda_denial_rate                          AS area_denial_rate,
      hmda_source                               AS area_denial_source,
      in_pop                                    AS in_modeling_population,
      CAST(y AS BOOLEAN)                        AS defaulted_within_36m
      FROM silver"""  # noqa: S608
    )

    # One final file: coalesce to a single parquet part.
    loans.coalesce(1).write.mode("overwrite").option("compression", "snappy").parquet(local_uri(args.output))
    n = spark.read.parquet(local_uri(args.output)).count()

    metrics = {
        "row_count": n,
        "input": args.input,
        "output": args.output,
        "started_at": started.isoformat(timespec="seconds"),
        "finished_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "status": "ok" if n else "failed_empty",
    }
    write_metrics(args.metrics_out, metrics)
    print("gold rows:", n)
    spark.stop()
    return 0 if n else 2


if __name__ == "__main__":
    sys.exit(main())
