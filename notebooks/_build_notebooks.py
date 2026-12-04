"""Builds the proof-of-concept notebooks in this folder.

Run from the repo root:  .venv/bin/python notebooks/_build_notebooks.py
Then execute them with:  .venv/bin/jupyter nbconvert --execute --inplace notebooks/0*.ipynb

The notebooks read the 20% samples and cached source files in $LOANSIGHT_DATA
(default ~/fannie_raw). They never call the Fannie Mae or HMDA APIs.
"""
import nbformat as nbf
from pathlib import Path

HERE = Path(__file__).parent

SETUP = r'''import os, glob, duckdb, numpy as np, pandas as pd
DATA = os.path.expanduser(os.environ.get("LOANSIGHT_DATA", "~/fannie_raw"))
OUT = os.path.abspath("../data-prototyping/outputs")
os.makedirs(OUT, exist_ok=True)
con = duckdb.connect()
con.execute("SET memory_limit='10GB'"); con.execute("SET enable_progress_bar=false")
pd.set_option("display.width", 180); pd.set_option("display.max_columns", 40)
print("DuckDB", duckdb.__version__, "| data dir:", DATA)'''

PERF_VIEW = r'''_ = con.execute(f"""CREATE OR REPLACE VIEW perf AS SELECT *,
  regexp_extract(filename, '([0-9]{{4}}Q[0-9])', 1) AS vintage,
  substr(f3,3,4)||substr(f3,1,2) AS period          -- reporting month as YYYYMM
  FROM read_parquet('{DATA}/*_sample.parquet', filename=true)""")'''


def nb(cells):
    n = nbf.v4.new_notebook()
    n.metadata["kernelspec"] = {"name": "python3", "display_name": "Python 3", "language": "python"}
    n.cells = [nbf.v4.new_markdown_cell(s) if k == "md" else nbf.v4.new_code_cell(s) for k, s in cells]
    return n


