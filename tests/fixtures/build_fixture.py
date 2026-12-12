# ruff: noqa: E501 - long lines are SQL inside strings
"""Build the serving-file fixture from the 20% sample (``make fixture``).

Writes ``tests/fixtures/loansight_fixture.duckdb`` (every serving table in
``loansight_common.schemas.SERVING_TABLES``) and ``tests/fixtures/serving/current.json``,
then runs ``check_duckdb`` and ``ServingPointer`` on them. The API, the agents and the app
build against these two files until the first real ``export_serving`` run.

Input: the 20% sample, one ``{yyyy}Q{q}_sample.parquet`` per acquisition quarter in the raw
Fannie Mae layout (columns ``f1`` … ``f114``), in ``--sample-dir`` (default ``tests/fixtures/inputs/``, which ``make fixture`` pulls from the DVC remote).

What is real and what is not:

- Real: the loans, their monthly history, the snapshot features, outcomes, payment-trouble
  rules, tiers and the r2 order within a tier (from ``risk/loansight_risk/rules.py``), list
  movement and portfolio counts, all computed from the sample with the definitions in
  ``docs/data.md``; and the HMDA minority and age-62 bands in ``fairness_report``, read from
  the pipeline's ``gold/hmda_context`` export in ``--hmda-dir``.
- Not real: the probabilities come from ``COEFFICIENTS`` below, a fixed formula on the
  payment-trouble loans, not the R2 model; which tiers the model orders is fixed in
  ``ORDER_SOURCE``, not an order check; and the ``model_registry`` metrics are placeholders.
  The loans are not a random sample either: loans with payment trouble are oversampled so every
  tier has at least 50 loans and its review queue can fill.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from datetime import UTC, date, datetime
from pathlib import Path

import duckdb

from loansight_common.releases import format_release, parse_release, previous_release
from loansight_common.schemas import SERVING_TABLES, ServingPointer, check_duckdb

HERE = Path(__file__).resolve().parent
# The rules and the order within a tier come from risk/loansight_risk/rules.py, the one definition.
# Imported from the source tree so the fixture build doesn't need the risk package's dependencies.
sys.path.insert(0, str(HERE.parents[1] / "risk"))
from loansight_risk import rules  # noqa: E402

OUT_DB = HERE / "loansight_fixture.duckdb"
OUT_POINTER = HERE / "serving" / "current.json"

SERVED = ["2025-06", "2025-12", "2026-06"]  # complete outcomes, so far, live
LIVE = SERVED[-1]
DATA_END = parse_release(LIVE)  # last month of data: the live release
# Every release the fixture computes: the served ones and the release before each, for movement.
COMPUTED = sorted({r for s in SERVED for r in (s, previous_release(s))})

N_TROUBLE = 1500  # loans late or in forbearance at some point in the year before a served release
N_FORBEARANCE = 400  # more loans in forbearance in that time, so tier 3 fills its 50-loan queue
N_CLEAN = 2500  # loans with no late month or forbearance in that time
N_EXITED = 300  # loans that left the book before the first served release (Find a loan)
# Which order each tier uses in the fixture: fixed, so both values appear (production: the order check).
ORDER_SOURCE = {1: "rule", 2: "model", 3: "model", 4: "model"}
MAX_BYTES = 4_000_000  # tests/test_repo.py keeps tests/fixtures/ under 5 MB

DEFAULT_CODES = ("02", "03", "09", "15")
PREPAID_CODE = "01"

# Fixed coefficients on standardized inputs (capped at ±3 SD): a stand-in for the R2 model, not a fit.
# Standardized among the payment-trouble loans of each release, the loans the model scores.
INTERCEPT = -2.0
COEFFICIENTS = {
    "credit_score": -0.55,
    "dti": 0.30,
    "orig_ltv": 0.25,
    "orig_interest_rate": 0.20,
    "rate_change": 0.10,
    "loan_age": -0.10,
    "num_borrowers": -0.20,
    "months_delinquent_now": 0.60,
    "late_months_12m": 0.40,
    "months_since_last_late": -0.35,
    "in_forbearance_now": 0.30,
    "modified": 0.10,
}
CALIB_A, CALIB_B = 0.9, -0.1  # placeholder Platt parameters
DRIVER_TEXT = {
    "credit_score": "'Credit score ' || CAST(credit_score AS INTEGER)",
    "dti": "'DTI ' || dti || '%'",
    "orig_ltv": "'LTV ' || orig_ltv || '%'",
    "orig_interest_rate": "'Rate at origination ' || orig_interest_rate || '%'",
    "rate_change": "'Rate change ' || round(rate_change, 2) || ' points'",
    "loan_age": "'Loan age ' || loan_age || ' months'",
    "num_borrowers": "'Borrowers: ' || num_borrowers",
    "months_delinquent_now": "months_delinquent_now || ' payments behind'",
    "late_months_12m": "'Late ' || late_months_12m || ' of the last 12 months'",
    "months_since_last_late": "'Last late ' || months_since_last_late || ' months ago'",
    "in_forbearance_now": "'In forbearance now'",
    "modified": "'Loan modified'",
}

CODE_LABELS = {
    "channel": {"R": "Retail", "C": "Correspondent", "B": "Broker"},
    "loan_purpose": {
        "P": "Purchase",
        "C": "Cash-out refinance",
        "R": "No cash-out refinance",
        "U": "Refinance, not specified",
    },
    "property_type": {
        "SF": "Single-family",
        "CO": "Condominium",
        "CP": "Co-operative",
        "MH": "Manufactured housing",
        "PU": "Planned unit development",
    },
    "occupancy_status": {
        "P": "Principal residence",
        "S": "Second home",
        "I": "Investment property",
        "U": "Unknown",
    },
    "first_time_homebuyer": {"Y": "Yes", "N": "No", "U": "Unknown"},
    "special_eligibility": {
        "H": "HomeReady",
        "F": "HFA Preferred",
        "R": "RefiNow",
        "O": "Other",
        "7": "None",
    },
    "amortization_type": {"FRM": "Fixed rate", "ARM": "Adjustable rate"},
    "prepayment_penalty": {"Y": "Yes", "N": "No"},
}


def mmyyyy(d: date) -> str:
    return f"{d.month:02d}{d.year:04d}"


def months_back(d: date, n: int) -> date:
    y, m = divmod(d.year * 12 + d.month - 1 - n, 12)
    return date(y, m + 1, 1)


def sql_list(values) -> str:
    return "(" + ", ".join(f"'{v}'" for v in values) + ")"


def select_loans(con: duckdb.DuckDBPyConnection, files: str) -> None:
    """Pick the fixture's loans by MD5 of the loan ID, so a rebuild picks the same ones."""
    first = parse_release(SERVED[0])
    span = date_diff_months(months_back(first, 12), DATA_END)
    recent = [mmyyyy(months_back(DATA_END, n)) for n in range(span + 1)]
    con.execute(f"""
        CREATE TABLE pool AS
        SELECT f2 AS loan_id,
               max(strptime(f3, '%m%Y'))::DATE AS last_month,
               bool_or(f3 = '{mmyyyy(first)}' AND f44 IS NULL) AS active_at_first,
               bool_or(f3 IN {sql_list(recent)} AND (TRY_CAST(f40 AS INTEGER) >= 1 OR f102 = 'F')) AS trouble,
               bool_or(f3 IN {sql_list(recent)} AND f102 = 'F') AS forbearance
        FROM read_parquet('{files}')
        GROUP BY f2
    """)
    con.execute(f"""
        CREATE TABLE chosen AS
        WITH trouble AS (
            SELECT loan_id FROM pool WHERE active_at_first AND trouble ORDER BY md5(loan_id) LIMIT {N_TROUBLE}
        )
        SELECT loan_id FROM trouble
        UNION ALL
        (SELECT loan_id FROM pool WHERE active_at_first AND forbearance
            AND loan_id NOT IN (SELECT loan_id FROM trouble)
         ORDER BY md5(loan_id) LIMIT {N_FORBEARANCE})
        UNION ALL
        (SELECT loan_id FROM pool WHERE active_at_first AND NOT trouble ORDER BY md5(loan_id) LIMIT {N_CLEAN})
        UNION ALL
        (SELECT loan_id FROM pool WHERE last_month < DATE '{first}' ORDER BY md5(loan_id) LIMIT {N_EXITED})
    """)


