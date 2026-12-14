"""R2 (#21) check: walk-forward retraining on the 20% sample with the pipeline's own code.

Runs ``loansight_risk.retrain`` (``retrain``, ``score_trouble_loans``, ``order_sources``) release by
release, March 2022 to June 2025, exactly as the pipeline will, and compares each tier's first 50
(the sample's first 10) under the model in use and under the r2 rule order with the earlier test in
``queue_v2_r2/`` (``tier_summary.csv``, queue 50, all 14 releases).

The sample files hold raw Fannie Mae fields, so this script first builds gold-shaped
``loan_snapshots`` and ``loan_outcomes`` rows with the definitions of ``common/loansight_common``
(docs/data.md): windows t-35 .. t, ``cures_36m`` reaching t-36, the lower of the two credit scores.
Only payment-trouble rows are kept: ``retrain`` reads nothing else.

    risk/.venv/bin/python risk/analysis/retrain_walk_forward.py \
        | tee risk/analysis/retrain_walk_forward_results.txt

Writes, with no loan IDs: ``retrain_walk_forward.csv`` (one row per release and tier),
``retrain_walk_forward_registry.csv`` (the model_registry rows) and
``retrain_walk_forward_calibration.csv`` (calibration on each held-out release). The gold-shaped rows
and models stay outside Git, under ``$LOANSIGHT_WORK`` (default ``~/fannie_raw/analysis/r2_walk_forward``).
"""

# The SQL is built from integer release months and fixed strings only.
# ruff: noqa: S608

from __future__ import annotations

import os
import time
from datetime import UTC, datetime
from pathlib import Path

import duckdb
import pandas as pd

from loansight_risk import model as m
from loansight_risk import retrain as rt

DATA = Path(os.path.expanduser(os.environ.get("LOANSIGHT_DATA", "~/fannie_raw")))
WORK = Path(os.path.expanduser(os.environ.get("LOANSIGHT_WORK", "~/fannie_raw/analysis/r2_walk_forward")))
HERE = Path(__file__).resolve().parent
# Tiers that choose C and decide the champion check. Default: the package's (1, 2, 4). JUDGED_TIERS=1234
# runs the variant that counts tier 3 too, with its own output files (suffix _t1234) and model directory.
JUDGED = tuple(int(c) for c in os.environ.get("JUDGED_TIERS", "".join(map(str, m.JUDGED_TIERS))))
m.JUDGED_TIERS = JUDGED
SUFFIX = "" if JUDGED == (1, 2, 4) else "_t" + "".join(map(str, JUDGED))
QUEUE = 10  # the sample's first 10 stands in for the full data's first 50 (queue_v2_r2/README.md)
DATA_END = 2026 * 12 + 6
CHECK = [y * 12 + mo for y in range(2022, 2026) for mo in (3, 6, 9, 12) if y * 12 + mo <= 2025 * 12 + 6]
ALL = [s for s in range(2019 * 12 + 3, max(CHECK) + 1) if (s - 1) % 12 + 1 in (3, 6, 9, 12)]
CHECK = CHECK[: int(os.environ.get("N_RELEASES", len(CHECK)))]

t0 = time.time()


def label(s: int) -> str:
    return f"{(s - 1) // 12}-{(s - 1) % 12 + 1:02d}"


def log(msg: str) -> None:
    print(f"[{time.time() - t0:5.0f}s] {msg}", flush=True)