# ---------------------------------------------------------------- 01
nb01 = nb([
("md", """# 01 · Ingestion and sampling (Fannie Mae Single-Family Loan Performance)

**What this shows:** how each acquisition quarter is ingested, and audit checks on the 12 quarterly samples (2019 Q1 – 2021 Q4).

**Ingestion flow** (the original script is [`data-prototyping/scripts/sample_quarters.sh`](../data-prototyping/scripts/sample_quarters.sh)):

1. Get an OAuth token with client credentials (`FNMA_CLIENT_ID` / `FNMA_CLIENT_SECRET` from environment variables, never in code).
2. Call `/v1/sf-loan-performance-data/years/{year}/quarters/{quarter}` with the `x-public-access-token` header. The API returns a **signed S3 link** (expires in about an hour), not records.
3. Download the zip right away and unzip it. The file is pipe-delimited with **no header row**.
4. **Gate 1 – layout:** the first row must have 113 pipes (114 fields). Otherwise stop for review.
5. **Sample:** keep loans where `hash(loan_id) % 5 = 0` in DuckDB. Every month of a sampled loan is kept.
6. **Gate 2 – sample share:** sampled loans / all loans must be between 19% and 21%. Otherwise stop.
7. Write `{year}{quarter}_sample.parquet` and delete the full CSV.

The download step is shown below but switched off. This notebook works only from the saved samples."""),
("code", SETUP),
("code", r'''RUN_DOWNLOAD = False   # set True (with credentials in env vars) to re-download a quarter

def fetch_quarter(year: int, quarter: str):
    """Two-step Fannie Mae download: token -> signed link -> file. Not run in this notebook."""
    import requests
    tok = requests.post(os.environ["FNMA_TOKEN_URL"],
                        auth=(os.environ["FNMA_CLIENT_ID"], os.environ["FNMA_CLIENT_SECRET"]),
                        data={"grant_type": "client_credentials"}, timeout=30).json()["access_token"]
    r = requests.get(f"https://api.fanniemae.com/v1/sf-loan-performance-data/years/{year}/quarters/{quarter}",
                     headers={"x-public-access-token": tok, "Accept": "application/json"}, timeout=30)
    url = r.json()["lphResponse"][0]["s3Uri"]          # signed link, ~1 hour
    with requests.get(url, stream=True, timeout=600) as s, open(f"{DATA}/{year}{quarter}.zip", "wb") as f:
        for chunk in s.iter_content(1 << 20): f.write(chunk)

if RUN_DOWNLOAD:
    fetch_quarter(2020, "Q1")'''),
("md", "## Per-quarter manifest\n\nFor each sample file: size, SHA-256, number of fields, loan-month rows, unique loans and reporting-period range. Saved to `data-prototyping/outputs/sample_manifest.csv`."),
("code", r'''import hashlib
def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""): h.update(b)
    return h.hexdigest()

rows = []
for p in sorted(glob.glob(f"{DATA}/*_sample.parquet")):
    nfields = len(con.execute(f"DESCRIBE SELECT * FROM read_parquet('{p}')").fetchall())
    n, loans, first, last = con.execute(f"""SELECT count(*), count(DISTINCT f2),
        min(substr(f3,3,4)||substr(f3,1,2)), max(substr(f3,3,4)||substr(f3,1,2))
        FROM read_parquet('{p}')""").fetchone()
    rows.append(dict(quarter=os.path.basename(p)[:6], size_mb=round(os.path.getsize(p)/1e6, 1),
                     sha256=sha256(p)[:16], fields=nfields, loan_month_rows=n, loans=loans,
                     first_period=first, last_period=last))
manifest = pd.DataFrame(rows)
manifest.to_csv(f"{OUT}/sample_manifest.csv", index=False)
manifest'''),
("code", r'''assert (manifest.fields == 114).all(), "every sample must keep all 114 fields"
print(f"total sampled loans: {manifest.loans.sum():,}  loan-month rows: {manifest.loan_month_rows.sum():,}"
      f"  parquet size: {manifest.size_mb.sum()/1e3:.2f} GB")'''),
("md", "## Sample share by vintage year\n\nFull-file loan counts were recorded when each quarter was downloaded (the full CSVs are not kept). The sample should be about 20% of loans in every year."),
("code", r'''FULL_LOANS = {"2019": 2_112_934, "2020": 4_817_647, "2021": 4_782_092}   # recorded at download
by_year = manifest.assign(year=manifest.quarter.str[:4]).groupby("year").loans.sum().to_frame("sampled_loans")
by_year["full_loans"] = pd.Series(FULL_LOANS)
by_year["share_%"] = (100 * by_year.sampled_loans / by_year.full_loans).round(2)
by_year.loc["total"] = [by_year.sampled_loans.sum(), by_year.full_loans.sum(),
                        round(100 * by_year.sampled_loans.sum() / by_year.full_loans.sum(), 2)]
by_year'''),
("code", r'''multi = con.execute(f"""SELECT count(*) FROM (
  SELECT f2 FROM read_parquet('{DATA}/*_sample.parquet', filename=true)
  GROUP BY f2 HAVING count(DISTINCT filename) > 1)""").fetchone()[0]
print("loans appearing in more than one quarter:", multi)
assert multi == 0'''),
("md", """## Is the sampling hash reproducible?

The sample keeps loans with `hash(loan_id) % 5 = 0`. DuckDB's `hash()` is not guaranteed to stay the same across versions, so this cell re-checks the rule with the DuckDB version installed now. If any sampled loan fails the check, the DuckDB version used for sampling has to be recorded in the manifest and pinned in the pipeline. A stable hash (for example `md5`) would avoid the problem."""),
("code", r'''chk = con.execute(f"""SELECT count(*) AS loans,
  sum(CASE WHEN hash(f2) % 5 = 0 THEN 1 ELSE 0 END) AS pass_now
  FROM (SELECT DISTINCT f2 FROM read_parquet('{DATA}/2020Q1_sample.parquet'))""").df()
chk["pass_%"] = (100 * chk.pass_now / chk.loans).round(2)
print("DuckDB", duckdb.__version__); chk'''),
])