def date_diff_months(a: date, b: date) -> int:
    return (b.year - a.year) * 12 + b.month - a.month


def load_history(con: duckdb.DuckDBPyConnection, files: str) -> None:
    con.execute(f"""
        CREATE TABLE hist AS
        SELECT f2 AS loan_id,
               regexp_extract(filename, '(\\d{{4}}Q\\d)', 1) AS acquisition_quarter,
               strptime(f3, '%m%Y')::DATE AS month,
               f4 AS channel,
               TRY_CAST(f8 AS DOUBLE) AS orig_interest_rate,
               TRY_CAST(f9 AS DOUBLE) AS current_interest_rate,
               TRY_CAST(f10 AS DOUBLE) AS orig_upb,
               TRY_CAST(f12 AS DOUBLE) AS current_upb,
               TRY_CAST(f13 AS BIGINT) AS orig_loan_term,
               TRY_CAST(f16 AS BIGINT) AS loan_age,
               TRY_CAST(f20 AS BIGINT) AS orig_ltv,
               TRY_CAST(f21 AS BIGINT) AS orig_cltv,
               TRY_CAST(f22 AS BIGINT) AS num_borrowers,
               TRY_CAST(f23 AS BIGINT) AS dti,
               TRY_CAST(f24 AS BIGINT) AS cs_borrower,
               TRY_CAST(f25 AS BIGINT) AS cs_coborrower,
               f26 AS first_time_homebuyer,
               f27 AS loan_purpose,
               f28 AS property_type,
               TRY_CAST(f29 AS BIGINT) AS num_units,
               f30 AS occupancy_status,
               f31 AS property_state,
               coalesce(nullif(f32, ''), '00000') AS msa,
               coalesce(TRY_CAST(f34 AS DOUBLE), 0) AS mi_pct,
               f35 AS amortization_type,
               f36 AS prepayment_penalty,
               TRY_CAST(f40 AS BIGINT) AS dq,
               f42 = 'Y' AS mod_flag,
               f44 AS zb_code,
               TRY_STRPTIME(f45, '%m%Y')::DATE AS zb_date,
               f79 AS special_eligibility,
               f87 = 'Y' AS high_balance,
               coalesce(f102 = 'F', false) AS forb,
               nullif(trim(f6), '') AS servicer
        FROM read_parquet('{files}', filename = true)
        WHERE f2 IN (SELECT loan_id FROM chosen) AND f3 IS NOT NULL
    """)
    # A month is a default month: 90+ days late and not in forbearance, or a default zero-balance code.
    con.execute(f"""
        CREATE TABLE hist2 AS
        SELECT *,
               (coalesce(dq, 0) >= 3 AND NOT forb) OR coalesce(zb_code IN {sql_list(DEFAULT_CODES)}, false)
                   AS is_default,
               coalesce(dq, 0) >= 1 AS is_late
        FROM hist
    """)


