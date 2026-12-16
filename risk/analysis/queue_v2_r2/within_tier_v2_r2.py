"""Within-tier test, round 2, rerun against the r2 rule order (20% sample).

A copy of risk/analysis/within_tier_v2_dry_run.py from the issue #22 branch (dany/22-design-check),
with two changes: the baseline order is read from loansight_risk.rules (r2-2026-12-11; ORDER=r1
gives the #20 order as before), and every R9 loan's score is saved to $LOANSIGHT_SCORES for the
queue-sized cuts (analyst_cuts.py, tier_summary.py). The models are unchanged. Original notes:


Round 1 (within_tier_dry_run.py) found that `L_trouble` (the spec's inputs, trained only on
payment-trouble loans) beat the issue #20 tier order at the top 10% of tier 2 (11 of 14 releases)
and tier 4 (14 of 14). This round tests `L_trouble_v2`, the same model with six changes, against
the #20 order and against `L_trouble` rerun under the same rules:

1. Bands in place of straight-line counts: late months in the last 12 (0, 1, 2, 3, 4+) and last 6
   (0, 1, 2, 3+); months since the last late payment (0, 1-3, 4-6, 7-12, 13-35, none in 36).
2. The tier as an input (one-hot), plus tier-1 terms for forbearance now and credit score, so those
   two can carry a different weight in tier 1.
3. More from field 40: consecutive months late now, worst delinquency in the last 12 months (capped
   at 6), and cures in the last 36 months (a current month right after a late one).
4. Months in forbearance (field 102 = F) in the last 12 months.
5. LTV today from scheduled payments: original LTV times the scheduled balance share for a
   fixed-rate loan at its age (fields 20, 8, 13, 16). No house prices.
6. Servicer in the release month (field 6), one-hot, using only servicers seen in training.

Fixed before the run (pass/fail):
- Judged tiers: 1, 2 and 4. A model passes a tier if its top 10% of the tier holds MORE defaults
  than the #20 order's top 10% in at least 10 of the 14 releases (March 2022 to June 2025).
- `L_trouble_v2` replaces `L_trouble` if it passes every judged tier `L_trouble` passes AND its
  total defaults in the top 10% of tiers 1, 2 and 4, summed over the 14 releases, are higher.
- Reported, not judged: the top 25% of each tier, tier 3, and the whole list in tier order with the
  model ordering inside each tier against the #20 order at the top 5%, 10% and 25%.
- Tier 1 only: `O_all` (origination inputs only, trained on every eligible loan, 1-in-8 loan
  sample; round 1's best in tier 1) runs as a reference. Tier 1 uses `O_all` in place of the winning
  `L_trouble` model only if `O_all`'s top 10% of tier 1 holds MORE defaults than that model's in at
  least 10 of the 14 releases.
- Whichever model wins goes to the full-data run (#23); this sample does not adopt it.

Both models: trained on every payment-trouble (R9) loan-release in the 8 releases before the
held-out release H = R - 12 months (docs/model.md 7.2); C in {0.01, 0.1, 1.0} chosen by PR-AUC on
H's tier 1, 2 and 4 loans; champion check (rule 1) on defaults in the top 10% of tiers 1, 2 and 4
on H. `O_all` uses the same C choice and champion check. Round 1 used tiers 2 and 4 for these,
so `L_trouble`'s numbers can differ a little from it.

    python risk/analysis/within_tier_v2_dry_run.py | tee risk/analysis/within_tier_v2_dry_run_results.txt

Writes per-release rows to risk/analysis/within_tier_v2_dry_run.csv as it goes.
"""

# The SQL is built from integer release months and fixed strings only.
# ruff: noqa: S608

import os
import sys
import time

import duckdb
import numpy as np
import pandas as pd
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