# ---------------------------------------------------------------- 02
nb02 = nb([
("md", """# 02 · Schema checks and data quality

Audit checks on the Fannie Mae files: layout, extra positions, duplicates, missing values, out-of-range values and forbearance coding.

* **Full 2020 Q1 file:** results from the audit run on the full file before it was deleted ([`outputs/audit_2020Q1.txt`](../data-prototyping/outputs/audit_2020Q1.txt)).
* **All 12 quarters:** recomputed below from the 20% samples."""),
("code", SETUP),
("code", PERF_VIEW),
("md", "## Full 2020 Q1 file (saved audit)"),
("code", r'''txt = open(os.path.abspath("../data-prototyping/outputs/audit_2020Q1.txt")).read().splitlines()
start = txt.index("--- field count per row (NF: rows)")
for line in txt[start:start + 7]: print(line)
total = 28_284_929
print(f"\nposition 111 populated in {100*1_800_212/total:.1f}% of rows; 112-114 empty")'''),
("md", "## Layout: positions 111–114 in every quarter\n\nThe November 2026 glossary has 118 positions, and the files have 114 fields. Positions 1–110 are mapped. This checks what is actually in 111–114."),
("code", r'''pos = con.execute("""SELECT vintage, count(*) AS rows,
  round(100*avg((coalesce(trim(f111),'')<>'')::INT),2) AS f111_pct,
  round(100*avg((coalesce(trim(f112),'')<>'')::INT),2) AS f112_pct,
  round(100*avg((coalesce(trim(f113),'')<>'')::INT),2) AS f113_pct,
  round(100*avg((coalesce(trim(f114),'')<>'')::INT),2) AS f114_pct
  FROM perf GROUP BY 1 ORDER BY 1""").df()
pos'''),
("md", "## Duplicate loan-month records"),
("code", r'''dups = con.execute("""SELECT vintage, count(*) AS duplicate_loan_months FROM (
  SELECT vintage, f2, f3 FROM perf GROUP BY ALL HAVING count(*) > 1) GROUP BY 1 ORDER BY 1""").df()
print("duplicate (loan_id, reporting month) pairs:", int(dups.duplicate_loan_months.sum()) if len(dups) else 0)'''),
("md", "## Missing values at origination (one row per loan)\n\n`train_stack.parquet` holds one typed row per sampled loan, built by [`build_stack.py`](../data-prototyping/scripts/build_stack.py)."),
("code", r'''st = pd.read_parquet(f"{DATA}/train_stack.parquet")
fields = ["credit_score","ltv","dti","orig_rate","orig_upb","term","mi_pct","units","msa","state","purpose","occ","channel"]
nulls = (100 * st.groupby("vintage")[fields].apply(lambda g: g.isna().mean())).round(3)
nulls.loc["all"] = (100 * st[fields].isna().mean()).round(3)
nulls'''),
("md", "`mi_pct` (mortgage insurance %) is blank for about three quarters of loans. That is expected, not missing data: mortgage insurance is generally required only above 80% LTV. The pipeline treats blank as 0% coverage. Credit score (0.05%) and DTI (0.006%) are the only fields with real gaps."),
("code", r'''print("non-metro loans (MSA 00000):", f"{100*(st.msa=='00000').mean():.2f}%")'''),
("md", "## Out-of-range values\n\nRanges: credit score 300–850, LTV 1–200, DTI 0–65, interest rate 0–15%, UPB > 0."),
("code", r'''rules = {"credit_score": (300, 850), "ltv": (1, 200), "dti": (0, 65), "orig_rate": (0, 15), "orig_upb": (1, np.inf)}
rng = []
for c, (lo, hi) in rules.items():
    s = st[c].dropna()
    bad = ((s < lo) | (s > hi)).sum()
    rng.append(dict(field=c, rule=f"{lo}–{hi}", non_null=len(s), out_of_range=int(bad),
                    pct=round(100*bad/len(s), 4), min=s.min(), max=s.max()))
pd.DataFrame(rng)'''),
("md", """## Forbearance (field 102)

Field 102 is the borrower assistance plan. `F` = forbearance. Delinquency in forbearance months is excluded from the default label."""),
("code", r'''fb = con.execute("""SELECT
  round(100*avg((f102='F')::INT),2) AS loan_months_in_forbearance_pct,
  (SELECT round(100*avg(any_f::INT),1) FROM (SELECT bool_or(f102='F') any_f FROM perf WHERE vintage='2020Q1' GROUP BY f2)) AS loans_with_any_forbearance_pct
  FROM perf WHERE vintage='2020Q1'""").df()
print("2020 Q1 sample (full file: 1.48% of loan-months, 8.1% of loans)"); fb'''),
("code", r'''peak = con.execute("""SELECT period, round(100*avg((f102='F')::INT),2) AS fb_pct
  FROM perf WHERE vintage='2020Q1' GROUP BY 1 ORDER BY fb_pct DESC LIMIT 3""").df()
print("peak months, 2020 Q1 sample (full file: 5.5% in May 2020)"); peak'''),
("md", "**Discrepancy:** the glossary says field 102 is populated from April 2020, but the file has values in January–March 2020."),
("code", r'''early = con.execute("""SELECT period, count(*) AS rows,
  sum((coalesce(trim(f102),'')<>'')::INT) AS f102_populated,
  sum((f102='F')::INT) AS f102_F
  FROM perf WHERE period BETWEEN '202001' AND '202004' GROUP BY 1 ORDER BY 1""").df()
early'''),
])