def build_gold(con: duckdb.DuckDBPyConnection) -> None:
    releases = ", ".join(f"(DATE '{parse_release(r)}')" for r in COMPUTED)
    con.execute(f"CREATE TABLE releases AS SELECT * FROM (VALUES {releases}) AS t(release_month)")

    # loan_snapshots: active (no zero-balance code) and not in default at the release month.
    con.execute("""
        CREATE TABLE loan_snapshots AS
        WITH at_t AS (
            SELECT h.*, r.release_month
            FROM hist2 h JOIN releases r ON h.month = r.release_month
            WHERE h.zb_code IS NULL AND NOT h.is_default
        ),
        window_stats AS (
            SELECT a.loan_id, a.release_month,
                   count(*) FILTER (WHERE h.is_late AND h.month > a.release_month - INTERVAL 6 MONTH) AS late_6m,
                   count(*) FILTER (WHERE h.is_late AND h.month > a.release_month - INTERVAL 12 MONTH) AS late_12m,
                   bool_or(h.is_late) AS ever_late,
                   max(h.month) FILTER (WHERE h.is_late) AS last_late,
                   bool_or(h.forb AND h.month > a.release_month - INTERVAL 6 MONTH) AS forb_6m,
                   bool_or(h.forb) AS ever_forb,
                   max(h.month) FILTER (WHERE h.forb) AS last_forb
            FROM at_t a
            JOIN hist2 h ON h.loan_id = a.loan_id
                AND h.month <= a.release_month AND h.month > a.release_month - INTERVAL 36 MONTH
            GROUP BY a.loan_id, a.release_month
        ),
        -- L_trouble_v2 inputs (common/loansight_common/features.py): months t-36 .. t, where
        -- t-36 only serves as the month before a cure in t-35.
        reach AS (
            SELECT a.loan_id, a.release_month, h.month, coalesce(h.dq, 0) AS dq, h.forb,
                   lag(h.dq) OVER (PARTITION BY a.loan_id, a.release_month ORDER BY h.month) AS prev_dq
            FROM at_t a
            JOIN hist2 h ON h.loan_id = a.loan_id
                AND h.month <= a.release_month AND h.month >= a.release_month - INTERVAL 36 MONTH
        ),
        v2 AS (
            SELECT loan_id, release_month,
                   max(month) FILTER (WHERE dq = 0 AND month > release_month - INTERVAL 36 MONTH) AS last_current,
                   least(6, coalesce(max(dq) FILTER (WHERE month > release_month - INTERVAL 12 MONTH), 0))
                       AS worst_dq_12m,
                   count(*) FILTER (WHERE dq = 0 AND prev_dq >= 1 AND month > release_month - INTERVAL 36 MONTH)
                       AS cures_36m,
                   count(*) FILTER (WHERE forb AND month > release_month - INTERVAL 12 MONTH) AS forb_months_12m
            FROM reach
            GROUP BY loan_id, release_month
        ),
        ever_mod AS (
            SELECT a.loan_id, a.release_month, bool_or(h.mod_flag) AS modified
            FROM at_t a JOIN hist2 h ON h.loan_id = a.loan_id AND h.month <= a.release_month
            GROUP BY a.loan_id, a.release_month
        )
        SELECT a.loan_id, a.release_month, a.acquisition_quarter, a.property_state, a.msa,
               least(a.cs_borrower, a.cs_coborrower) AS credit_score,
               a.cs_coborrower IS NOT NULL AS has_co_borrower,
               a.num_borrowers, a.orig_ltv, a.orig_cltv, a.dti, a.orig_interest_rate, a.orig_upb,
               a.orig_loan_term, a.loan_purpose, a.occupancy_status, a.property_type, a.num_units,
               a.first_time_homebuyer, a.channel, a.special_eligibility, a.mi_pct, a.high_balance,
               a.amortization_type, a.prepayment_penalty,
               coalesce(a.dq, 0) AS months_delinquent_now,
               w.late_6m AS late_months_6m,
               w.late_12m AS late_months_12m,
               w.ever_late AS ever_late_3y,
               least(36, coalesce(date_diff('month', w.last_late, a.release_month), 36)) AS months_since_last_late,
               a.forb AS in_forbearance_now,
               w.forb_6m AS forbearance_6m,
               w.ever_forb AS ever_forbearance_3y,
               least(36, coalesce(date_diff('month', w.last_forb, a.release_month), 36)) AS months_since_forbearance,
               m.modified,
               a.loan_age, a.current_interest_rate,
               a.current_interest_rate - a.orig_interest_rate AS rate_change,
               a.current_upb,
               CASE WHEN coalesce(a.dq, 0) >= 1
                    THEN least(36, coalesce(date_diff('month', v.last_current, a.release_month), 36))
                    ELSE 0 END AS consec_late,
               v.worst_dq_12m, v.cures_36m, v.forb_months_12m,
               a.servicer
        FROM at_t a
        JOIN window_stats w USING (loan_id, release_month)
        JOIN v2 v USING (loan_id, release_month)
        JOIN ever_mod m USING (loan_id, release_month)
    """)

    # loan_outcomes: months t+1 … t+12, observed up to DATA_END.
    con.execute(f"""
        CREATE TABLE loan_outcomes AS
        WITH w AS (
            SELECT s.loan_id, s.release_month,
                   min(h.month) FILTER (WHERE h.is_default) AS default_month,
                   min(coalesce(h.zb_date, h.month)) FILTER (WHERE h.zb_code = '{PREPAID_CODE}') AS prepaid_month,
                   min(coalesce(h.zb_date, h.month)) FILTER (
                       WHERE h.zb_code IS NOT NULL AND h.zb_code NOT IN {sql_list((PREPAID_CODE, *DEFAULT_CODES))}
                   ) AS other_month
            FROM loan_snapshots s
            LEFT JOIN hist2 h ON h.loan_id = s.loan_id
                AND h.month > s.release_month AND h.month <= s.release_month + INTERVAL 12 MONTH
            GROUP BY s.loan_id, s.release_month
        )
        SELECT loan_id, release_month,
               default_month IS NOT NULL AS default_next_12m,
               default_month,
               CASE WHEN default_month IS NOT NULL THEN 'defaulted'
                    WHEN prepaid_month IS NOT NULL THEN 'prepaid'
                    WHEN other_month IS NOT NULL THEN 'other_exit'
                    ELSE 'active' END AS outcome,
               coalesce(default_month, prepaid_month, other_month) AS outcome_month,
               least(12, date_diff('month', release_month, DATE '{DATA_END}')) AS months_observed,
               CASE WHEN date_diff('month', release_month, DATE '{DATA_END}') >= 12
                    THEN 'complete' ELSE 'so_far' END AS outcome_status,
               least(release_month + INTERVAL 12 MONTH, DATE '{DATA_END}')::DATE AS updated_release
        FROM w
    """)

    # loan_flags: R1–R4, R9, the tier and its reason, from rules.py.
    con.execute(f"CREATE TABLE loan_flags AS {rules.loan_flags_sql('loan_snapshots')}")

    # loan_scores: the fixed formula on standardized inputs, for the payment-trouble loans.
    feats = list(COEFFICIENTS)
    stats = ", ".join(
        f"avg(CAST({f} AS DOUBLE)) OVER w AS mean_{f}, stddev_pop(CAST({f} AS DOUBLE)) OVER w AS sd_{f}"
        for f in feats
    )
    contrib = ", ".join(
        f"{COEFFICIENTS[f]} * greatest(-3, least(3, coalesce("
        f"(coalesce(CAST({f} AS DOUBLE), mean_{f}) - mean_{f}) / nullif(sd_{f}, 0), 0)))"
        f" AS c_{f}"
        for f in feats
    )
    logit = f"{INTERCEPT} + " + " + ".join(f"c_{f}" for f in feats)
    drivers = ", ".join(f"{{'contribution': c_{f}, 'feature': '{f}'}}" for f in feats)
    con.execute(f"""
        CREATE TABLE loan_scores AS
        WITH trouble AS (
            SELECT s.*, f.tier FROM loan_snapshots s JOIN loan_flags f USING (loan_id, release_month)
            WHERE f.payment_trouble
        ),
        z AS (SELECT *, {stats} FROM trouble WINDOW w AS (PARTITION BY release_month)),
        c AS (SELECT *, {contrib} FROM z),
        p AS (
            SELECT *, {logit} AS logit,
                   list_slice(list_sort([{drivers}], 'DESC'), 1, 3) AS top3
            FROM c
        )
        SELECT loan_id, release_month,
               strftime(release_month, '%Y-%m') || '_r1' AS model_version,
               1 / (1 + exp(-logit)) AS pd_raw,
               1 / (1 + exp(-({CALIB_A} * logit + {CALIB_B}))) AS pd_calibrated,
               row_number() OVER (PARTITION BY release_month, tier ORDER BY logit DESC, loan_id) AS rank_in_tier,
               list_transform(top3, lambda x: {{'feature': x.feature, 'contribution': x.contribution}}) AS top_drivers
        FROM p
    """)

    # watchlist: each tier in its ORDER_SOURCE order, then one rank across the list.
    source_case = "CASE r.tier " + " ".join(f"WHEN {t} THEN '{o}'" for t, o in ORDER_SOURCE.items()) + " END"
    con.execute(f"""
        CREATE TABLE watchlist_now AS
        WITH r AS (
            SELECT r.*, row_number() OVER (PARTITION BY r.release_month, r.tier ORDER BY r.rank) AS rule_rank
            FROM ({rules.trouble_ranks_sql("loan_snapshots")}) r
        ),
        o AS (
            SELECT r.loan_id, r.release_month, r.tier, {source_case} AS order_source,
                   CASE WHEN {source_case} = 'model' THEN sc.rank_in_tier ELSE r.rule_rank END AS rank_in_tier,
                   sc.pd_calibrated
            FROM r JOIN loan_scores sc USING (loan_id, release_month)
        )
        SELECT o.loan_id, o.release_month,
               row_number() OVER (PARTITION BY o.release_month ORDER BY o.tier, o.rank_in_tier) AS rank,
               o.tier, o.rank_in_tier, o.order_source, o.pd_calibrated, f.tier_reason AS reason
        FROM o JOIN loan_flags f USING (loan_id, release_month)
    """)
    con.execute("""
        CREATE TABLE watchlist AS
        SELECT w.*, p.tier AS previous_tier, p.rank AS previous_rank,
               CASE WHEN p.rank IS NULL THEN 'new'
                    WHEN w.rank < p.rank THEN 'moved_up'
                    WHEN w.rank > p.rank THEN 'moved_down'
                    ELSE 'same' END AS change_since_previous
        FROM watchlist_now w
        LEFT JOIN watchlist_now p
            ON p.loan_id = w.loan_id AND p.release_month = (w.release_month - INTERVAL 3 MONTH)::DATE
    """)

    # list_movement: payment-trouble loans at the previous release or now.
    con.execute("""
        CREATE TABLE list_movement AS
        WITH pairs AS (
            SELECT r.release_month, (r.release_month - INTERVAL 3 MONTH)::DATE AS prev_month, l.loan_id
            FROM releases r
            JOIN (SELECT DISTINCT loan_id FROM hist2) l ON true
        ),
        st AS (
            SELECT p.release_month, p.loan_id,
                   fp.tier AS prev_tier, fn.tier AS now_tier, fn.loan_id IS NOT NULL AS in_snapshot_now,
                   coalesce(sp.current_upb, hp.current_upb, 0) AS prev_upb,
                   (SELECT bool_or(h.is_default) FROM hist2 h
                     WHERE h.loan_id = p.loan_id AND h.month > p.prev_month AND h.month <= p.release_month)
                       AS defaulted
            FROM pairs p
            LEFT JOIN loan_flags fp ON fp.loan_id = p.loan_id AND fp.release_month = p.prev_month
            LEFT JOIN loan_flags fn ON fn.loan_id = p.loan_id AND fn.release_month = p.release_month
            LEFT JOIN loan_snapshots sp ON sp.loan_id = p.loan_id AND sp.release_month = p.prev_month
            LEFT JOIN hist2 hp ON hp.loan_id = p.loan_id AND hp.month = p.prev_month
            WHERE fp.tier IS NOT NULL OR fn.tier IS NOT NULL
        )
        SELECT release_month,
               coalesce('tier_' || prev_tier, 'not_listed') AS from_status,
               CASE WHEN now_tier IS NOT NULL THEN 'tier_' || now_tier
                    WHEN in_snapshot_now THEN 'off_list'
                    WHEN defaulted THEN 'defaulted'
                    ELSE 'exited' END AS to_status,
               count(*) AS loans,
               sum(prev_upb) AS upb
        FROM st
        WHERE release_month IN (SELECT release_month FROM releases)
        GROUP BY ALL
    """)


