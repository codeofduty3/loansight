"""Lasso stability check on the 20% sample: which of the model's inputs carry no signal.

The inputs are `L_trouble_v2`'s (risk/analysis/queue_v2_r2/within_tier_v2_r2.py, design_v2), built the
same way, on the same population: every payment-trouble (R9) loan-release. Releases: the 18 quarter-ends
from March 2021 to June 2025, every release with a complete 12-month outcome in data through June 2026
and no 2020 (training windows from March 2024 on start in 2021, as every later one will).

Steps, all on the sample only (loans outside it are kept for the confirmation, docs/model.md 8 rule 0):

1. Penalty. L1 logistic regression (median impute, standardize, saga solver) for each C in a grid,
   trained on the releases 2021-03 to 2023-12 and scored on each release 2024-03 to 2025-06.
   Metric: PR-AUC per release. C is the 1-SE choice: the smallest C (strongest penalty) whose mean
   PR-AUC difference from the best C, paired by release, is within one standard error of that difference.
2. Stability at that C.
   a. Half-samples: B fits, each on a random half of the loans (all their releases), no replacement.
   b. Years: one fit per year 2021, 2022, 2023, 2024, 2025 (2025 has 2 releases).
   Every fit has the same penalty per row: C is stated for the step-1 training rows and rescaled by
   their count over the fit's (half-samples hold about 50% of rows, a year about 20%).
   A column is kept in a fit if its coefficient is nonzero. A group (a numeric input, or every one-hot
   column of one category) is kept if any of its columns is.
Rare levels: a state or servicer on fewer than 0.5% of rows (MIN_SHARE) loses its own column and joins the
all-zeros "other" level, as an unseen level does in the model. Their near-empty columns slowed the solver.
saga in place of liblinear: on one half-sample it kept 109 of the same columns as liblinear at C = 0.01
(liblinear 111, saga 112; the others had |coef| <= 0.006) in a third of the time.

3. Free checks: share of rows missing and share of the most common value for each numeric input.

    risk/.venv/bin/python risk/analysis/lasso_stability/lasso_stability.py \
        > risk/analysis/lasso_stability/lasso_stability_results.txt

The design is cached in $LOANSIGHT_LASSO_CACHE (default ~/fannie_raw/analysis/lasso_design.npz;
no loan IDs); REBUILD=1 rebuilds it. QUICK=1 runs a small version (4 releases, 4 half-samples, a short
grid) to test the script.
Writes lasso_columns.csv and lasso_groups.csv next to this file.
"""

# The SQL is built from integer release months and fixed strings only.
# ruff: noqa: S608

import os
import time
import warnings

import duckdb
import numpy as np
import pandas as pd
from joblib import Parallel, delayed
from sklearn.exceptions import ConvergenceWarning
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

DATA = os.path.expanduser(os.environ.get("LOANSIGHT_DATA", "~/fannie_raw"))
HERE = os.path.dirname(os.path.abspath(__file__))
QUICK = os.environ.get("QUICK") == "1"
SEED = 0
B = 4 if QUICK else int(os.environ.get("B", 50))
JOBS = int(os.environ.get("JOBS", 8))
GRID = [1e-4, 1e-3, 1e-2] if QUICK else [3e-5, 1e-4, 3e-4, 1e-3, 3e-3, 1e-2, 3e-2, 1e-1, 1.0]
KEEP_FREQ, DROP_FREQ = 0.8, 0.2
TOL = 1e-3
MIN_SHARE = float(os.environ.get("MIN_SHARE", 0.005))

RELEASES = [y * 12 + mo for y in range(2021, 2026) for mo in (3, 6, 9, 12) if y * 12 + mo <= 2025 * 12 + 6]
assert len(RELEASES) == 18
if QUICK:
    RELEASES = [2022 * 12 + 3, 2022 * 12 + 12, 2024 * 12 + 3, 2024 * 12 + 12]
FIT_END = 2023 * 12 + 12  # step 1: train on releases up to here, score the later ones

con = duckdb.connect()
con.execute("SET memory_limit='24GB'")
con.execute("SET enable_progress_bar=false")
pd.set_option("display.width", 220)
pd.set_option("display.max_rows", 300)
warnings.filterwarnings("ignore", category=ConvergenceWarning)
t0 = time.time()


def label(s: int) -> str:
    return f"{(s - 1) // 12}-{(s - 1) % 12 + 1:02d}"