# ---------------------------------------------------------------- 03
nb03 = nb([
("md", """# 03 · Default label and populations

**Loan age** = months since first payment date (field 15) + 1.

**Default (primary)**, within 36 months:
* 90+ days delinquent (field 40 ≥ 3) in a month **not** in forbearance (field 102 ≠ `F`), **or**
* a default zero-balance code (field 44 ∈ 02, 03, 09, 15).

**Other exits:** 01 = prepaid; 06 and 16 = non-default exits; 96 = censoring.

**Populations:**
* *Conditional (primary):* defaults, plus loans that reach 36 months without prepaying or another exit.
* *Unconditional (sensitivity):* all loans, with prepaid loans counted as non-defaults.

This notebook builds the label from the raw monthly samples and checks it against `train_stack.parquet`, the table used for modeling."""),
("code", SETUP),
("code", PERF_VIEW),
("code", r'''con.execute("""CREATE OR REPLACE TABLE lab AS
WITH ev AS (SELECT vintage, f2 AS loan_id, f40, f44, f102,
  (try_cast(substr(f3,3,4) AS INT)*12 + try_cast(substr(f3,1,2) AS INT))
 -(try_cast(substr(f15,3,4) AS INT)*12 + try_cast(substr(f15,1,2) AS INT)) + 1 AS age
  FROM perf)
SELECT vintage, loan_id, max(age) AS maxage,
  coalesce(bool_or((try_cast(f40 AS INT) >= 3 AND coalesce(f102,'') <> 'F' AND age <= 36)
                OR (f44 IN ('02','03','09','15') AND age <= 36)), false) AS def36,
  coalesce(bool_or(f44 = '01' AND age <= 36), false) AS pre36,
  coalesce(bool_or(f44 IN ('06','16','96') AND age <= 36), false) AS nd36
FROM ev GROUP BY ALL""")
lab = con.execute("SELECT * FROM lab").df()
lab["in_pop"] = lab.def36 | ((lab.maxage >= 36) & ~lab.pre36 & ~lab.nd36)
print(f"labeled loans: {len(lab):,}")'''),
("md", "## Check: rebuilt label = modeling table"),
("code", r'''st = pd.read_parquet(f"{DATA}/train_stack.parquet", columns=["loan_id","maxage","def36","pre36","nd36","in_pop"])
m = lab.merge(st, on="loan_id", suffixes=("", "_st"))
print("loans matched:", f"{len(m):,} of {len(lab):,}")
for c in ["maxage","def36","pre36","nd36","in_pop"]:
    print(f"  {c:7s} mismatches: {(m[c] != m[c+'_st']).sum()}")'''),
("md", "## Default rates by vintage\n\nCompared with the table in the proposal (Section 5.8)."),
("code", r'''g = lab.groupby("vintage")
tab = pd.DataFrame({
    "loans": g.size(),
    "conditional_pop": g.in_pop.sum(),
    "conditional_rate_%": (100 * lab[lab.in_pop].groupby("vintage").def36.mean()).round(2),
    "unconditional_rate_%": (100 * g.def36.mean()).round(2),
    "share_in_conditional_%": (100 * g.in_pop.mean()).round(1),
})
README = {  # vintage: (conditional %, unconditional %, share %) as published in the proposal
 "2019Q1": (9.24, 2.67, 28.9), "2019Q2": (7.77, 2.40, 30.8), "2019Q3": (5.74, 2.14, 37.3), "2019Q4": (4.85, 2.12, 43.7),
 "2020Q1": (4.35, 2.00, 45.9), "2020Q2": (1.56, 0.96, 61.7), "2020Q3": (0.90, 0.67, 74.2), "2020Q4": (0.76, 0.62, 81.6),
 "2021Q1": (0.83, 0.71, 85.1), "2021Q2": (0.99, 0.85, 85.8), "2021Q3": (1.34, 1.17, 87.6), "2021Q4": (1.50, 1.32, 88.5)}
ref = pd.DataFrame(README, index=["readme_cond","readme_uncond","readme_share"]).T
tab = tab.join(ref)
tab["matches_readme"] = ((tab["conditional_rate_%"] - tab.readme_cond).abs() < 0.006) & \
                        ((tab["unconditional_rate_%"] - tab.readme_uncond).abs() < 0.006) & \
                        ((tab["share_in_conditional_%"] - tab.readme_share).abs() < 0.06)
tab'''),
("md", "## Outcome mix and label sensitivity, 2020 Q1 sample\n\nThe full-file figures (683,742 loans) are in the proposal: 2.01% unconditional, 4.39% conditional, 55% prepaid within 36 months, 28% of defaults cure then prepay, strict definition 1.45% / 3.19%."),
("code", r'''q = lab[lab.vintage == "2020Q1"]
cure_prepay = q.def36 & q.pre36              # 90+ DPD, then prepaid within the window
strict_def = q.def36 & ~q.pre36
strict_pop = q.in_pop & ~cure_prepay
out = {
  "loans": len(q),
  "unconditional default %": 100*q.def36.mean(),
  "conditional default %": 100*q[q.in_pop].def36.mean(),
  "prepaid within 36m %": 100*q.pre36.mean(),
  "cure-then-prepay, % of defaults": 100*cure_prepay.sum()/q.def36.sum(),
  "strict, unconditional %": 100*strict_def.mean(),
  "strict, conditional %": 100*strict_def[strict_pop].mean(),
}
pd.Series(out).round(2).to_frame("2020 Q1 sample")'''),
])