# Fannie Mae's msa field (field 32) moved to the 2023 OMB metro delineations during the second
# half of 2025, metro by metro (Cleveland 17460 -> 17410 in September 2025; Atlanta 12060 -> 12054
# and 31924 in December 2025). HMDA 2024 and 2025 use the new codes. The old-to-new map comes
# from the sample itself: the codes of the same loans in June 2025 and June 2026. Old metros that
# became non-metro (new code 00000) get no band.
SWITCH_BEFORE, SWITCH_AFTER = "062025", "062026"


def metro_crosswalk(con: duckdb.DuckDBPyConnection, files: str) -> None:
    """old_msa -> new_msa pairs, from every sample loan whose code changed at the switch."""
    con.execute(f"""
        CREATE TABLE metro_crosswalk AS
        WITH a AS (SELECT f2, f32 AS old_msa FROM read_parquet('{files}') WHERE f3 = '{SWITCH_BEFORE}'),
             b AS (SELECT f2, f32 AS new_msa FROM read_parquet('{files}') WHERE f3 = '{SWITCH_AFTER}'),
             pairs AS (
                 SELECT old_msa, new_msa, count(*) AS loans FROM a JOIN b USING (f2)
                 WHERE old_msa <> new_msa AND old_msa <> '00000' AND new_msa <> '00000'
                 GROUP BY 1, 2
             )
        SELECT old_msa, new_msa FROM pairs
        WHERE loans >= 50
    """)