def log(msg: str) -> None:
    print(f"[{time.time() - t0:5.0f}s] {msg}", flush=True)


# ---------------------------------------------------------------- snapshots (as within_tier_v2_r2.py)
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
CATS = ["purpose", "occ", "ptype", "channel", "fthb", "special", "state", "svc"]
BANDED = ["late_6m", "late_12m", "months_since_late"]
NEW_NUM = ["consec_late", "worst_dq_12m", "cures_36m", "forb_months_12m", "ltv_now", "t1_forb", "t1_score"]
NUM_V2 = [c for c in NUM_O + NUM_B if c not in BANDED] + NEW_NUM
R9_SQL = "(coalesce(dq_now, 0) >= 1 OR coalesce(late_12m, 0) >= 1 OR forb_now = 1 OR forb_6m = 1)"


def features_sql(s: int) -> str:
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


# ---------------------------------------------------------------- design (design_v2, unchanged)
def one_hot(values: pd.Series, categories: list, prefix: str) -> pd.DataFrame:
    return pd.get_dummies(
        pd.Categorical(values.where(values.isin(categories)), categories=categories),
        prefix=prefix,
        dtype="float32",
    )


def ltv_now(d: pd.DataFrame) -> pd.Series:
    r, n = d.orig_rate / 1200, d.term
    a = d.age.clip(lower=0).where(d.age <= n, n)
    grow_n, grow_a = (1 + r) ** n, (1 + r) ** a
    return d.ltv * np.where(r > 0, (grow_n - grow_a) / (grow_n - 1), 1 - a / n)


def design_v2(d: pd.DataFrame, levels: dict) -> tuple[pd.DataFrame, dict]:
    """The model's inputs, and a map from each column to its group."""
    dq = d.dq_now.fillna(0).astype(int)
    forb = (d.forb_now == 1) | (d.forb_6m == 1)
    tier = pd.Series(
        np.select([dq >= 2, dq == 1, forb, d.late_12m.fillna(0) >= 1], [1, 2, 3, 4], 0), index=d.index
    )
    tier1 = (tier == 1).astype(float)
    score = d.min_score.where(d.min_score < 9999)
    d = d.assign(
        dq1=(d.dq_now == 1).astype(float),
        dq2=(d.dq_now == 2).astype(float),
        rate_change=d.cur_rate - d.orig_rate,
        ltv_now=ltv_now(d),
        t1_forb=tier1 * d.forb_now,
        t1_score=tier1 * ((score - 700) / 100).fillna(0),
    )
    x = d[NUM_V2].astype("float32").reset_index(drop=True)
    parts = {
        "late12": (
            pd.cut(d.late_12m.fillna(0), [-1, 0, 1, 2, 3, 99], labels=["0", "1", "2", "3", "4+"]),
            ["0", "1", "2", "3", "4+"],
        ),
        "late6": (
            pd.cut(d.late_6m.fillna(0), [-1, 0, 1, 2, 99], labels=["0", "1", "2", "3+"]),
            ["0", "1", "2", "3+"],
        ),
        "since_late": (
            pd.cut(
                d.months_since_late,
                [-1, 0, 3, 6, 12, 35, 36],
                labels=["0", "1-3", "4-6", "7-12", "13-35", "none"],
            ),
            ["0", "1-3", "4-6", "7-12", "13-35", "none"],
        ),
        "tier": (tier, [1, 2, 3, 4]),
    }
    blocks = [one_hot(v.astype(str) if k != "tier" else v, cats, k) for k, (v, cats) in parts.items()]
    blocks += [one_hot(d[c], levels[c], c) for c in CATS]
    out = pd.concat([x, *blocks], axis=1)
    group = {c: c for c in NUM_V2}
    for k in [*parts, *CATS]:
        for c in out.columns:
            if c.startswith(f"{k}_") and c not in group:
                group[c] = k
    assert set(group) == set(out.columns)
    return out, group