DATA = os.path.expanduser(os.environ.get("LOANSIGHT_DATA", "~/fannie_raw"))
HERE = os.path.dirname(os.path.abspath(__file__))
SCORES_PATH = os.path.expanduser(
    os.environ.get("LOANSIGHT_SCORES", "~/fannie_raw/analysis/scores_v2_r2_2026-12-11.parquet")
)
ORDER = os.environ.get("ORDER", "r2")  # r1: the #20 order in pandas, as in round 2; r2: rules.py
CSV = os.path.join(HERE, f"within_tier_v2_{ORDER}.csv")
DATA_END = 2026 * 12 + 6

CHECK = [y * 12 + mo for y in range(2022, 2026) for mo in (3, 6, 9, 12) if y * 12 + mo <= 2025 * 12 + 6]
FIRST = 2019 * 12 + 3
ALL = [s for s in range(FIRST, max(CHECK) + 1) if (s - 1) % 12 + 1 in (3, 6, 9, 12)]
NEED, CS = 10, (0.01, 0.1, 1.0)
JUDGED_TIERS, FRACS, LIST_FRACS = (1, 2, 4), (0.10, 0.25), (0.05, 0.10, 0.25)

NUM_O = [
    "min_score",
    "has_cob",
    "n_borrowers",
    "dti",
    "ltv",
    "cltv",
    "orig_rate",
    "log_upb",
    "term",
    "mi_pct",
    "high_balance",
]
NUM_B = [
    "dq1",
    "dq2",
    "forb_now",
    "forb_6m",
    "ever_forb",
    "months_since_forb",
    "modified",
    "age",
    "rate_change",
    "late_6m",
    "late_12m",
    "ever_late",
    "months_since_late",
]
CATS = ["purpose", "occ", "ptype", "channel", "fthb", "special", "state"]
# v2: the three counts become bands; new numeric inputs; servicer as one more category.
BANDED = ["late_6m", "late_12m", "months_since_late"]
NEW_NUM = ["consec_late", "worst_dq_12m", "cures_36m", "forb_months_12m", "ltv_now", "t1_forb", "t1_score"]
NUM_V2 = [c for c in NUM_O + NUM_B if c not in BANDED] + NEW_NUM
CATS_V2 = [*CATS, "svc"]
R9_SQL = "(coalesce(dq_now, 0) >= 1 OR coalesce(late_12m, 0) >= 1 OR forb_now = 1 OR forb_6m = 1)"

assert len(CHECK) == 14
assert max(CHECK) + 12 <= DATA_END
CHECK = CHECK[: int(os.environ.get("N_RELEASES", len(CHECK)))]
ALL = [s for s in ALL if s <= max(CHECK)]

con = duckdb.connect()
con.execute("SET memory_limit='24GB'")
con.execute("SET enable_progress_bar=false")
pd.set_option("display.width", 220)
pd.set_option("display.max_columns", 40)
t0 = time.time()


def label(s: int) -> str:
    return f"{(s - 1) // 12}-{(s - 1) % 12 + 1:02d}"


def log(msg: str) -> None:
    print(f"[{time.time() - t0:5.0f}s] {msg}", flush=True)