def gold_sql(s: int) -> str:
    """Payment-trouble loan_snapshots rows of release s with their loan_outcomes columns."""
    return f"""
    WITH h AS (SELECT *, lag(dq) OVER (PARTITION BY loan_id ORDER BY t) AS prev_dq
               FROM m WHERE t BETWEEN {s} - 36 AND {s} + 12),
    now AS (SELECT loan_id, coalesce(dq, 0) AS dq_now, coalesce(bap = 'F', false) AS forb_now,
                   coalesce(modflag = 'Y', false) AS modified, age, cur_rate, cur_upb, svc
            FROM h WHERE t = {s} AND coalesce(zb, '') = ''
              AND NOT (coalesce(dq, 0) >= 3 AND coalesce(bap, '') <> 'F')),
    past AS (SELECT loan_id,
      sum((t > {s} - 6 AND dq >= 1)::INT) AS late_6m,
      sum((t > {s} - 12 AND dq >= 1)::INT) AS late_12m,
      max(CASE WHEN dq >= 1 THEN t END) AS last_late_t,
      max(CASE WHEN bap = 'F' THEN t END) AS last_forb_t,
      max(CASE WHEN coalesce(dq, 0) = 0 THEN t END) AS last_current_t,
      least(coalesce(max(CASE WHEN t > {s} - 12 THEN coalesce(dq, 0) END), 0), 6) AS worst_dq_12m,
      sum((coalesce(dq, 0) = 0 AND prev_dq >= 1)::INT) AS cures_36m,
      sum((t > {s} - 12 AND bap = 'F')::INT) AS forb_months_12m
      FROM h WHERE t > {s} - 36 AND t <= {s} GROUP BY loan_id),
    fut AS (SELECT loan_id, bool_or((dq >= 3 AND coalesce(bap, '') <> 'F')
                                    OR zb IN ('02', '03', '09', '15')) AS y
            FROM h WHERE t > {s} GROUP BY loan_id)
    SELECT now.loan_id, make_date({(s - 1) // 12}, {(s - 1) % 12 + 1}, 1) AS release_month,
      o.credit_score, o.has_co_borrower, o.num_borrowers, o.orig_ltv, o.orig_cltv, o.dti,
      o.orig_interest_rate, o.orig_upb, o.orig_loan_term, o.loan_purpose, o.occupancy_status,
      o.property_type, o.first_time_homebuyer, o.channel, o.special_eligibility, o.mi_pct,
      o.high_balance, o.property_state,
      now.dq_now AS months_delinquent_now,
      past.late_6m AS late_months_6m, past.late_12m AS late_months_12m,
      past.last_late_t IS NOT NULL AS ever_late_3y,
      least(coalesce({s} - past.last_late_t, 36), 36) AS months_since_last_late,
      now.forb_now AS in_forbearance_now,
      coalesce(past.last_forb_t > {s} - 6, false) AS forbearance_6m,
      past.last_forb_t IS NOT NULL AS ever_forbearance_3y,
      least(coalesce({s} - past.last_forb_t, 36), 36) AS months_since_forbearance,
      now.modified, now.age AS loan_age, now.cur_rate AS current_interest_rate,
      round(now.cur_rate - o.orig_interest_rate, 3) AS rate_change, now.cur_upb AS current_upb,
      CASE WHEN now.dq_now >= 1 THEN least(coalesce({s} - past.last_current_t, 36), 36) ELSE 0 END
        AS consec_late,
      past.worst_dq_12m, past.cures_36m, past.forb_months_12m, now.svc AS servicer,
      coalesce(fut.y, false) AS default_next_12m, 'complete' AS outcome_status
    FROM now JOIN past USING (loan_id) JOIN orig o USING (loan_id) LEFT JOIN fut USING (loan_id)
    WHERE now.dq_now >= 1 OR past.late_12m >= 1 OR now.forb_now
       OR coalesce(past.last_forb_t > {s} - 6, false)"""