def build_frame() -> pd.DataFrame:
    """Payment-trouble loan-releases with their inputs, from the sample files."""
    SRC = f"read_parquet('{DATA}/*_sample.parquet')"
    con.execute(f"""CREATE TABLE svc_map AS
      SELECT name, (row_number() OVER (ORDER BY name))::SMALLINT AS id
      FROM (SELECT DISTINCT f6 AS name FROM {SRC} WHERE coalesce(trim(f6), '') <> '')""")
    con.execute(f"""CREATE TABLE m AS SELECT p.f2 AS loan_id,
      try_cast(substr(p.f3, 3, 4) AS INT) * 12 + try_cast(substr(p.f3, 1, 2) AS INT) AS t,
      try_cast(p.f40 AS INT) AS dq, p.f102 AS bap, p.f44 AS zb, p.f42 AS modflag,
      try_cast(p.f16 AS INT) AS age, try_cast(p.f9 AS DOUBLE) AS cur_rate, sv.id AS svc
      FROM {SRC} p LEFT JOIN svc_map sv ON p.f6 = sv.name""")
    con.execute(f"""CREATE TABLE orig AS SELECT f2 AS loan_id,
      least(try_cast(f24 AS INT), coalesce(try_cast(f25 AS INT), 9999)) AS min_score,
      (coalesce(trim(f25), '') <> '')::INT AS has_cob, try_cast(f22 AS DOUBLE) AS n_borrowers,
      try_cast(f23 AS DOUBLE) AS dti, try_cast(f20 AS DOUBLE) AS ltv, try_cast(f21 AS DOUBLE) AS cltv,
      try_cast(f8 AS DOUBLE) AS orig_rate, ln(try_cast(f10 AS DOUBLE)) AS log_upb,
      try_cast(f13 AS DOUBLE) AS term,
      coalesce(try_cast(f34 AS DOUBLE), 0) AS mi_pct, (f87 = 'Y')::INT AS high_balance,
      f27 AS purpose, f30 AS occ, f28 AS ptype, f4 AS channel, f26 AS fthb, f79 AS special, f31 AS state
      FROM {SRC}
      QUALIFY row_number() OVER (PARTITION BY f2 ORDER BY substr(f3, 3, 4) || substr(f3, 1, 2)) = 1""")
    con.execute(f"CREATE TABLE feat AS SELECT * FROM ({features_sql(RELEASES[0])}) WHERE {R9_SQL}")
    for s in RELEASES[1:]:
        con.execute(f"INSERT INTO feat SELECT * FROM ({features_sql(s)}) WHERE {R9_SQL}")
    con.execute("DROP TABLE m")
    df = con.execute("SELECT * FROM feat JOIN orig USING (loan_id) ORDER BY s, loan_id").df()
    log(
        f"{len(df):,} R9 loan-releases, {df.y.sum():,} defaults, {df.loan_id.nunique():,} loans, "
        f"releases {label(RELEASES[0])} to {label(RELEASES[-1])}"
    )

    return df


CACHE = os.path.expanduser(
    os.environ.get(
        "LOANSIGHT_LASSO_CACHE", f"~/fannie_raw/analysis/lasso_design{'_quick' if QUICK else ''}.npz"
    )
)
if os.path.exists(CACHE) and os.environ.get("REBUILD") != "1":
    z = np.load(CACHE, allow_pickle=False)
    X, y, s_col, loan = z["X"], z["y"], z["s"], z["loan"]
    cols, GROUP = list(z["cols"]), dict(zip(z["cols"], z["groups"], strict=False))
    log(f"design loaded from {CACHE}")
else:
    df = build_frame()
    levels = {c: sorted(df[c].dropna().unique()) for c in CATS}
    xdf, GROUP = design_v2(df, levels)
    y = df.y.to_numpy()
    s_col = df.s.to_numpy()
    loan = pd.factorize(df.loan_id)[0]  # integer codes, no loan IDs in the cache
    cols = list(xdf.columns)
    X = xdf.to_numpy(dtype="float32")
    del df, xdf
    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
    np.savez(
        CACHE, X=X, y=y, s=s_col, loan=loan, cols=np.array(cols), groups=np.array([GROUP[c] for c in cols])
    )
    log(f"design saved to {CACHE}")