def features_sql(s: int) -> str:
    """Round 1's features plus the v2 payment-history inputs and the servicer in month s."""
    return f"""
    WITH h AS (SELECT *, lag(dq) OVER (PARTITION BY loan_id ORDER BY t) AS prev_dq
               FROM m WHERE t BETWEEN {s} - 36 AND {s} + 12),
    now AS (SELECT loan_id, coalesce(dq, 0) AS dq_now, (bap = 'F')::INT AS forb_now,
                   (coalesce(modflag, '') = 'Y')::INT AS modified, age, cur_rate, svc
            FROM h WHERE t = {s} AND coalesce(zb, '') = ''
              AND NOT (coalesce(dq, 0) >= 3 AND coalesce(bap, '') <> 'F')),
    past AS (SELECT loan_id,
      sum((t > {s} - 6 AND dq >= 1)::INT) AS late_6m,
      sum((t > {s} - 12 AND dq >= 1)::INT) AS late_12m,
      max(CASE WHEN dq >= 1 THEN t END) AS last_late_t,
      max(CASE WHEN bap = 'F' THEN t END) AS last_forb_t,
      max(CASE WHEN coalesce(dq, 0) = 0 THEN t END) AS last_current_t,
      least(coalesce(max(CASE WHEN t > {s} - 12 THEN dq END), 0), 6) AS worst_dq_12m,
      sum((coalesce(dq, 0) = 0 AND prev_dq >= 1)::INT) AS cures_36m,
      sum((t > {s} - 12 AND bap = 'F')::INT) AS forb_months_12m
      FROM h WHERE t <= {s} GROUP BY loan_id),
    fut AS (SELECT loan_id, bool_or((dq >= 3 AND coalesce(bap, '') <> 'F')
                                    OR zb IN ('02', '03', '09', '15')) AS y
            FROM h WHERE t > {s} GROUP BY loan_id)
    SELECT {s} AS s, now.loan_id, coalesce(fut.y, false)::INT AS y,
      now.dq_now, coalesce(now.forb_now, 0) AS forb_now, now.modified, now.age, now.cur_rate, now.svc,
      past.late_6m, past.late_12m,
      (past.last_late_t IS NOT NULL)::INT AS ever_late,
      least(coalesce({s} - past.last_late_t, 36), 36) AS months_since_late,
      (past.last_forb_t IS NOT NULL)::INT AS ever_forb,
      least(coalesce({s} - past.last_forb_t, 36), 36) AS months_since_forb,
      coalesce(past.last_forb_t > {s} - 6, false)::INT AS forb_6m,
      CASE WHEN now.dq_now >= 1 THEN least(coalesce({s} - past.last_current_t, 36), 36) ELSE 0 END
        AS consec_late,
      past.worst_dq_12m, past.cures_36m, past.forb_months_12m
    FROM now JOIN past USING (loan_id) LEFT JOIN fut USING (loan_id)"""


# ---------------------------------------------------------------- build the snapshots
SRC = f"read_parquet('{DATA}/*_sample.parquet')"
con.execute(f"""CREATE TABLE svc_map AS
  SELECT name, (row_number() OVER (ORDER BY name))::SMALLINT AS id
  FROM (SELECT DISTINCT f6 AS name FROM {SRC} WHERE coalesce(trim(f6), '') <> '')""")
con.execute(f"""CREATE TABLE m AS SELECT p.f2 AS loan_id,
  try_cast(substr(p.f3, 3, 4) AS INT) * 12 + try_cast(substr(p.f3, 1, 2) AS INT) AS t,
  try_cast(p.f40 AS INT) AS dq, p.f102 AS bap, p.f44 AS zb, p.f42 AS modflag,
  try_cast(p.f16 AS INT) AS age, try_cast(p.f9 AS DOUBLE) AS cur_rate, sv.id AS svc
  FROM {SRC} p LEFT JOIN svc_map sv ON p.f6 = sv.name""")
last_t = con.execute("SELECT max(t) FROM m").fetchone()[0]
assert last_t >= DATA_END, f"samples end at {label(last_t)}, need {label(DATA_END)}"
n_svc = con.execute("SELECT count(*) FROM svc_map").fetchone()[0]
con.execute(f"""CREATE TABLE orig AS SELECT f2 AS loan_id,
  least(try_cast(f24 AS INT), coalesce(try_cast(f25 AS INT), 9999)) AS min_score,
  (coalesce(trim(f25), '') <> '')::INT AS has_cob, try_cast(f22 AS DOUBLE) AS n_borrowers,
  try_cast(f23 AS DOUBLE) AS dti, try_cast(f20 AS DOUBLE) AS ltv, try_cast(f21 AS DOUBLE) AS cltv,
  try_cast(f8 AS DOUBLE) AS orig_rate, ln(try_cast(f10 AS DOUBLE)) AS log_upb,
  try_cast(f13 AS DOUBLE) AS term,
  coalesce(try_cast(f34 AS DOUBLE), 0) AS mi_pct, (f87 = 'Y')::INT AS high_balance,
  f27 AS purpose, f30 AS occ, f28 AS ptype, f4 AS channel, f26 AS fthb, f79 AS special, f31 AS state,
  (('0x' || right(md5(f2), 2))::INT % 8 = 0) AS train_sample
  FROM {SRC}
  QUALIFY row_number() OVER (PARTITION BY f2 ORDER BY substr(f3, 3, 4) || substr(f3, 1, 2)) = 1""")