def load_hmda(con: duckdb.DuckDBPyConnection, hmda_dir: Path) -> None:
    """Metro bands per HMDA year, read from the pipeline's ``gold/hmda_context`` export (D6, #18).

    The counts, shares and bands are computed once, by ``pipeline/spark_jobs/gold_hmda.py``;
    here they are only read, so the fixture and production share one definition. The only
    thing still computed is the band of an old Fannie Mae code: its new metros' counts
    added together, cut at the year's thresholds re-derived from the same table.
    """
    years = sorted({parse_release(r).year - 1 for r in SERVED})
    missing = [str(hmda_dir / f"hmda_year={y}") for y in years if not (hmda_dir / f"hmda_year={y}").is_dir()]
    if missing:
        raise SystemExit(
            f"missing gold/hmda_context partitions {missing}; export them from the lake "
            "(tests/fixtures/README.md, 'HMDA context')"
        )
    con.execute(f"""
        CREATE TABLE hmda_metro AS
        SELECT hmda_year, msa, minority_share, age62_share, minority_band, age62_band,
               race_known, minority, age_known, age62
        FROM read_parquet('{hmda_dir}/**/*.parquet', hive_partitioning = true)
        WHERE hmda_year IN ({", ".join(str(y) for y in years)})
    """)
    con.execute("""
        CREATE TABLE hmda_cuts AS
        SELECT hmda_year,
               quantile_cont(minority_share, [1 / 3, 2 / 3]) AS m_cut,
               quantile_cont(age62_share, [1 / 3, 2 / 3]) AS a_cut
        FROM hmda_metro GROUP BY 1
    """)
    con.execute("""
        CREATE TABLE hmda_bands AS
        SELECT hmda_year, msa, minority_band, age62_band FROM hmda_metro
        WHERE minority_band IS NOT NULL AND age62_band IS NOT NULL
        UNION ALL
        SELECT m.hmda_year, m.msa,
               CASE WHEN m.minority_share < c.m_cut[1] THEN 'low'
                    WHEN m.minority_share < c.m_cut[2] THEN 'middle' ELSE 'high' END,
               CASE WHEN m.age62_share < c.a_cut[1] THEN 'low'
                    WHEN m.age62_share < c.a_cut[2] THEN 'middle' ELSE 'high' END
        FROM (
            SELECT h.hmda_year, x.old_msa AS msa,
                   sum(h.minority) / nullif(sum(h.race_known), 0) AS minority_share,
                   sum(h.age62) / nullif(sum(h.age_known), 0) AS age62_share
            FROM metro_crosswalk x JOIN hmda_metro h ON h.msa = x.new_msa
            WHERE x.old_msa NOT IN (SELECT msa FROM hmda_metro)
            GROUP BY 1, 2
        ) m JOIN hmda_cuts c USING (hmda_year)
        WHERE m.minority_share IS NOT NULL AND m.age62_share IS NOT NULL
    """)
    unmatched = con.execute("""
        SELECT DISTINCT s.msa FROM loan_snapshots s
        WHERE s.msa <> '00000'
          AND NOT EXISTS (SELECT 1 FROM hmda_bands b WHERE b.msa = s.msa AND b.hmda_year = year(s.release_month) - 1)
        ORDER BY 1
    """).fetchall()
    total = con.execute("SELECT count(DISTINCT msa) FROM loan_snapshots WHERE msa <> '00000'").fetchone()[0]
    print(
        f"  HMDA bands for {total - len(unmatched)} of {total} fixture metros; none for {[r[0] for r in unmatched]}"
    )