def build_gold(path: Path) -> None:
    con = duckdb.connect()
    con.execute("SET memory_limit='40GB'")
    con.execute("SET enable_progress_bar=false")
    src = f"read_parquet('{DATA}/*_sample.parquet')"
    con.execute(f"""CREATE TABLE m AS SELECT f2 AS loan_id,
      try_cast(substr(f3, 3, 4) AS INT) * 12 + try_cast(substr(f3, 1, 2) AS INT) AS t,
      try_cast(f40 AS INT) AS dq, f102 AS bap, f44 AS zb, f42 AS modflag, try_cast(f16 AS INT) AS age,
      try_cast(f9 AS DOUBLE) AS cur_rate, try_cast(f12 AS DOUBLE) AS cur_upb,
      nullif(trim(f6), '') AS svc
      FROM {src}""")
    last_t = con.execute("SELECT max(t) FROM m").fetchone()[0]
    assert last_t >= DATA_END, f"samples end at {label(last_t)}, need {label(DATA_END)}"
    con.execute(f"""CREATE TABLE orig AS SELECT f2 AS loan_id,
      least(try_cast(f24 AS INT), try_cast(f25 AS INT)) AS credit_score,
      coalesce(trim(f25), '') <> '' AS has_co_borrower, try_cast(f22 AS INT) AS num_borrowers,
      try_cast(f20 AS INT) AS orig_ltv, try_cast(f21 AS INT) AS orig_cltv, try_cast(f23 AS INT) AS dti,
      try_cast(f8 AS DOUBLE) AS orig_interest_rate, try_cast(f10 AS DOUBLE) AS orig_upb,
      try_cast(f13 AS INT) AS orig_loan_term, f27 AS loan_purpose, f30 AS occupancy_status,
      f28 AS property_type, nullif(trim(f26), '') AS first_time_homebuyer, f4 AS channel,
      nullif(trim(f79), '') AS special_eligibility, coalesce(try_cast(f34 AS DOUBLE), 0) AS mi_pct,
      coalesce(f87 = 'Y', false) AS high_balance, f31 AS property_state
      FROM {src}
      QUALIFY row_number() OVER (PARTITION BY f2 ORDER BY substr(f3, 3, 4) || substr(f3, 1, 2)) = 1""")
    con.execute(f"CREATE TABLE g AS {gold_sql(ALL[0])}")
    for s in ALL[1:]:
        con.execute(f"INSERT INTO g {gold_sql(s)}")
        log(f"gold rows for {label(s)}")
    path.parent.mkdir(parents=True, exist_ok=True)
    con.execute(f"COPY g TO '{path}' (FORMAT parquet)")
    n = con.execute("SELECT count(*) FROM g").fetchone()[0]
    log(f"wrote {n:,} payment-trouble loan-releases to {path}")


