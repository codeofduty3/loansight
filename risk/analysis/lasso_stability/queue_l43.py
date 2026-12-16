"""Walk-forward scoring of `L43`: `L_trouble_v2` cut to the 43 columns the lasso check kept (20% sample).

A copy of risk/analysis/queue_v2_r2/within_tier_v2_r2.py with one variant, `L43`: the same model
(L2 logistic regression, C in {0.01, 0.1, 1.0} by PR-AUC on the held-out release, champion check,
walk-forward retraining on the 8 releases before the held-out one), on the 43 columns kept in at least
80% of the lasso half-samples (lasso_columns.csv, freq_half >= 0.8). Everything else is unchanged.
`L_trouble_v2`'s scores are not refit: queue_l43_cuts.py reads them from the 2026-12-11 run.

Saves every R9 loan's `L43` score to $LOANSIGHT_SCORES_L43 (default
~/fannie_raw/analysis/scores_l43_2026-12-13.parquet; real loan IDs, kept out of Git).

    risk/.venv/bin/python risk/analysis/lasso_stability/queue_l43.py \
        > risk/analysis/lasso_stability/queue_l43_log.txt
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
    os.environ.get("LOANSIGHT_SCORES_L43", "~/fannie_raw/analysis/scores_l43_2026-12-13.parquet")
)
ORDER = os.environ.get("ORDER", "r2")  # r1: the #20 order in pandas, as in round 2; r2: rules.py
CSV = os.path.join(HERE, "queue_l43.csv")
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
log(f"training rows: {len(train_r9):,} R9 loan-releases")

# name -> (design function, categorical inputs, training rows)
L43_COLS = pd.read_csv(os.path.join(HERE, "lasso_columns.csv")).query("freq_half >= 0.8").column.tolist()
assert len(L43_COLS) == 43


def design_l43(df: pd.DataFrame, levels: dict) -> pd.DataFrame:
    """design_v2 cut to the 43 lasso columns. A servicer not seen in training has no column: 0."""
    x = design_v2(df, levels)
    missing = [c for c in L43_COLS if c not in x.columns and not c.startswith("svc_")]
    assert not missing, f"columns not in design_v2: {missing}"
    return x.reindex(columns=L43_COLS, fill_value=0.0)


VARIANTS = {"L43": (design_l43, CATS_V2, train_r9)}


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

log("done")
sys.exit(0)