def build_serving(con: duckdb.DuckDBPyConnection) -> None:
    live = f"DATE '{DATA_END}'"
    con.execute(
        f"CREATE TABLE served AS SELECT CAST(col0 AS DATE) AS release_month FROM (VALUES {served_values()})"
    )

    con.execute(f"""
        CREATE TABLE s_listed_loans AS
        SELECT s.*, f.r1_30dpd, f.r2_60dpd, f.r3_late_12m, f.r4_forbearance_6m, f.payment_trouble,
               f.tier, f.tier_reason,
               sc.pd_calibrated, sc.top_drivers,
               CASE WHEN s.release_month = {live} THEN NULL ELSE o.default_next_12m END AS default_next_12m,
               o.outcome, o.outcome_status
        FROM watchlist w
        JOIN loan_snapshots s USING (loan_id, release_month)
        JOIN loan_flags f USING (loan_id, release_month)
        JOIN loan_outcomes o USING (loan_id, release_month)
        LEFT JOIN loan_scores sc USING (loan_id, release_month)
        WHERE w.release_month IN (SELECT release_month FROM served)
    """)
    con.execute("""
        CREATE TABLE s_loan_history AS
        WITH first_listed AS (SELECT loan_id, min(release_month) AS first_release FROM s_listed_loans GROUP BY 1)
        SELECT h.loan_id, h.month, h.dq AS months_delinquent, h.forb AS in_forbearance,
               coalesce(h.mod_flag, false) AS modified, h.current_upb, h.current_interest_rate
        FROM hist2 h JOIN first_listed f USING (loan_id)
        WHERE h.month > f.first_release - INTERVAL 36 MONTH
    """)
    con.execute(f"""
        CREATE TABLE s_portfolio_summary AS
        SELECT s.release_month,
               CAST(left(s.acquisition_quarter, 4) AS BIGINT) AS acquisition_year,
               s.property_state, s.msa,
               count(*) AS active_loans,
               sum(coalesce(s.current_upb, 0)) AS total_upb,
               count(w.loan_id) AS trouble_loans,
               [count(*) FILTER (WHERE f.tier = 1), count(*) FILTER (WHERE f.tier = 2),
                count(*) FILTER (WHERE f.tier = 3), count(*) FILTER (WHERE f.tier = 4)] AS loans_by_tier,
               CASE WHEN s.release_month = {live} THEN NULL
                    ELSE count(*) FILTER (WHERE o.default_next_12m) END AS defaults_next_12m,
               CASE WHEN s.release_month = {live} THEN NULL
                    ELSE count(*) FILTER (WHERE o.default_next_12m) / count(*) END AS default_rate,
               min(o.outcome_status) AS outcome_status,
               quantile_cont(sc.pd_calibrated, 0.5) AS pd_p50,
               quantile_cont(sc.pd_calibrated, 0.9) AS pd_p90,
               quantile_cont(sc.pd_calibrated, 0.99) AS pd_p99
        FROM loan_snapshots s
        JOIN loan_flags f USING (loan_id, release_month)
        JOIN loan_outcomes o USING (loan_id, release_month)
        LEFT JOIN loan_scores sc USING (loan_id, release_month)
        LEFT JOIN watchlist w USING (loan_id, release_month)
        WHERE s.release_month IN (SELECT release_month FROM served)
        GROUP BY 1, 2, 3, 4
    """)

    # fairness_report. HMDA year: the latest published at the release (year N is out by spring N+1).
    # Scope list: every payment-trouble loan; queue: the first 50 of each tier (before any review).
    con.execute("""
        CREATE TABLE s_fairness_report AS
        WITH base AS (
            SELECT s.release_month, s.property_state, s.msa, year(s.release_month) - 1 AS hmda_year,
                   b.minority_band, b.age62_band,
                   w.loan_id IS NOT NULL AS in_list, coalesce(w.rank_in_tier <= 50, false) AS in_queue,
                   w.pd_calibrated, o.default_next_12m, o.outcome_status
            FROM loan_snapshots s
            JOIN loan_outcomes o USING (loan_id, release_month)
            LEFT JOIN watchlist w USING (loan_id, release_month)
            LEFT JOIN hmda_bands b ON b.msa = s.msa AND b.hmda_year = year(s.release_month) - 1
            WHERE s.release_month IN (SELECT release_month FROM served)
        ),
        grouped AS (
            SELECT * EXCLUDE (hmda_year), 'state' AS group_type, property_state AS group_value,
                   NULL::BIGINT AS hmda_year FROM base
            UNION ALL
            SELECT * EXCLUDE (hmda_year), 'hmda_minority', minority_band, hmda_year FROM base
            WHERE minority_band IS NOT NULL
            UNION ALL
            SELECT * EXCLUDE (hmda_year), 'hmda_age62', age62_band, hmda_year FROM base
            WHERE age62_band IS NOT NULL
        ),
        scoped AS (
            SELECT *, 'list' AS scope, in_list AS flagged FROM grouped
            UNION ALL
            SELECT *, 'queue', in_queue FROM grouped
        )
        SELECT release_month, scope, group_type, group_value, any_value(hmda_year) AS hmda_year,
               count(*) AS active_loans,
               count(*) FILTER (WHERE flagged) AS flagged_loans,
               count(*) FILTER (WHERE flagged) / count(*) AS flag_rate,
               CASE WHEN min(outcome_status) = 'complete' THEN
                   count(*) FILTER (WHERE flagged AND default_next_12m)
                   / nullif(count(*) FILTER (WHERE flagged), 0) END AS precision,
               CASE WHEN min(outcome_status) = 'complete' THEN
                   count(*) FILTER (WHERE flagged AND default_next_12m)
                   / nullif(count(*) FILTER (WHERE default_next_12m), 0) END AS recall,
               avg(pd_calibrated) FILTER (WHERE flagged) AS mean_pd,
               CASE WHEN min(outcome_status) = 'complete' THEN
                   avg(default_next_12m::INT) FILTER (WHERE flagged) END AS actual_rate,
               min(outcome_status) AS outcome_status
        FROM scoped
        GROUP BY release_month, scope, group_type, group_value
    """)

    # model_registry: one placeholder row per served release.
    rows = []
    for r in SERVED:
        holdout = parse_release(r)
        for _ in range(5):  # the latest release with complete outcomes, minus one
            holdout = parse_release(previous_release(format_release(holdout)))
        train = []
        t = holdout
        for _ in range(8):
            t = parse_release(previous_release(format_release(t)))
            train.append(t)
        rows.append((r, sorted(train), holdout))
    con.execute("""
        CREATE TABLE s_model_registry (
            model_version VARCHAR, trained_at TIMESTAMPTZ, train_releases DATE[], holdout_release DATE
        )
    """)
    for r, train, holdout in rows:
        con.execute(
            "INSERT INTO s_model_registry VALUES (?, ?, ?, ?)",
            [f"{r}_r1", datetime(*parse_release(r).timetuple()[:3], tzinfo=UTC), train, holdout],
        )

    con.execute(f"""
        CREATE TABLE s_loan_index AS
        WITH qe AS (
            SELECT loan_id, month FROM hist2
            WHERE month(month) IN (3, 6, 9, 12) AND zb_code IS NULL AND NOT is_default
        ),
        last_row AS (SELECT * FROM hist2 QUALIFY row_number() OVER (PARTITION BY loan_id ORDER BY month DESC) = 1),
        spell AS (
            SELECT loan_id, max(month) FILTER (WHERE NOT is_default) AS last_ok FROM hist2 GROUP BY 1
        )
        SELECT l.loan_id, l.acquisition_quarter,
               (SELECT min(month) FROM qe WHERE qe.loan_id = l.loan_id) AS first_release,
               (SELECT max(month) FROM qe WHERE qe.loan_id = l.loan_id) AS last_release,
               CASE WHEN l.zb_code IN {sql_list(DEFAULT_CODES)} OR (l.zb_code IS NULL AND l.is_default) THEN 'defaulted'
                    WHEN l.zb_code = '{PREPAID_CODE}' THEN 'prepaid'
                    WHEN l.zb_code IS NOT NULL THEN 'other_exit'
                    ELSE 'active' END AS final_outcome,
               CASE WHEN l.zb_code IS NOT NULL THEN coalesce(l.zb_date, l.month)
                    WHEN l.is_default THEN
                        (SELECT min(h.month) FROM hist2 h
                          WHERE h.loan_id = l.loan_id AND h.is_default AND h.month > coalesce(sp.last_ok, DATE '1900-01-01'))
               END AS outcome_month
        FROM last_row l JOIN spell sp USING (loan_id)
        WHERE EXISTS (SELECT 1 FROM qe WHERE qe.loan_id = l.loan_id)
    """)