# ---------------------------------------------------------------- 04
nb04 = nb([
("md", """# 04 · Context sources: HMDA, FHFA, BLS, FRED

Four outside sources were joined to each loan at origination and tested as model inputs:

| Source | Join | Lag |
|---|---|---|
| FHFA house price index | 100-metro → parent metro → state | 2 quarters, year-over-year change |
| BLS unemployment | metro → state | 1 month |
| FRED 30-year mortgage rate | origination month | none (spread = loan rate − market rate) |
| HMDA denial rate (home purchase) | parent metro → year-specific divisions → state | prior calendar year |

The joins are in [`build_stack.py`](../data-prototyping/scripts/build_stack.py). This notebook measures coverage. Notebook 05 shows that none of the economic features passed the decision rule. **Result: only Fannie Mae (model) and HMDA (context shown in the app) are kept.**"""),
("code", SETUP),
("code", r'''st = pd.read_parquet(f"{DATA}/train_stack.parquet")
print(f"loans: {len(st):,}  |  in conditional population: {st.in_pop.sum():,}")'''),
("md", "## Coverage by source tier"),
("code", r'''def shares(frame, col):
    return (100 * frame[col].value_counts(normalize=True, dropna=False)).round(1)
for label, frame in [("2020 Q1 vintage, all loans", st[st.vintage == "2020Q1"]),
                     ("2019–2021, all loans", st)]:
    print(f"=== {label}")
    for col in ["hpi_src", "ur_src", "hmda_source"]:
        print(f"  {col:12s}", shares(frame, col).to_dict())'''),
("code", r'''miss = (100 * st.groupby("vintage")[["hpi_chg","ur","fred_spread","hmda_denial_rate"]]
        .apply(lambda g: g.isna().mean())).round(2)
miss.loc["all"] = (100 * st[["hpi_chg","ur","fred_spread","hmda_denial_rate"]].isna().mean()).round(2)
print("missing values after all fallbacks (%)"); miss'''),
("md", "## HMDA cache\n\nHMDA aggregates come from the FFIEC Data Browser aggregations endpoint (home purchase, actions 1 = originated and 3 = denied). The responses are cached as JSONL so the pipeline fetches each metro-year only once."),
("code", r'''import json
recs = []
for f in ["hmda_aggregates.jsonl", "hmda_divisions.jsonl", "hmda_final.jsonl"]:
    for line in open(f"{DATA}/hmda_raw/{f}"):
        try: r = json.loads(line)
        except json.JSONDecodeError: continue
        if "aggs" not in r: continue
        o = sum(a["count"] for a in r["aggs"] if a["actions_taken"] == "1")
        d = sum(a["count"] for a in r["aggs"] if a["actions_taken"] == "3")
        recs.append(dict(file=f, kind=r.get("kind", "msa" if len(str(r["code"])) > 2 else "state"),
                         code=str(r["code"]), year=int(r["year"]), originated=o, denied=d))
hm = pd.DataFrame(recs).drop_duplicates(["code", "year"], keep="last")
hm["denial_rate_%"] = 100 * hm.denied / (hm.originated + hm.denied)
print(f"cached (code, year) pairs: {len(hm):,}")
hm.groupby(["year", "kind"]).agg(areas=("code", "count"), median_denial_rate_pct=("denial_rate_%", "median")).round(2)'''),
("code", r'''import matplotlib.pyplot as plt
p = st[st.hmda_denial_rate.notna()]
ax = (100 * p.groupby("oy").hmda_denial_rate.describe()[["25%", "50%", "75%"]]).plot(marker="o", figsize=(7, 3.5))
ax.set(title="HMDA home-purchase denial rate joined to loans (prior year)", xlabel="origination year", ylabel="%")
plt.tight_layout(); plt.show()'''),
])