con.execute(f"CREATE TABLE feat AS {features_sql(ALL[0])}")
for s in ALL[1:]:
    con.execute(f"INSERT INTO feat {features_sql(s)}")
con.execute("CREATE OR REPLACE TABLE feat AS SELECT * FROM feat JOIN orig USING (loan_id)")
con.execute("DROP TABLE m")
log(f"snapshots for {len(ALL)} releases {label(ALL[0])} to {label(ALL[-1])}; {n_svc} servicers")

KEEP = list(
    dict.fromkeys(
        [
            "s",
            "loan_id",
            "y",
            "dq_now",
            "late_12m",
            "months_since_late",
            *NUM_O,
            *[c for c in NUM_B if c not in ("dq1", "dq2", "rate_change")],
            "cur_rate",
            "consec_late",
            "worst_dq_12m",
            "cures_36m",
            "forb_months_12m",
            *CATS_V2,
        ]
    )
)
COLS = ", ".join(KEEP)


def add_flags(d: pd.DataFrame) -> pd.DataFrame:
    """R9, the tier, and the #20 order keys."""
    dq = d.dq_now.fillna(0).astype(int)
    forb = (d.forb_now == 1) | (d.forb_6m == 1)
    late = d.late_12m.fillna(0) >= 1
    d["r9"] = (dq >= 1) | late | forb
    d["tier"] = np.select([dq >= 2, dq == 1, forb, late], [1, 2, 3, 4], 0)
    d["score_key"] = d.min_score.where(d.min_score < 9999).fillna(np.inf)
    d["fb_key"] = np.where(d.tier == 2, d.forb_now != 1, False)
    d["late_key"] = np.where(d.tier == 4, -d.late_12m.fillna(0), 0)
    return d


_cache: dict[int, pd.DataFrame] = {}


def release(s: int) -> pd.DataFrame:
    """Payment-trouble (R9) loans in release s, with tiers."""
    if s not in _cache:
        if len(_cache) >= 3:
            _cache.pop(min(_cache))
        d = con.execute(f"SELECT {COLS} FROM feat WHERE s = {s} AND {R9_SQL} ORDER BY loan_id").df()
        _cache[s] = add_rules_rank(add_flags(d), s)
    return _cache[s]


def one_hot(values: pd.Series, categories: list, prefix: str) -> pd.DataFrame:
    """One-hot with fixed categories; a value outside them is all zeros."""
    return pd.get_dummies(
        pd.Categorical(values.where(values.isin(categories)), categories=categories),
        prefix=prefix,
        dtype="float32",
    )


def base_frame(df: pd.DataFrame) -> pd.DataFrame:
    return df.assign(
        dq1=(df.dq_now == 1).astype(float),
        dq2=(df.dq_now == 2).astype(float),
        rate_change=df.cur_rate - df.orig_rate,
    )


def design_v1(df: pd.DataFrame, levels: dict) -> pd.DataFrame:
    """Round 1's inputs (docs/model.md 4.1-4.2)."""
    df = base_frame(df)
    x = df[NUM_O + NUM_B].astype("float32").reset_index(drop=True)
    return pd.concat([x, *[one_hot(df[c], levels[c], c) for c in CATS]], axis=1)


def design_o(df: pd.DataFrame, levels: dict) -> pd.DataFrame:
    """Origination inputs only (docs/model.md 4.1), round 1's `O_all`."""
    x = df[NUM_O].astype("float32").reset_index(drop=True)
    return pd.concat([x, *[one_hot(df[c], levels[c], c) for c in CATS]], axis=1)


def ltv_now(df: pd.DataFrame) -> pd.Series:
    """Original LTV times the scheduled balance share of a fixed-rate loan at its age."""
    r = df.orig_rate / 1200
    n = df.term
    a = df.age.clip(lower=0).where(df.age <= n, n)
    grow_n, grow_a = (1 + r) ** n, (1 + r) ** a
    share = np.where(r > 0, (grow_n - grow_a) / (grow_n - 1), 1 - a / n)
    return df.ltv * share