def served_values() -> str:
    return ", ".join(f"('{parse_release(r)}')" for r in SERVED)


def model_registry_select() -> str:
    """Placeholder metrics: the fixture has no fitted model (see the module docstring)."""
    return (
        """
        SELECT model_version, trained_at, train_releases, holdout_release,
               400000 AS train_rows, 150000 AS train_loans, 0.1 AS c_value,
               ['"""
        + "', '".join(COEFFICIENTS)
        + f"""'] AS feature_list,
               {CALIB_A} AS calib_a, {CALIB_B} AS calib_b,
               3000 AS holdout_top_defaults_model, 2900 AS holdout_top_defaults_current,
               0.30 AS holdout_pr_auc,
               0.080 AS calib_mean_pred_raw, 0.070 AS calib_mean_pred, 0.070 AS calib_actual,
               [180, 90, 60, 50] AS order_defaults_model, [190, 70, 45, 35] AS order_defaults_rule,
               true AS promoted, 'promoted' AS decision,
               'Fixture placeholder: not a real champion check' AS decision_reason,
               's3://loansight-fixture/models/' || model_version || '/' AS artifact_path,
               'fixture' AS code_commit
        FROM s_model_registry
    """
    )


def write_file(con: duckdb.DuckDBPyConnection) -> None:
    sources = {
        "watchlist": "SELECT * FROM watchlist WHERE release_month IN (SELECT release_month FROM served)",
        "list_movement": "SELECT * FROM list_movement WHERE release_month IN (SELECT release_month FROM served)",
        "loan_flags": "SELECT * FROM loan_flags WHERE payment_trouble"
        " AND release_month IN (SELECT release_month FROM served)",
        "fairness_report": "SELECT * FROM s_fairness_report",
        "model_registry": model_registry_select(),
        "listed_loans": "SELECT * FROM s_listed_loans",
        "loan_history": "SELECT * FROM s_loan_history",
        "portfolio_summary": "SELECT * FROM s_portfolio_summary",
        "code_labels": "SELECT * FROM code_labels_src",
        "loan_index": "SELECT * FROM s_loan_index",
    }
    labels = [(f, c, lab) for f, codes in CODE_LABELS.items() for c, lab in codes.items()]
    con.execute("CREATE TABLE code_labels_src (field VARCHAR, code VARCHAR, label VARCHAR)")
    con.executemany("INSERT INTO code_labels_src VALUES (?, ?, ?)", labels)

    OUT_DB.unlink(missing_ok=True)
    con.execute(f"ATTACH '{OUT_DB}' AS out")
    for name, table in SERVING_TABLES.items():
        con.execute(
            table.duckdb_ddl().replace(f'CREATE TABLE "{name}"', f'CREATE TABLE out.main."{name}"', 1)
        )
        cols = ", ".join(f'"{c}"' for c in table.names)
        con.execute(
            f'INSERT INTO out.main."{name}" ({cols}) SELECT {cols} FROM ({sources[name]}) ORDER BY ALL'
        )
    con.execute("DETACH out")