# ---------------------------------------------------------------- 05
nb05 = nb([
("md", """# 05 · Models and the decision rule

* **Split:** train on 2019 vintages, test out of time on 2020–2021.
* **Models:** logistic regression (origination features), XGBoost Model A (origination features), XGBoost Model B (origination + economic features).
* **Decision rule (set before testing):** keep economic features only if Model B beats Model A by at least 0.005 AUC on **every** seed, **and** the bootstrap 95% interval for B − A is above zero.

Port of [`model_oot.py`](../data-prototyping/scripts/model_oot.py). Results are compared with the saved runs in `data-prototyping/outputs/`."""),
("code", SETUP),
("code", r'''import re, xgboost, sklearn
from sklearn.metrics import roc_auc_score, log_loss, brier_score_loss
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.impute import SimpleImputer
from xgboost import XGBClassifier
print("xgboost", xgboost.__version__, "| scikit-learn", sklearn.__version__)

df = pd.read_parquet(f"{DATA}/train_stack.parquet")
num_A = ["orig_rate","orig_upb","term","credit_score","ltv","dti","units","mi_pct"]
cat_A = ["fthb","purpose","ptype","occ","channel","amort","prepay_pen","special"]
num_E = ["hmda_denial_rate","hpi_chg","ur","fred_spread"]
cat_E = ["hmda_source","hpi_src","ur_src"]

def run(conditional: bool):
    d = (df[df.in_pop] if conditional else df).reset_index(drop=True)
    y = d.y.values; train = d.vintage.str.startswith("2019").values; test = ~train
    yr = d.vintage.str[:4].values[test]; yt = y[test]
    def X(nums, cats):
        dm = pd.get_dummies(d[cats].astype(str), prefix=cats).astype(float)
        return pd.concat([d[nums].astype(float), dm[sorted(dm.columns)]], axis=1)
    XA, XB = X(num_A, cat_A), X(num_A + num_E, cat_A + cat_E)
    def xgb(Xm, seed):
        m = XGBClassifier(n_estimators=400, learning_rate=0.05, max_depth=4, subsample=0.8,
                          colsample_bytree=0.8, eval_metric="logloss", random_state=seed)
        m.fit(Xm[train], y[train]); return m, m.predict_proba(Xm[test])[:, 1]
    def metrics(name, p):
        return dict(model=name, AUC=roc_auc_score(yt, p), AUC_2020=roc_auc_score(yt[yr=="2020"], p[yr=="2020"]),
                    AUC_2021=roc_auc_score(yt[yr=="2021"], p[yr=="2021"]), logloss=log_loss(yt, p),
                    brier=brier_score_loss(yt, p), mean_pred=p.mean(), actual_rate=yt.mean())
    lr = make_pipeline(SimpleImputer(strategy="median"), StandardScaler(), LogisticRegression(max_iter=2000))
    lr.fit(XA[train], y[train]); p0 = lr.predict_proba(XA[test])[:, 1]
    res, gains = [metrics("logistic (origination)", p0)], []
    for seed in (42, 1, 2):
        mA, pA = xgb(XA, seed); mB, pB = xgb(XB, seed)
        if seed == 42:
            res += [metrics("XGBoost A (origination)", pA), metrics("XGBoost B (+ economic)", pB)]
            rng = np.random.default_rng(42); diffs = []
            for _ in range(200):
                b = rng.integers(0, len(yt), len(yt))
                diffs.append(roc_auc_score(yt[b], pB[b]) - roc_auc_score(yt[b], pA[b]))
            ci = np.percentile(diffs, [2.5, 97.5]); mB42 = mB; XBt = XB[test]
        gains.append(roc_auc_score(yt, pB) - roc_auc_score(yt, pA))
    keep = min(gains) >= 0.005 and ci[0] > 0
    info = dict(train_loans=int(train.sum()), train_rate=y[train].mean(), test_loans=int(test.sum()),
                test_rate=yt.mean(), gains=gains, ci=ci, keep=keep)
    return pd.DataFrame(res).set_index("model"), info, mB42, XBt

def saved(fname):
    txt = open(os.path.abspath(f"../data-prototyping/outputs/{fname}")).read()
    return [float(x) for x in re.findall(r"\) +AUC=([0-9.]+)", txt)]'''),
("md", "## Conditional label (primary)"),
("code", r'''res_c, info_c, mB_c, XB_c = run(conditional=True)
print(f"train 2019: {info_c['train_loans']:,} loans, {100*info_c['train_rate']:.2f}% default | "
      f"test 2020-21: {info_c['test_loans']:,} loans, {100*info_c['test_rate']:.2f}% default")
res_c["saved_AUC"] = saved("oot_conditional.txt")
res_c.round(4)'''),
("code", r'''print("B minus A by seed (42, 1, 2):", [f"{g:+.4f}" for g in info_c["gains"]])
print(f"bootstrap 95% CI (seed 42): [{info_c['ci'][0]:+.4f}, {info_c['ci'][1]:+.4f}]")
print("decision:", "KEEP economic features" if info_c["keep"] else "DO NOT KEEP economic features")'''),
("md", "## Unconditional label (sensitivity)"),
("code", r'''res_u, info_u, mB_u, XB_u = run(conditional=False)
print(f"train 2019: {info_u['train_loans']:,} loans, {100*info_u['train_rate']:.2f}% default | "
      f"test 2020-21: {info_u['test_loans']:,} loans, {100*info_u['test_rate']:.2f}% default")
res_u["saved_AUC"] = saved("oot_unconditional.txt")
res_u.round(4)'''),
("code", r'''print("B minus A by seed (42, 1, 2):", [f"{g:+.4f}" for g in info_u["gains"]])
print(f"bootstrap 95% CI (seed 42): [{info_u['ci'][0]:+.4f}, {info_u['ci'][1]:+.4f}]")
print("decision:", "KEEP economic features" if info_u["keep"] else "DO NOT KEEP economic features")'''),
("md", """## Re-run vs saved results

* **Logistic regression** reproduces the saved runs exactly (0.7769 conditional, 0.7950 unconditional).
* **XGBoost** differs from the saved runs by up to about 0.003 AUC, because the saved runs used an earlier XGBoost version that was not recorded. Versions are now pinned in `requirements.txt`.
* **The decision does not change:** no seed reaches the +0.005 threshold under either label, so the economic features are not kept.
* **Two details are version-sensitive:**
  * On the conditional label, XGBoost A and logistic regression are within 0.001 of each other (this run puts XGBoost A ahead).
  * On the unconditional label, logistic regression leads XGBoost by about 0.02 in both runs, and this run's bootstrap interval for B − A sits just above zero and one seed reaches +0.008, but the other two seeds stay below +0.005, so the rule (every seed ≥ +0.005) still says do not keep."""),
("md", "## Calibration gap\n\nThe 2019 training default rate is several times the 2020–2021 test rate, so raw predicted probabilities run high (`mean_pred` vs `actual_rate` above). Scores rank loans well (AUC), but they need recalibration before they are shown as probabilities."),
("md", "## Top drivers, Model B (mean |SHAP|, 3,000 test loans)"),
("code", r'''import shap
def top(model, Xt, n=12):
    s = Xt.iloc[:3000]
    sv = shap.TreeExplainer(model).shap_values(s)
    return pd.Series(np.abs(sv).mean(axis=0), index=s.columns).sort_values(ascending=False).head(n).round(4)
pd.DataFrame({"conditional": top(mB_c, XB_c), "unconditional": top(mB_u, XB_u)})'''),
("md", """## Not re-run here

* **Single-quarter pilot and ablation (2020 Q1, random 70/30 split):** these ran on the full 2020 Q1 file, which is no longer stored. Code: [`model_2020Q1.py`](../data-prototyping/scripts/model_2020Q1.py) and [`ablate_2020Q1.py`](../data-prototyping/scripts/ablate_2020Q1.py). Results are in proposal Section 5.8."""),
])