def design_v2(df: pd.DataFrame, levels: dict) -> pd.DataFrame:
    """Round 1's inputs with the six v2 changes (module docstring)."""
    df = base_frame(df)
    tier1 = (df.tier == 1).astype(float)
    score = df.min_score.where(df.min_score < 9999)
    df = df.assign(
        ltv_now=ltv_now(df), t1_forb=tier1 * df.forb_now, t1_score=tier1 * ((score - 700) / 100).fillna(0)
    )
    x = df[NUM_V2].astype("float32").reset_index(drop=True)
    bands = [
        one_hot(
            pd.cut(df.late_12m.fillna(0), [-1, 0, 1, 2, 3, 99], labels=["0", "1", "2", "3", "4+"]).astype(
                str
            ),
            ["0", "1", "2", "3", "4+"],
            "late12",
        ),
        one_hot(
            pd.cut(df.late_6m.fillna(0), [-1, 0, 1, 2, 99], labels=["0", "1", "2", "3+"]).astype(str),
            ["0", "1", "2", "3+"],
            "late6",
        ),
        one_hot(
            pd.cut(
                df.months_since_late,
                [-1, 0, 3, 6, 12, 35, 36],
                labels=["0", "1-3", "4-6", "7-12", "13-35", "none"],
            ).astype(str),
            ["0", "1-3", "4-6", "7-12", "13-35", "none"],
            "since_late",
        ),
        one_hot(df.tier, [1, 2, 3, 4], "tier"),
    ]
    return pd.concat([x, *bands, *[one_hot(df[c], levels[c], c) for c in CATS_V2]], axis=1)


def score(model: dict, d: pd.DataFrame) -> np.ndarray:
    return model["pipe"].predict_proba(model["design"](d, model["levels"]))[:, 1]


PLANNED = (
    ["tier", "fb_key", "late_key", "months_since_late", "score_key"]
    if ORDER == "r1"
    else ["tier", "rules_rank"]
)


def add_rules_rank(d: pd.DataFrame, s: int) -> pd.DataFrame:
    """Rank in the payment-trouble list from loansight_risk.rules (r2), with a check that its tiers match."""
    from loansight_risk import rules

    snap = pd.DataFrame(
        {
            "loan_id": d.loan_id.astype(str),
            "release_month": s,
            "months_delinquent_now": d.dq_now.fillna(0).astype(int),
            "late_months_12m": d.late_12m.fillna(0).astype(int),
            "months_since_last_late": d.months_since_late.astype(int),
            "in_forbearance_now": d.forb_now == 1,
            "forbearance_6m": d.forb_6m == 1,
            "credit_score": d.min_score.where(d.min_score < 9999),
        }
    )
    r = rules.trouble_ranks(snap).set_index("loan_id")
    ids = d.loan_id.astype(str)
    assert len(r) == len(d), "rules.py and the script disagree on who is in R9"
    assert (r.loc[ids, "tier"].to_numpy() == d.tier.to_numpy()).all(), "tiers differ from rules.py"
    d["rules_rank"] = r.loc[ids, "rank"].to_numpy()
    return d


def top_defaults(d: pd.DataFrame, k: int, by: list[str], ascending: list[bool]) -> int:
    return int(d.sort_values([*by, "loan_id"], ascending=[*ascending, True], kind="stable").head(k).y.sum())