def main() -> None:
    log(f"judged tiers (C choice, champion check): {JUDGED}")
    gold = WORK / "trouble_gold.parquet"
    if not gold.exists():
        build_gold(gold)
    con = duckdb.connect()
    con.execute("SET enable_progress_bar=false")
    con.execute(
        "CREATE VIEW snapshots AS SELECT * EXCLUDE (default_next_12m, outcome_status) "
        f"FROM read_parquet('{gold}')"
    )
    con.execute(
        "CREATE VIEW outcomes AS SELECT loan_id, release_month, default_next_12m, outcome_status "
        f"FROM read_parquet('{gold}')"
    )

    current = None
    registry: list[dict] = []
    calib, tiers = [], []
    for s in CHECK:
        r = label(s)
        res = rt.retrain(
            r,
            "snapshots",
            "outcomes",
            current,
            registry=registry,
            con=con,
            queue_size=QUEUE,
            artifact_root=str(WORK / f"models{SUFFIX}"),
            code_commit=os.environ.get("CODE_COMMIT", ""),
            trained_at=datetime.now(UTC),
        )
        registry.append(res.registry_row)
        if res.promoted:
            res.refit.save(WORK / f"models{SUFFIX}" / res.refit.model_version)
        current = res.in_use
        row = res.registry_row
        calib.append(
            {
                "release": r,
                "holdout_release": rt.holdout_for(r),
                "model_version": row["model_version"],
                "c_value": row["c_value"],
                "holdout_rows": res.metrics["holdout_rows"],
                "holdout_pr_auc": row["holdout_pr_auc"],
                "mean_pred_raw": row["calib_mean_pred_raw"],
                "mean_pred_calibrated": row["calib_mean_pred"],
                "actual": row["calib_actual"],
                "brier_raw": res.metrics["brier_raw"],
                "brier_calibrated": res.metrics["brier_calibrated"],
                "calib_a": row["calib_a"],
                "calib_b": row["calib_b"],
            }
        )

        # Score release R with the model in use and compare each tier's first QUEUE.
        rows = rt.trouble_rows("snapshots", [r], outcomes="outcomes", con=con)
        scores = rt.score_trouble_loans(current, r, None, rows=rows)
        d = rows.merge(scores[["loan_id", "rank_in_tier", "pd_calibrated"]], on="loan_id")
        sources = rt.order_sources(registry, r)
        for t in (1, 2, 3, 4):
            x = d[d.tier == t]
            rule, model = int(x[x.rule_rank <= QUEUE].y.sum()), int(x[x.rank_in_tier <= QUEUE].y.sum())
            tiers.append(
                {
                    "release": r,
                    "tier": t,
                    "loans": len(x),
                    "defaults": int(x.y.sum()),
                    "rule_first": rule,
                    "model_first": model,
                    "order_source": sources[t],
                    "chosen_first": model if sources[t] == "model" else rule,
                    "check_model": row["order_defaults_model"][t - 1],
                    "check_rule": row["order_defaults_rule"][t - 1],
                }
            )
        log(
            f"{r}: {row['model_version']} C={row['c_value']} {row['decision']} "
            f"({row['holdout_top_defaults_model']} vs {row['holdout_top_defaults_current']}); in use "
            f"{current.model_version}; first {QUEUE} rule/model "
            + ", ".join(f"t{x['tier']} {x['rule_first']}/{x['model_first']}" for x in tiers[-4:])
            + "; order "
            + "".join(sources[t][0] for t in (1, 2, 3, 4))
        )

    reg = rt.registry_frame(registry).drop(columns=["artifact_path"])
    reg.to_csv(HERE / f"retrain_walk_forward{SUFFIX}_registry.csv", index=False)
    cal = pd.DataFrame(calib)
    cal.to_csv(HERE / f"retrain_walk_forward{SUFFIX}_calibration.csv", index=False)
    tr = pd.DataFrame(tiers)
    tr.to_csv(HERE / f"retrain_walk_forward{SUFFIX}.csv", index=False)

    pd.set_option("display.width", 200)
    print("\nCalibration on each held-out release (payment-trouble loans)")
    print(cal.drop(columns=["calib_a", "calib_b"]).round(4).to_string(index=False))

    print(
        f"\nEach tier's first {QUEUE} (full data: first 50), 14 releases summed: this run against queue_v2_r2"
    )
    ref = pd.read_csv(HERE / "queue_v2_r2" / "tier_summary.csv")
    ref = ref[
        (ref.queue_full_data == 50) & (ref.period == "All 14 releases") & ref.scope.str.startswith("Tier")
    ]
    ref = ref.assign(tier=ref.scope.str.slice(5, 6).astype(int)).set_index("tier")
    sums = tr.groupby("tier")[["rule_first", "model_first", "chosen_first"]].sum()
    ahead = tr.assign(a=tr.model_first > tr.rule_first).groupby("tier").a.sum()
    out = pd.DataFrame(
        {
            "rule": sums.rule_first,
            "rule_before": ref.rule_defaults,
            "model": sums.model_first,
            "model_before": ref.model_defaults,
            "model_ahead": ahead,
            "model_ahead_before": ref.model_ahead,
            "chosen_order": sums.chosen_first,
        }
    )
    print(out.to_string())
    print("\nOrder each tier used, by release (r = rule, m = model; from the order checks up to it)")
    piv = tr.pivot(index="release", columns="tier", values="order_source")
    print(piv.apply(lambda c: c.str[0]).to_string())
    log("done")


if __name__ == "__main__":
    main()