def write_pointer() -> ServingPointer:
    data = OUT_DB.read_bytes()
    con = duckdb.connect(str(OUT_DB), read_only=True)
    model_version = con.execute(
        "SELECT model_version FROM model_registry WHERE promoted ORDER BY holdout_release DESC LIMIT 1"
    ).fetchone()[0]
    con.close()
    pointer = ServingPointer(
        live_release=LIVE,
        served_releases=SERVED,
        path=OUT_DB.name,  # relative to tests/fixtures/, the folder that holds serving/
        sha256=hashlib.sha256(data).hexdigest(),
        size_bytes=len(data),
        model_version=model_version,
        built_at=datetime.now(UTC).replace(microsecond=0),
    )
    OUT_POINTER.parent.mkdir(exist_ok=True)
    OUT_POINTER.write_text(pointer.model_dump_json(indent=2) + "\n")
    return pointer


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--sample-dir", type=Path, default=HERE / "inputs")
    parser.add_argument(
        "--hmda-dir",
        type=Path,
        help="gold/hmda_context export, hmda_year={y}/ partitions (default: SAMPLE_DIR/hmda_context)",
    )
    args = parser.parse_args()
    hmda_dir = args.hmda_dir or args.sample_dir / "hmda_context"
    files = sorted(args.sample_dir.glob("20[0-9][0-9]Q[1-4]_sample.parquet"))
    if not files:
        print(
            f"no *_sample.parquet files in {args.sample_dir}; run `make fixture` or pass --sample-dir",
            file=sys.stderr,
        )
        return 2
    glob = str(args.sample_dir / "20[0-9][0-9]Q[1-4]_sample.parquet")

    con = duckdb.connect()
    con.execute("SET preserve_insertion_order = false")
    print(f"reading {len(files)} quarters from {args.sample_dir}")
    select_loans(con, glob)
    load_history(con, glob)
    build_gold(con)
    metro_crosswalk(con, glob)
    load_hmda(con, hmda_dir)
    build_serving(con)
    write_file(con)
    con.close()

    check = duckdb.connect(str(OUT_DB), read_only=True)
    problems = check_duckdb(check)
    counts = {t: check.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0] for t in SERVING_TABLES}
    check.close()
    pointer = write_pointer()
    for t, n in counts.items():
        print(f"  {t:<18} {n:>7,} rows")
    print(f"{OUT_DB.name}: {pointer.size_bytes / 1e6:.2f} MB; releases {', '.join(SERVED)}")
    if problems:
        print("contract check failed:\n  " + "\n  ".join(problems), file=sys.stderr)
        return 1
    if pointer.size_bytes > MAX_BYTES:
        print(f"fixture is over {MAX_BYTES / 1e6:.0f} MB; lower N_TROUBLE / N_CLEAN", file=sys.stderr)
        return 1
    print("contract check passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