# Rare state and servicer levels: a level on fewer than MIN_SHARE of rows loses its column, so it joins
# the all-zeros "other" level. Their columns are near-empty and slow the solver; the group verdict is
# unchanged.
share = (X != 0).mean(axis=0)
rare = [j for j, c in enumerate(cols) if GROUP[c] in ("state", "svc") and share[j] < MIN_SHARE]
merged = {g: sum(GROUP[cols[j]] == g for j in rare) for g in ("state", "svc")}
keep_j = [j for j in range(len(cols)) if j not in set(rare)]
X, cols = np.ascontiguousarray(X[:, keep_j]), [cols[j] for j in keep_j]
GROUP = {c: GROUP[c] for c in cols}
n_groups = len(set(GROUP.values()))
log(
    f"{len(y):,} rows; {len(cols)} columns in {n_groups} groups after merging rare levels "
    f"(< {MIN_SHARE:.1%} of rows) into other: {merged}"
)
if os.environ.get("BUILD_ONLY") == "1":
    raise SystemExit(0)


def fit(xa: np.ndarray, ya: np.ndarray, idx: np.ndarray, c: float):
    """L1 logistic fit. c is the penalty on N_REF rows; it is rescaled so every fit has the same penalty
    per row
    (scikit-learn's C multiplies the summed loss, so the same C would penalize a smaller fit harder)."""
    c_fit = c * N_REF / len(idx)
    pipe = make_pipeline(
        SimpleImputer(strategy="median", keep_empty_features=True),
        StandardScaler(),
        LogisticRegression(C=c_fit, l1_ratio=1.0, solver="saga", tol=TOL, max_iter=300, random_state=SEED),
    )
    t = time.time()
    pipe.fit(xa[idx], ya[idx])
    print(f"    fit C={c:g} on {len(idx):,} rows: {time.time() - t:.0f}s", flush=True)
    return pipe


# ---------------------------------------------------------------- 1. penalty by time-ordered validation
tr = np.flatnonzero(s_col <= FIT_END)
N_REF = len(tr)  # penalties are stated for a fit on the step-1 training rows
val_rel = [s for s in RELEASES if s > FIT_END]
val_idx = {s: np.flatnonzero(s_col == s) for s in val_rel}


def grid_point(xa: np.ndarray, ya: np.ndarray, c: float) -> dict:
    """X and y are passed in, not read as globals, so joblib memory-maps them once for all workers."""
    pipe = fit(xa, ya, tr, c)
    coef = pipe[-1].coef_[0]
    aps = [average_precision_score(ya[i], pipe.predict_proba(xa[i])[:, 1]) for i in val_idx.values()]
    kept_groups = {GROUP[cols[j]] for j in np.flatnonzero(coef)}
    return {"C": c, "cols": int((coef != 0).sum()), "groups": len(kept_groups), "ap": aps}


grid = Parallel(n_jobs=min(JOBS, len(GRID)), verbose=0)(delayed(grid_point)(X, y, c) for c in GRID)
ap = np.array([g["ap"] for g in grid])  # C x release
best = int(ap.mean(axis=1).argmax())
diff = ap - ap[best]
se = diff.std(axis=1, ddof=1) / np.sqrt(ap.shape[1])
ok = [i for i in range(len(GRID)) if diff[i].mean() >= -max(se[i], 1e-12) or i == best]
chosen = min(ok, key=lambda i: GRID[i])
C = GRID[chosen]

print(
    f"\n## 1. Penalty: train {label(RELEASES[0])} to {label(FIT_END)} ({len(tr):,} rows), "
    f"PR-AUC on each of {len(val_rel)} releases {label(val_rel[0])} to {label(val_rel[-1])}\n"
)
print(f"{'C':>8} {'columns':>8} {'groups':>7} {'mean PR-AUC':>12} {'vs best':>9} {'SE':>7}")
for i, g in enumerate(grid):
    mark = " <- best" if i == best else (" <- chosen (1-SE)" if i == chosen else "")
    print(
        f"{g['C']:>8g} {g['cols']:>8} {g['groups']:>7} {ap[i].mean():>12.4f} {diff[i].mean():>+9.4f} "
        f"{se[i]:>7.4f}{mark}"
    )
print("\nPR-AUC by validation release (rows: C):")
print(pd.DataFrame(ap, index=GRID, columns=[label(s) for s in val_rel]).round(4).to_string())
base_rate = {label(s): round(float(y[i].mean()), 4) for s, i in val_idx.items()}
print(f"Default rate (PR-AUC of a random order): {base_rate}")
log(f"chosen C = {C:g}")