def tier_compare(d: pd.DataFrame, p: np.ndarray) -> dict:
    """Defaults in the top X% of each tier: #20 order against the model, plus the whole-list hybrid."""
    d = d.assign(p=p)
    out: dict = {}
    for tier in (1, 2, 3, 4):
        t = d[d.tier == tier]
        out[f"t{tier}_loans"], out[f"t{tier}_defaults"] = len(t), int(t.y.sum())
        for f in FRACS:
            k = round(f * len(t))
            tag = f"t{tier}_{round(100 * f)}"
            out[f"{tag}_k"] = k
            out[f"{tag}_planned"] = top_defaults(t, k, PLANNED, [True] * len(PLANNED))
            out[f"{tag}_model"] = top_defaults(t, k, ["p"], [False])
    for f in LIST_FRACS:
        k = round(f * len(d))
        tag = f"list_{round(100 * f)}"
        out[f"{tag}_planned"] = top_defaults(d, k, PLANNED, [True] * len(PLANNED))
        out[f"{tag}_hybrid"] = top_defaults(d, k, ["tier", "p"], [True, False])
    return out


def job_defaults(d: pd.DataFrame, p: np.ndarray) -> int:
    """C choice and champion check: defaults in the model's top 10% of each judged tier, summed."""
    d = d.assign(p=p)
    return sum(
        top_defaults(d[d.tier == t], round(0.10 * (d.tier == t).sum()), ["p"], [False]) for t in JUDGED_TIERS
    )


# ---------------------------------------------------------------- training rows
train_r9 = add_flags(con.execute(f"SELECT {COLS} FROM feat WHERE {R9_SQL} ORDER BY s, loan_id").df())
train_all = add_flags(con.execute(f"SELECT {COLS} FROM feat WHERE train_sample ORDER BY s, loan_id").df())
log(f"training rows: {len(train_r9):,} R9 loan-releases; {len(train_all):,} in the 1-in-8 sample")

# name -> (design function, categorical inputs, training rows)
VARIANTS = {
    "L_trouble": (design_v1, CATS, train_r9),
    "L_trouble_v2": (design_v2, CATS_V2, train_r9),
    "O_all": (design_o, CATS, train_all),
}


def refit_for(r: int, design, cats: list[str], rows: pd.DataFrame) -> dict:
    h = r - 12
    train_rel = [s for s in ALL if s < h][-8:]
    assert len(train_rel) == 8
    tr = rows[rows.s.isin(train_rel)]
    held = release(h)
    held = held[held.tier.isin(JUDGED_TIERS)]
    levels = {c: sorted(tr[c].dropna().unique()) for c in cats}
    xtr, xh = design(tr, levels), design(held, levels)
    best = None
    for c in CS:
        pipe = make_pipeline(
            SimpleImputer(strategy="median"), StandardScaler(), LogisticRegression(C=c, max_iter=3000)
        ).fit(xtr, tr.y)
        ap = average_precision_score(held.y, pipe.predict_proba(xh)[:, 1])
        if best is None or ap > best[0]:
            best = (ap, c, pipe)
    return {
        "pipe": best[2],
        "levels": levels,
        "design": design,
        "C": best[1],
        "held_out": label(h),
        "n_inputs": xtr.shape[1],
    }


rows: list[dict] = []
current: dict[str, dict] = {}
SCORES: list = []
for r in CHECK:
    held, d = release(r - 12), release(r)
    for name, (design, cats, train_rows) in VARIANTS.items():
        refit = refit_for(r, design, cats, train_rows)
        refit_h = job_defaults(held, score(refit, held))
        current_h = job_defaults(held, score(current[name], held)) if name in current else None
        promoted = current_h is None or refit_h >= current_h
        if promoted:
            current[name] = refit
        p_now = score(current[name], d)
        res = tier_compare(d, p_now)
        SCORES.append(
            pd.DataFrame(
                {
                    "s": r,
                    "loan_id": d.loan_id.astype(str).to_numpy(),
                    "tier": d.tier.to_numpy(),
                    "y": d.y.to_numpy(),
                    "rules_rank": d.rules_rank.to_numpy(),
                    "variant": name,
                    "p": p_now,
                }
            )
        )
        pd.concat(SCORES).to_parquet(SCORES_PATH, index=False)
        rows.append(
            {
                "variant": name,
                "release": label(r),
                "C": refit["C"],
                "promoted": promoted,
                "model_in_use": f"{current[name]['held_out']} (C={current[name]['C']})",
                **res,
            }
        )
        pd.DataFrame(rows).to_csv(CSV, index=False)
        log(
            f"{label(r)} {name} ({refit['n_inputs']} inputs): top 10% tier 1 {res['t1_10_model']} vs "
            f"{res['t1_10_planned']} | tier 2 {res['t2_10_model']} vs {res['t2_10_planned']} | tier 4 "
            f"{res['t4_10_model']} vs {res['t4_10_planned']} | promoted={promoted}"
        )