# ---------------------------------------------------------------- 06
nb06 = nb([
("md", "# 06 · Exploratory analysis\n\nDistributions at origination, geography, and how the 2019–2021 vintages behaved: delinquency by loan age, the 2020 forbearance spike and the 2020–2021 refinance wave. All figures come from the 20% samples."),
("code", SETUP),
("code", PERF_VIEW),
("code", r'''import matplotlib.pyplot as plt
st = pd.read_parquet(f"{DATA}/train_stack.parquet")
fig, axes = plt.subplots(1, 3, figsize=(14, 3.5))
for ax, (c, bins) in zip(axes, [("credit_score", range(600, 851, 10)), ("ltv", range(0, 106, 5)), ("dti", range(0, 56, 2))]):
    ax.hist(st[c].dropna(), bins=list(bins), color="#4C72B0"); ax.set_title(c); ax.set_ylabel("loans")
plt.suptitle("Origination distributions, 2019–2021 sample"); plt.tight_layout(); plt.show()'''),
("code", r'''tbl = st.groupby("vintage").agg(loans=("loan_id", "size"), credit_score=("credit_score", "median"),
                                ltv=("ltv", "median"), dti=("dti", "median"), rate=("orig_rate", "median"),
                                refi_share=("purpose", lambda s: round(100 * (s != "P").mean(), 1)))
tbl'''),
("code", r'''ax = st.state.value_counts().head(15).plot.bar(figsize=(9, 3.2), color="#4C72B0")
ax.set(title="Loans by state (top 15), 2019–2021 sample", ylabel="loans"); plt.tight_layout(); plt.show()'''),
("code", r'''dq = con.execute("""SELECT vintage,
  (try_cast(substr(f3,3,4) AS INT)*12 + try_cast(substr(f3,1,2) AS INT))
 -(try_cast(substr(f15,3,4) AS INT)*12 + try_cast(substr(f15,1,2) AS INT)) + 1 AS age,
  avg((try_cast(f40 AS INT) >= 3)::INT) AS dpd90
  FROM perf WHERE f40 IS NOT NULL GROUP BY ALL HAVING age BETWEEN 1 AND 60""").df()
piv = (100 * dq.pivot(index="age", columns="vintage", values="dpd90")).sort_index()
ax = piv[[c for c in piv.columns if c.endswith("Q1")]].plot(figsize=(9, 3.5))
ax.set(title="Share of active loans 90+ days delinquent, by loan age (Q1 vintages)", xlabel="loan age (months)", ylabel="%")
plt.tight_layout(); plt.show()'''),
("code", r'''bym = con.execute("""SELECT period,
  avg((f102 = 'F')::INT) AS forbearance, sum((f44 = '01')::INT) AS prepaid
  FROM perf WHERE period BETWEEN '201902' AND '202412' GROUP BY 1 ORDER BY 1""").df()
bym["month"] = pd.to_datetime(bym.period, format="%Y%m")
fig, (a1, a2) = plt.subplots(1, 2, figsize=(14, 3.5))
a1.plot(bym.month, 100 * bym.forbearance); a1.set(title="Loan-months in forbearance (all sampled vintages)", ylabel="%")
a2.bar(bym.month, bym.prepaid, width=25); a2.set(title="Loans prepaid per month (refinance wave)", ylabel="loans")
plt.tight_layout(); plt.show()'''),
])

for name, n in [("01_ingestion_and_sampling", nb01), ("02_schema_and_data_quality", nb02),
                ("03_default_label", nb03), ("04_context_sources", nb04),
                ("05_models_and_decision_rule", nb05), ("06_eda", nb06)]:
    nbf.write(n, HERE / f"{name}.ipynb")
    print("wrote", name)