# ---------------------------------------------------------------- 2. stability at C
rng = np.random.default_rng(SEED)
n_loans = int(loan.max()) + 1
halves = []
for _ in range(B):
    pick = np.zeros(n_loans, dtype=bool)
    pick[rng.choice(n_loans, size=n_loans // 2, replace=False)] = True
    halves.append(np.flatnonzero(pick[loan]))
years = sorted({(s - 1) // 12 for s in RELEASES})
by_year = [np.flatnonzero((s_col - 1) // 12 == yr) for yr in years]


def coef_at(xa: np.ndarray, ya: np.ndarray, idx: np.ndarray) -> np.ndarray:
    return fit(xa, ya, idx, C)[-1].coef_[0]


log(f"starting {B} half-sample fits and {len(years)} year fits")
coefs = np.array(Parallel(n_jobs=JOBS)(delayed(coef_at)(X, y, i) for i in [*halves, *by_year]))
half_c, year_c = coefs[:B], coefs[B:]
log(f"{B} half-sample fits and {len(years)} year fits done")

colt = pd.DataFrame(
    {
        "column": cols,
        "group": [GROUP[c] for c in cols],
        "freq_half": (half_c != 0).mean(axis=0),
        "years_kept": (year_c != 0).sum(axis=0),
        "coef_half_mean": half_c.mean(axis=0),
        "sign_agree": np.where(
            (half_c != 0).any(axis=0),
            np.abs(np.sign(half_c).sum(axis=0)) / np.maximum((half_c != 0).sum(axis=0), 1),
            np.nan,
        ),
        "share_nonzero_value": (X != 0).mean(axis=0),
    }
)
for i, yr in enumerate(years):
    colt[f"coef_{yr}"] = year_c[i]


def group_kept(c: np.ndarray) -> pd.DataFrame:
    """Per fit, whether any column of each group is nonzero."""
    return pd.DataFrame(c != 0, columns=cols).T.groupby(colt.group.to_numpy()).any().T


gh, gy = group_kept(half_c), group_kept(year_c)
grp = pd.DataFrame(
    {
        "freq_half": gh.mean(),
        "years_kept": gy.sum(),
        "columns": colt.groupby("group").size(),
        "columns_freq_ge_0.8": colt[colt.freq_half >= KEEP_FREQ].groupby("group").size(),
        "max_abs_coef": colt.assign(a=colt.coef_half_mean.abs()).groupby("group").a.max(),
    }
).fillna({"columns_freq_ge_0.8": 0})
grp["verdict"] = np.select(
    [grp.freq_half >= KEEP_FREQ, grp.freq_half <= DROP_FREQ], ["keep", "drop candidate"], "unstable"
)

# ---------------------------------------------------------------- 3. free checks on numeric inputs
xn = pd.DataFrame(X[:, : len(NUM_V2)], columns=NUM_V2)
free = pd.DataFrame(
    {
        "missing_share": [float(np.isnan(xn[c]).mean()) for c in NUM_V2],
        "top_value_share": [float(xn[c].value_counts(normalize=True, dropna=False).iloc[0]) for c in NUM_V2],
    },
    index=NUM_V2,
)
grp = grp.join(free, how="left")
grp = grp.sort_values(["freq_half", "max_abs_coef"], ascending=[False, False])

colt.to_csv(os.path.join(HERE, "lasso_columns.csv"), index=False, float_format="%.6g")
grp.rename_axis("group").to_csv(os.path.join(HERE, "lasso_groups.csv"), float_format="%.6g")

print(
    f"\n## 2. Stability at C = {C:g}: {B} half-samples of loans (seed {SEED}), and one fit per year {years}\n"
)
print("A group is kept in a fit if any of its columns has a nonzero coefficient.")
print(
    f"keep: kept in >= {KEEP_FREQ:.0%} of "
    f"half-samples; drop candidate: <= {DROP_FREQ:.0%}; unstable: between.\n"
)
print(grp.round(4).to_string())
print("\nVerdicts:", grp.verdict.value_counts().to_dict())
print(
    f"Columns kept in >= {KEEP_FREQ:.0%} of half-samples: "
    f"{(colt.freq_half >= KEEP_FREQ).sum()} of {len(cols)}"
)
print("\n## Columns by half-sample frequency (categorical columns kept in < 100% and > 0%)\n")
part = colt[(colt.group.isin([*CATS, "late12", "late6", "since_late", "tier"]))]
print(
    part[["column", "freq_half", "years_kept", "coef_half_mean", "sign_agree", "share_nonzero_value"]]
    .sort_values(["column"])
    .round(4)
    .to_string(index=False)
)
log("done")