# ---------------------------------------------------------------- report
res = pd.DataFrame(rows)
for tier in (1, 2, 3, 4):
    for f in FRACS:
        tag = f"t{tier}_{round(100 * f)}"
        wide = res.pivot(index="release", columns="variant", values=f"{tag}_model")[list(VARIANTS)]
        base = res[res.variant == "L_trouble"].set_index("release")
        wide.insert(0, "order", base[f"{tag}_planned"])
        wide.insert(0, "list_size", base[f"{tag}_k"])
        judged = " (judged)" if tier in JUDGED_TIERS and f == 0.10 else ""
        print(f"\nTier {tier}, top {round(100 * f)}%{judged}: defaults caught")
        print(wide.reset_index().to_string(index=False))
        tot = wide[["order", *VARIANTS]].sum()
        wins = {v: int((wide[v] > wide["order"]).sum()) for v in VARIANTS}
        print("  total: " + ", ".join(f"{c} {int(n)}" for c, n in tot.items()))
        print("  model beats order in: " + ", ".join(f"{v} {n} of {len(wide)}" for v, n in wins.items()))

print(
    "\nWhole list, tier order then model inside each tier (hybrid) vs #20 order: defaults, 14 releases summed"
)
for f in LIST_FRACS:
    tag = f"list_{round(100 * f)}"
    sums = res.groupby("variant")[[f"{tag}_planned", f"{tag}_hybrid"]].sum().loc[list(VARIANTS)]
    print(
        f"  top {round(100 * f)}%: order {int(sums.iloc[0, 0])}; "
        + ", ".join(f"{v} {int(sums.loc[v].iloc[1])}" for v in VARIANTS)
    )

print("\nVerdict (fixed before the run)")
passed: dict[str, set] = {}
total: dict[str, int] = {}
for v in ("L_trouble", "L_trouble_v2"):
    sub = res[res.variant == v]
    passed[v] = set()
    for tier in JUDGED_TIERS:
        n = int((sub[f"t{tier}_10_model"] > sub[f"t{tier}_10_planned"]).sum())
        if n >= NEED:
            passed[v].add(tier)
        verdict = "passes" if n >= NEED else "fails"
        print(f"  tier {tier}, {v}: beats the order in {n} of {len(sub)} -> {verdict}")
    total[v] = int(sum(sub[f"t{tier}_10_model"].sum() for tier in JUDGED_TIERS))
order_total = int(sum(res[res.variant == "L_trouble"][f"t{t}_10_planned"].sum() for t in JUDGED_TIERS))
print(
    f"  top 10% of tiers 1, 2 and 4, 14 releases: order {order_total}, "
    + ", ".join(f"{v} {n}" for v, n in total.items())
)
replaces = passed["L_trouble"] <= passed["L_trouble_v2"] and total["L_trouble_v2"] > total["L_trouble"]
print(
    f"  L_trouble_v2 {'REPLACES' if replaces else 'does NOT replace'} L_trouble "
    f"(passes {sorted(passed['L_trouble_v2'])} vs {sorted(passed['L_trouble'])}; "
    f"{total['L_trouble_v2']} vs {total['L_trouble']} defaults)"
)
winner = "L_trouble_v2" if replaces else "L_trouble"
w = res[res.variant == winner].set_index("release").t1_10_model
o = res[res.variant == "O_all"].set_index("release").t1_10_model
n_o = int((o > w).sum())
print(
    f"  tier 1: O_all beats {winner} in {n_o} of {len(o)} ({int(o.sum())} vs {int(w.sum())} defaults) -> "
    f"tier 1 uses {'O_all' if n_o >= NEED else winner}"
)
log("done")
sys.exit(0)
