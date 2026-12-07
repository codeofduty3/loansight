"""Builds the proof-of-concept notebooks in this folder.

Run from the repo root:  .venv/bin/python research/notebooks/_build_notebooks.py [07 ...]
(with arguments, only the named notebooks are written)
Then execute them with:  .venv/bin/jupyter nbconvert --execute --inplace research/notebooks/0*.ipynb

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


# ---------------------------------------------------------------- 07
nb07 = nb([
("md", """# 07 · Simple rules: do they flag loans that default in the next 12 months?

**Question:** at each Fannie Mae release, an analyst checks simple thresholds on every active loan. How many of the flagged loans default in the next 12 months, and how many defaults do the rules miss?

**Setup**
* **Releases:** every quarter-end from March 2019 to December 2021 (12). Each stands in for a quarterly release, with data up to that month.
* **Loans checked:** active at the release (no zero-balance code) and **not already in default**.
* **Outcome:** default in the **next 12 months**, with the same definition as notebook 03: 90+ days delinquent (field 40 ≥ 3) in a month not in forbearance (field 102 ≠ `F`), or a default zero-balance code (field 44 ∈ 02, 03, 09, 15). Outcomes for the December 2021 release run through December 2022. That year is used only to grade the flags.
* **Point in time:** every rule uses only months up to the release (checked below).

**Rules** (thresholds fixed before looking at results, from common underwriting limits):

| # | Rule | Fields | Changes over time? |
|---|---|---|---|
| R1 | 30+ days late now | 40 ≥ 1 | yes |
| R2 | 60+ days late now | 40 ≥ 2 | yes |
| R3 | Any 30+ day late payment in the last 12 months (including now) | 40 | yes |
| R4 | In forbearance now or in the last 6 months | 102 = F | yes |
| R5 | Loan has been modified | 42 = Y | yes |
| R6 | Credit score below 660 (lower of borrower and co-borrower) | 24, 25 | no |
| R7 | DTI above 45% | 23 | no |
| R8 | LTV above 95% | 20 | no |
| R9 | Any payment trouble: R1 or R3 or R4 | | yes |
| R10 | R9, or a weak borrower (R6 and R7) | | yes |
| R11 | High-balance loan | 87 = Y | no |

**Not usable as rules** (notebook 02 and the field check): credit scores at issuance and current (69–72) and delinquent accrued interest (85) are empty; foreclosure date, last paid installment date, write-offs and the zero-balance code are filled only at or after default, so they define the outcome instead. Position 111 holds a credit score only from December 2025 on. Field 102 is blank throughout 2019, so R4 cannot fire in 2019."""),
("code", SETUP),
("code", r'''import time
t0 = time.time()
# One row per loan-month with the fields the rules and the outcome need.
con.execute(f"""CREATE OR REPLACE TABLE m AS SELECT f2 AS loan_id,
  try_cast(substr(f3,3,4) AS INT)*12 + try_cast(substr(f3,1,2) AS INT) AS t,   -- month index
  try_cast(f40 AS INT) AS dq, f102 AS bap, f44 AS zb, f42 AS modflag
  FROM read_parquet('{DATA}/*_sample.parquet')""")
# Origination fields, taken from each loan's first record (they never change).
con.execute(f"""CREATE OR REPLACE TABLE orig AS SELECT f2 AS loan_id,
  least(try_cast(f24 AS INT), coalesce(try_cast(f25 AS INT), 9999)) AS min_score,
  try_cast(f23 AS DOUBLE) AS dti, try_cast(f20 AS DOUBLE) AS ltv, f87 AS high_balance
  FROM read_parquet('{DATA}/*_sample.parquet')
  QUALIFY row_number() OVER (PARTITION BY f2 ORDER BY substr(f3,3,4)||substr(f3,1,2)) = 1""")
print(f"loan-months: {con.execute('SELECT count(*) FROM m').fetchone()[0]:,}  loans: {con.execute('SELECT count(*) FROM orig').fetchone()[0]:,}  ({time.time()-t0:.0f}s)")'''),
("code", r'''SNAPS = [y*12 + mo for y in (2019, 2020, 2021) for mo in (3, 6, 9, 12)]
label = lambda s: f"{(s-1)//12}-{(s-1)%12+1:02d}"

def snapshot_sql(s, src="m"):
    """Eligible loans at release month s, their time-varying rules, and the 12-month outcome."""
    return f"""
    WITH w AS (SELECT * FROM {src} WHERE t BETWEEN {s}-11 AND {s}+12),
    now AS (SELECT loan_id, dq, modflag FROM w
            WHERE t = {s} AND coalesce(zb,'') = ''                              -- active
              AND NOT (coalesce(dq,0) >= 3 AND coalesce(bap,'') <> 'F')),       -- not in default
    agg AS (SELECT loan_id,
      bool_or(t > {s} AND ((dq >= 3 AND coalesce(bap,'') <> 'F')
                           OR zb IN ('02','03','09','15')))      AS y,          -- outcome: next 12 months
      bool_or(t <= {s} AND dq >= 1)                              AS late12,     -- last 12 months incl. now
      bool_or(t BETWEEN {s}-5 AND {s} AND bap = 'F')             AS fb6         -- last 6 months incl. now
      FROM w GROUP BY loan_id)
    SELECT {s} AS s, now.loan_id, coalesce(agg.y, false) AS y,
      coalesce(now.dq,0) >= 1 AS r1, coalesce(now.dq,0) >= 2 AS r2,
      coalesce(agg.late12, false) AS r3, coalesce(agg.fb6, false) AS r4,
      coalesce(now.modflag,'') = 'Y' AS r5, coalesce(now.dq,0) = 0 AS current_now
    FROM now JOIN agg USING (loan_id)"""

con.execute(f"CREATE OR REPLACE TABLE snap AS {snapshot_sql(SNAPS[0])}")
for s in SNAPS[1:]:
    con.execute(f"INSERT INTO snap {snapshot_sql(s)}")
con.execute("""CREATE OR REPLACE TABLE flags AS SELECT snap.*,
  coalesce(o.min_score < 660, false) AS r6, coalesce(o.dti > 45, false) AS r7,
  coalesce(o.ltv > 95, false) AS r8, (r1 OR r3 OR r4) AS r9,
  (r1 OR r3 OR r4 OR (coalesce(o.min_score < 660, false) AND coalesce(o.dti > 45, false))) AS r10,
  coalesce(o.high_balance = 'Y', false) AS r11
  FROM snap JOIN orig o USING (loan_id)""")
print(f"loan-releases: {con.execute('SELECT count(*) FROM flags').fetchone()[0]:,}  ({time.time()-t0:.0f}s)")'''),
("md", "## Check: rules use only data up to the release\n\nRebuild one release (June 2021) from records cut off at that month, plus the outcome months. The rule columns must match exactly."),
("code", r'''s = 2021*12 + 6
con.execute(f"""CREATE OR REPLACE TEMP TABLE m_cut AS
  SELECT loan_id, t, dq, bap, zb, modflag FROM m WHERE t <= {s}
  UNION ALL SELECT loan_id, t, NULL, NULL, NULL, NULL FROM m WHERE t > {s}""")  # future months: keep rows, blank values
a = con.execute(f"SELECT loan_id, r1, r2, r3, r4, r5 FROM ({snapshot_sql(s, 'm_cut')}) ORDER BY loan_id").df()
b = con.execute(f"SELECT loan_id, r1, r2, r3, r4, r5 FROM snap WHERE s = {s} ORDER BY loan_id").df()
print("loans:", len(a), "| identical rule values:", a.equals(b))'''),
("md", "## Loans and defaults per release"),
("code", r'''per = con.execute("""SELECT s, count(*) AS loans, sum(y::INT)::INT AS defaults_next_12m,
  round(100*avg(y::INT), 2) AS rate_pct,
  round(100*sum((y AND current_now)::INT) / sum(y::INT), 1) AS defaults_from_current_pct
  FROM flags GROUP BY s ORDER BY s""").df()
per.insert(0, "release", per.s.map(label)); per.drop(columns="s")'''),
("md", """## Rule results, all 12 releases together

* **flagged_pct:** share of loans on the list. **precision_pct:** share of flagged loans that defaulted. **recall_pct:** share of all defaults that were flagged. **lift:** precision ÷ base rate."""),
("code", r'''RULES = {"r1": "30+ days late now", "r2": "60+ days late now", "r3": "late in last 12 months",
         "r4": "forbearance now or last 6 months", "r5": "modified", "r6": "credit score < 660",
         "r7": "DTI > 45%", "r8": "LTV > 95%", "r9": "any payment trouble (R1/R3/R4)",
         "r10": "R9 or (R6 and R7)", "r11": "high-balance loan"}

def metrics(where="TRUE"):
    rows = []
    for r, name in RULES.items():
        n, pos, fl, tp = con.execute(f"""SELECT count(*), sum(y::INT), sum({r}::INT), sum(({r} AND y)::INT)
                                         FROM flags WHERE {where}""").fetchone()
        base = pos / n
        prec = tp / fl if fl else float("nan")
        rows.append(dict(rule=r.upper(), description=name, flagged_pct=100*fl/n, precision_pct=100*prec,
                         recall_pct=100*tp/pos, lift=prec/base))
    return pd.DataFrame(rows).round({"flagged_pct": 2, "precision_pct": 2, "recall_pct": 1, "lift": 1})

base = con.execute("SELECT avg(y::INT) FROM flags").fetchone()[0]
print(f"base rate: {100*base:.3f}% of loans default in the next 12 months")
pooled = metrics(); pooled'''),
("md", "## By year of release\n\nPrecision and recall for the payment rules in each year. 2019 releases have outcomes in 2020, the start of the pandemic."),
("code", r'''yr = []
for y in (2019, 2020, 2021):
    t = metrics(f"(s-1)//12 = {y}").set_index("rule")
    yr.append(t[["precision_pct", "recall_pct"]].add_prefix(f"{y}_"))
pd.concat(yr, axis=1).loc[["R1", "R2", "R3", "R4", "R6", "R7", "R8", "R9", "R10"]]'''),
("md", "## What the rules miss\n\nDefaults that no payment rule (R9) flagged, and defaults that no rule at all flagged, by year."),
("code", r'''any_rule = " OR ".join(RULES)
miss = con.execute(f"""SELECT (s-1)//12 AS year, sum(y::INT)::INT AS defaults,
  round(100*sum((y AND NOT r9)::INT) / sum(y::INT), 1) AS missed_by_payment_rules_pct,
  round(100*sum((y AND NOT ({any_rule}))::INT) / sum(y::INT), 1) AS missed_by_all_rules_pct
  FROM flags GROUP BY 1 ORDER BY 1""").df()
miss'''),
("md", "## Loans that are current at the release\n\nDelinquency rules (R1, R2) cannot flag these by definition. Only the history and origination rules can."),
("code", r'''cur = metrics("current_now")
print(f"current loans: base rate {100*con.execute('SELECT avg(y::INT) FROM flags WHERE current_now').fetchone()[0]:.3f}%")
cur[cur.rule.isin(["R3", "R4", "R6", "R7", "R8", "R10", "R11"])]'''),
("md", """## Takeaways

1. **Payment rules are strong.** 60+ days late now (R2) flags 0.9% of loans; 35% of them default within a year, 57 times the 0.63% base rate, and they account for half of all defaults. Any payment trouble (R9) flags 4% of loans and catches 69% of defaults (77% in 2021 releases).
2. **Origination thresholds alone are weak.** Credit score below 660, DTI above 45%, LTV above 95% and high balance flag loans that default only 1.5 to 4 times as often as average. Adding a weak-borrower condition to R9 (R10) adds half a point of recall for 0.3% more loans.
3. **2019 releases are different.** Their 12-month outcomes fall in 2020, and 84% of those defaults came from loans with no payment trouble beforehand, so payment rules caught only 16%. This is the pandemic shock, not a typical year.
4. **The gap is loans that are current.** In 2021 releases, payment rules miss 23% of defaults. For current loans (base rate 0.25%), the best rule (R10) has 2% precision and catches 23% of their defaults. A model has to do better than the rules here to be worth adding."""),
("code", r'''pooled.to_csv(f"{OUT}/rules_baseline.csv", index=False)
print("saved", f"{OUT}/rules_baseline.csv")'''),
])

# ---------------------------------------------------------------- 08
nb08 = nb([
("md", """# 08 · Model vs simple rules: default in the next 12 months

**Question:** does a model that uses each loan's history beat the simple rules from notebook 07, **at the same list size**? And can it find defaults among loans that are still paying on time, where delinquency rules can't help?

**Split** (built as if in March 2021, using only outcomes known by then):

| Set | Releases | Outcomes known by |
|---|---|---|
| Train | Mar, Jun, Sep, Dec 2019 | Dec 2020 |
| Validation (choose regularization, calibrate) | Mar 2020 | Mar 2021 |
| Test | Mar, Jun, Sep, Dec 2021 | Dec 2022 |

Same loans, outcome and default definition as notebook 07. **Caveat:** training outcomes fall in 2020; most of those defaults came from loans with a clean payment history (the pandemic shock), so the model learns from an unusual year.

**Models**
* **L (behavioral):** logistic regression on origination features plus payment history, forbearance, modification, loan age and rate change.
* **O (origination only):** the same model without anything that changes after closing. It shows what payment history adds.

**Features used** (all known at the release month): payment history from field 40 (months late now, months late in the last 6 and 12, months since last late payment, ever late); forbearance from field 102 (now, last 6 months, ever, months since it ended); modified (42); loan age (16); current rate minus original rate (9, 8); lower of borrower and co-borrower credit score (24, 25), has co-borrower, number of borrowers (22); DTI (23); LTV (20); combined LTV (21); original rate (8); loan amount (10); term (13); units (29); MI % (34, blank = no MI); high balance (87); purpose, occupancy, property type, channel, first-time buyer, special program, state (27, 30, 28, 4, 26, 79, 31).

**Left out:** current balance (12) is reported as 0 for about the first 6 months of every loan, and most 2019 training loans are that young, so a paid-down share would mostly encode loan age. Amortization type and prepayment penalty have one value in these files. Economic data is a later, separate test."""),
("code", SETUP),
("code", r'''import time
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.impute import SimpleImputer
from sklearn.metrics import roc_auc_score, average_precision_score, brier_score_loss
t0 = time.time()
con.execute(f"""CREATE OR REPLACE TABLE m AS SELECT f2 AS loan_id,
  try_cast(substr(f3,3,4) AS INT)*12 + try_cast(substr(f3,1,2) AS INT) AS t,
  try_cast(f40 AS INT) AS dq, f102 AS bap, f44 AS zb, f42 AS modflag,
  try_cast(f16 AS INT) AS age, try_cast(f9 AS DOUBLE) AS cur_rate
  FROM read_parquet('{DATA}/*_sample.parquet')""")
con.execute(f"""CREATE OR REPLACE TABLE orig AS SELECT f2 AS loan_id,
  least(try_cast(f24 AS INT), coalesce(try_cast(f25 AS INT), 9999)) AS min_score,
  (coalesce(trim(f25),'') <> '')::INT AS has_cob, try_cast(f22 AS DOUBLE) AS n_borrowers,
  try_cast(f23 AS DOUBLE) AS dti, try_cast(f20 AS DOUBLE) AS ltv, try_cast(f21 AS DOUBLE) AS cltv,
  try_cast(f8 AS DOUBLE) AS orig_rate, ln(try_cast(f10 AS DOUBLE)) AS log_upb,
  try_cast(f13 AS DOUBLE) AS term, try_cast(f29 AS DOUBLE) AS units,
  coalesce(try_cast(f34 AS DOUBLE), 0) AS mi_pct, (f87 = 'Y')::INT AS high_balance,
  f27 AS purpose, f30 AS occ, f28 AS ptype, f4 AS channel, f26 AS fthb, f79 AS special, f31 AS state
  FROM read_parquet('{DATA}/*_sample.parquet')
  QUALIFY row_number() OVER (PARTITION BY f2 ORDER BY substr(f3,3,4)||substr(f3,1,2)) = 1""")
print(f"tables built ({time.time()-t0:.0f}s)")'''),
("code", r'''TRAIN = [2019*12 + mo for mo in (3, 6, 9, 12)]
VALID = [2020*12 + 3]
TEST = [2021*12 + mo for mo in (3, 6, 9, 12)]
label = lambda s: f"{(s-1)//12}-{(s-1)%12+1:02d}"

def features_sql(s, src="m"):
    """Eligible loans at release month s: features from months <= s, outcome from months s+1..s+12."""
    return f"""
    WITH h AS (SELECT * FROM {src} WHERE t <= {s} + 12),
    now AS (SELECT loan_id, coalesce(dq,0) AS dq_now, (bap = 'F')::INT AS forb_now,
                   (coalesce(modflag,'') = 'Y')::INT AS modified, age, cur_rate
            FROM h WHERE t = {s} AND coalesce(zb,'') = ''
              AND NOT (coalesce(dq,0) >= 3 AND coalesce(bap,'') <> 'F')),
    past AS (SELECT loan_id,
      sum((t > {s}-6  AND dq >= 1)::INT)  AS late_6m,
      sum((t > {s}-12 AND dq >= 1)::INT)  AS late_12m,
      max(CASE WHEN dq >= 1 THEN t END)   AS last_late_t,
      max(CASE WHEN bap = 'F' THEN t END) AS last_forb_t
      FROM h WHERE t <= {s} GROUP BY loan_id),
    fut AS (SELECT loan_id, bool_or((dq >= 3 AND coalesce(bap,'') <> 'F')
                                    OR zb IN ('02','03','09','15')) AS y
            FROM h WHERE t > {s} GROUP BY loan_id)
    SELECT {s} AS s, now.loan_id, coalesce(fut.y, false)::INT AS y,
      now.dq_now, now.forb_now, now.modified, now.age, now.cur_rate,
      past.late_6m, past.late_12m,
      (past.last_late_t IS NOT NULL)::INT AS ever_late,
      least(coalesce({s} - past.last_late_t, 36), 36) AS months_since_late,
      (past.last_forb_t IS NOT NULL)::INT AS ever_forb,
      least(coalesce({s} - past.last_forb_t, 36), 36) AS months_since_forb,
      (past.last_forb_t > {s} - 6)::INT AS forb_6m
    FROM now JOIN past USING (loan_id) LEFT JOIN fut USING (loan_id)"""

snaps = TRAIN + VALID + TEST
con.execute(f"CREATE OR REPLACE TABLE feat AS {features_sql(snaps[0])}")
for s in snaps[1:]:
    con.execute(f"INSERT INTO feat {features_sql(s)}")
con.execute("CREATE OR REPLACE TABLE feat AS SELECT * FROM feat JOIN orig USING (loan_id)")
counts = con.execute("SELECT s, count(*) AS loans, sum(y)::INT AS defaults FROM feat GROUP BY s ORDER BY s").df()
counts.insert(0, "release", counts.s.map(label)); print(f"({time.time()-t0:.0f}s)"); counts.drop(columns="s")'''),
("md", "## Check: features use only data up to the release\n\nRebuild March 2021 (a test release) with every value after that month blanked. Features must match exactly; only the outcome may change."),
("code", r'''s = TEST[0]
con.execute(f"""CREATE OR REPLACE TEMP TABLE m_cut AS
  SELECT * FROM m WHERE t <= {s}
  UNION ALL SELECT loan_id, t, NULL, NULL, NULL, NULL, NULL, NULL FROM m WHERE t > {s}""")
cols = "loan_id, dq_now, forb_now, modified, age, cur_rate, late_6m, late_12m, ever_late, months_since_late, ever_forb, months_since_forb, forb_6m"
a = con.execute(f"SELECT {cols} FROM ({features_sql(s, 'm_cut')}) ORDER BY loan_id").df()
b = con.execute(f"SELECT {cols} FROM feat WHERE s = {s} ORDER BY loan_id").df()
print("loans:", len(a), "| identical features:", a.equals(b))'''),
("code", r'''NUM_O = ["min_score", "has_cob", "n_borrowers", "dti", "ltv", "cltv", "orig_rate", "log_upb", "term",
         "units", "mi_pct", "high_balance"]
NUM_B = ["dq1", "dq2", "forb_now", "forb_6m", "ever_forb", "months_since_forb", "modified", "age", "rate_change",
         "late_6m", "late_12m", "ever_late", "months_since_late"]
CATS = ["purpose", "occ", "ptype", "channel", "fthb", "special", "state"]
train_df = con.execute(f"SELECT * FROM feat WHERE s IN ({','.join(map(str, TRAIN))})").df()
LEVELS = {c: sorted(train_df[c].dropna().unique()) for c in CATS}

def design(df, num):
    df = df.assign(dq1=(df.dq_now == 1).astype(float), dq2=(df.dq_now == 2).astype(float),
                   rate_change=df.cur_rate - df.orig_rate)
    X = df[num].astype("float32")
    dummies = [pd.get_dummies(pd.Categorical(df[c].where(df[c].isin(LEVELS[c])), categories=LEVELS[c]),
                              prefix=c, dtype="float32") for c in CATS]   # codes unseen in training -> all zeros
    return pd.concat([X.reset_index(drop=True)] + dummies, axis=1)

def fetch(snaps):
    return con.execute(f"SELECT * FROM feat WHERE s IN ({','.join(map(str, snaps))})").df()

valid_df = fetch(VALID)
models = {}
for name, num in [("L", NUM_O + NUM_B), ("O", NUM_O)]:
    Xtr, Xva = design(train_df, num), design(valid_df, num)
    best = None
    for C in (0.01, 0.1, 1.0):
        m_ = make_pipeline(SimpleImputer(strategy="median"), StandardScaler(),
                           LogisticRegression(C=C, max_iter=3000)).fit(Xtr, train_df.y)
        ap = average_precision_score(valid_df.y, m_.predict_proba(Xva)[:, 1])
        print(f"{name}  C={C:<5} validation PR-AUC={ap:.4f}")
        if best is None or ap > best[0]: best = (ap, C, m_)
    # Calibration on the validation release (Platt scaling on the log-odds)
    p_va = np.clip(best[2].predict_proba(Xva)[:, 1], 1e-6, 1 - 1e-6)
    cal = LogisticRegression().fit(np.log(p_va / (1 - p_va)).reshape(-1, 1), valid_df.y)
    models[name] = dict(model=best[2], C=best[1], num=num, cal=cal, features=list(Xtr.columns))
    print(f"{name}: chose C={best[1]}  ({time.time()-t0:.0f}s)")'''),
("code", r'''# Score the test releases one at a time (keeps memory small).
parts = []
for s in TEST:
    d = fetch([s])
    out = d[["s", "loan_id", "y", "dq_now", "late_12m", "forb_6m", "min_score", "dti"]].copy()
    for name, mm in models.items():
        p = np.clip(mm["model"].predict_proba(design(d, mm["num"]))[:, 1], 1e-6, 1 - 1e-6)
        out[f"p_{name}"] = p
        out[f"pcal_{name}"] = mm["cal"].predict_proba(np.log(p / (1 - p)).reshape(-1, 1))[:, 1]
    parts.append(out)
test = pd.concat(parts, ignore_index=True); del parts
test["current_now"] = test.dq_now == 0
test["R1"] = test.dq_now >= 1
test["R2"] = test.dq_now >= 2
test["R3"] = test.late_12m > 0
test["R4"] = test.forb_6m == 1
test["R9"] = test.R1 | test.R3 | test.R4
test["R10"] = test.R9 | ((test.min_score < 660) & (test.dti > 45))
print(f"test loan-releases: {len(test):,}  defaults: {test.y.sum():,}  ({time.time()-t0:.0f}s)")'''),
("md", "## Overall ranking quality on the 2021 test releases"),
("code", r'''rows = []
for name in models:
    for yr_label, d in [("2021 (all 4 releases)", test)] + [(label(s), test[test.s == s]) for s in TEST]:
        rows.append(dict(model=name, releases=yr_label, AUC=roc_auc_score(d.y, d[f"p_{name}"]),
                         PR_AUC=average_precision_score(d.y, d[f"p_{name}"]), base_rate=d.y.mean()))
pd.DataFrame(rows).round(4)'''),
("md", """## Model vs rules at the same list size

For each rule and each test release, the model gets a list of the same length as the rule's list (its highest-scoring loans). Results are summed over the four 2021 releases. **precision:** share of the list that defaulted. **recall:** share of all defaults on the list."""),
("code", r'''def same_size(df, rules, score):
    rows = []
    for r in rules:
        tp_rule = tp_model = n_list = 0
        for s, d in df.groupby("s"):
            k = int(d[r].sum())
            n_list += k
            tp_rule += int((d[r] & (d.y == 1)).sum())
            tp_model += int(d.nlargest(k, score).y.sum()) if k else 0
        pos = int(df.y.sum())
        rows.append(dict(rule=r, list_pct=100*n_list/len(df), rule_precision=100*tp_rule/n_list,
                         model_precision=100*tp_model/n_list, rule_recall=100*tp_rule/pos,
                         model_recall=100*tp_model/pos))
    return pd.DataFrame(rows).round(2)

print("Model L (behavioral)"); display(same_size(test, ["R2", "R1", "R4", "R3", "R9", "R10"], "p_L"))
print("Model O (origination only)"); display(same_size(test, ["R2", "R1", "R9"], "p_O"))'''),
("md", """## Loans that are current at the release

Delinquency rules (R1, R2) can't flag these. The comparison uses the rules that can (R3, R4, R10), restricted to current loans, against the model's top-ranked current loans at the same list size."""),
("code", r'''cur = test[test.current_now].copy()
print(f"current loan-releases: {len(cur):,}  defaults: {cur.y.sum():,}  base rate {100*cur.y.mean():.3f}%  "
      f"({100*cur.y.sum()/test.y.sum():.1f}% of all test defaults)")
print(f"AUC among current loans  L: {roc_auc_score(cur.y, cur.p_L):.4f}   O: {roc_auc_score(cur.y, cur.p_O):.4f}")
same_size(cur, ["R4", "R3", "R10"], "p_L")'''),
("code", r'''# Fixed short lists among current loans: top 1% and top 5% by model score, per release, summed.
rows = []
for frac in (0.01, 0.05):
    for name in models:
        tp = n = 0
        for s, d in cur.groupby("s"):
            k = int(round(frac * len(d))); n += k; tp += int(d.nlargest(k, f"p_{name}").y.sum())
        rows.append(dict(list=f"top {int(frac*100)}% of current loans", model=name, precision_pct=100*tp/n,
                         recall_pct=100*tp/cur.y.sum(), lift=(tp/n)/cur.y.mean()))
pd.DataFrame(rows).round(2)'''),
("md", "## Calibration\n\nRaw probabilities reflect the training years. The calibrated scores are adjusted on the March 2020 validation release. Mean predicted vs actual on the 2021 test releases:"),
("code", r'''pd.DataFrame([dict(model=n, actual_rate=test.y.mean(), mean_raw=test[f"p_{n}"].mean(), mean_calibrated=test[f"pcal_{n}"].mean(),
                   brier_raw=brier_score_loss(test.y, test[f"p_{n}"]), brier_calibrated=brier_score_loss(test.y, test[f"pcal_{n}"]))
              for n in models]).round(5)'''),
("md", "## Strongest drivers in model L\n\nStandardized coefficients (effect of one standard deviation). Positive means higher default risk."),
("code", r'''lr = models["L"]["model"][-1]
coef = pd.Series(lr.coef_[0], index=models["L"]["features"])
display(coef.reindex(coef.abs().sort_values(ascending=False).index).head(15).round(3).to_frame("coefficient"))
print("Payment-history and forbearance features:")
coef[NUM_B].round(3).to_frame("coefficient")'''),
("md", """## Takeaways

1. **Overall ranking looks good, but the rules still win.** Model L has AUC 0.85 on the 2021 releases. At the same list size, though, it does not beat the payment rules: at the size of the "any payment trouble" list (R9, 3.8% of loans), the rule catches 77% of defaults and the model 69%. It roughly ties only with the forbearance rule (R4).
2. **On loans that are current, the model is worse than the rules.** At the size of R10's list among current loans, the rule's list has 1.9% defaults and the model's 1.0%. The behavioral model also ranks current loans worse than the origination-only model (AUC 0.64 vs 0.78).
3. **Why: it learned from the pandemic year.** Training outcomes fall in 2020, when 84% of defaults came from loans with a clean payment history. So the model gives payment history little weight (its coefficients are small next to credit score's, see above) and leans on patterns specific to 2020, such as state and loan age. It also could not learn forbearance at all: field 102 is blank in 2019, so the forbearance features are almost always zero in training, while forbearance (R4) is a strong signal in 2021. In 2021, delinquency is again the dominant signal.
4. **Calibration has the same problem.** Calibrating on March 2020 (1.07% default rate) pushes the average prediction to 1.23%, against an actual 0.51%.
5. **What this does and doesn't show.** With this split, simple rules beat the model. It doesn't show that a model can't help: it shows that a model trained only on the 2020 shock doesn't carry over to 2021. The next check is the post-pandemic period (train on 2021–2022 releases, test on 2024)."""),
("code", r'''summary = pd.concat([same_size(test, ["R2", "R1", "R4", "R3", "R9", "R10"], "p_L").assign(subset="all loans"),
                     same_size(cur, ["R4", "R3", "R10"], "p_L").assign(subset="current loans")])
summary.to_csv(f"{OUT}/model_vs_rules.csv", index=False)
print("saved", f"{OUT}/model_vs_rules.csv", f"({time.time()-t0:.0f}s)")'''),
])

nb09 = nb([
("md", """# 09 · Model vs simple rules after the pandemic: test on 2024

Notebook 08 trained on the 2019 releases, so the model learned from the 2020 shock. Here the same comparison runs entirely after the pandemic.

**Split** (built as if in March 2024, using only outcomes known by then):

| Set | Releases | Outcomes known by |
|---|---|---|
| Train | Mar, Jun, Sep, Dec 2021 and 2022 (8 releases) | Dec 2023 |
| Validation (choose regularization, calibrate) | Mar 2023 | Mar 2024 |
| Test | Mar, Jun, Sep, Dec 2024 | Dec 2025 |

**Loans:** all 24 acquisition quarters we have, 2019 Q1 – 2024 Q4 (20% samples). Loans that started before 2019 are not in our files; by 2024 they are a small, old part of the book. Results are also shown separately for older loans (started 2019–2021) and newer loans (started 2022–2024, at 4–7% rates).

**Same as notebook 08:** default definition, eligibility, the two models (L behavioral, O origination only), features, rules and the same-list-size comparison. One difference: forbearance (field 102) is filled in every month from 2021, so this time the model can learn it.

**Training sample:** the 8 training releases hold about 14 million loan-releases. To keep the fit fast, the model trains on a fixed 1-in-8 sample of loans (whole loans, chosen by hash, so the default rate is unchanged). Validation and test use every loan."""),
("code", SETUP),
("code", r'''import time
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.impute import SimpleImputer
from sklearn.metrics import roc_auc_score, average_precision_score, brier_score_loss
t0 = time.time()
con.execute(f"""CREATE OR REPLACE TABLE m AS SELECT f2 AS loan_id,
  try_cast(substr(f3,3,4) AS INT)*12 + try_cast(substr(f3,1,2) AS INT) AS t,
  try_cast(f40 AS INT) AS dq, f102 AS bap, f44 AS zb, f42 AS modflag,
  try_cast(f16 AS INT) AS age, try_cast(f9 AS DOUBLE) AS cur_rate
  FROM read_parquet('{DATA}/*_sample.parquet')""")
con.execute(f"""CREATE OR REPLACE TABLE orig AS SELECT f2 AS loan_id,
  try_cast(regexp_extract(filename, '([0-9]{{4}})Q[0-9]_sample', 1) AS INT) AS start_year,
  least(try_cast(f24 AS INT), coalesce(try_cast(f25 AS INT), 9999)) AS min_score,
  (coalesce(trim(f25),'') <> '')::INT AS has_cob, try_cast(f22 AS DOUBLE) AS n_borrowers,
  try_cast(f23 AS DOUBLE) AS dti, try_cast(f20 AS DOUBLE) AS ltv, try_cast(f21 AS DOUBLE) AS cltv,
  try_cast(f8 AS DOUBLE) AS orig_rate, ln(try_cast(f10 AS DOUBLE)) AS log_upb,
  try_cast(f13 AS DOUBLE) AS term, try_cast(f29 AS DOUBLE) AS units,
  coalesce(try_cast(f34 AS DOUBLE), 0) AS mi_pct, (f87 = 'Y')::INT AS high_balance,
  f27 AS purpose, f30 AS occ, f28 AS ptype, f4 AS channel, f26 AS fthb, f79 AS special, f31 AS state
  FROM read_parquet('{DATA}/*_sample.parquet', filename=true)
  QUALIFY row_number() OVER (PARTITION BY f2 ORDER BY substr(f3,3,4)||substr(f3,1,2)) = 1""")
print(con.execute("SELECT start_year, count(*) AS loans FROM orig GROUP BY 1 ORDER BY 1").df().T)
print(f"tables built ({time.time()-t0:.0f}s)")'''),
("code", r'''TRAIN = [y*12 + mo for y in (2021, 2022) for mo in (3, 6, 9, 12)]
VALID = [2023*12 + 3]
TEST = [2024*12 + mo for mo in (3, 6, 9, 12)]
label = lambda s: f"{(s-1)//12}-{(s-1)%12+1:02d}"
assert max(TEST) + 12 <= 2026*12 + 6, "test outcomes must be inside the data (through June 2026)"

def features_sql(s, src="m"):
    """Eligible loans at release month s: features from months <= s, outcome from months s+1..s+12."""
    return f"""
    WITH h AS (SELECT * FROM {src} WHERE t BETWEEN {s} - 36 AND {s} + 12),
    now AS (SELECT loan_id, coalesce(dq,0) AS dq_now, (bap = 'F')::INT AS forb_now,
                   (coalesce(modflag,'') = 'Y')::INT AS modified, age, cur_rate
            FROM h WHERE t = {s} AND coalesce(zb,'') = ''
              AND NOT (coalesce(dq,0) >= 3 AND coalesce(bap,'') <> 'F')),
    past AS (SELECT loan_id,
      sum((t > {s}-6  AND dq >= 1)::INT)  AS late_6m,
      sum((t > {s}-12 AND dq >= 1)::INT)  AS late_12m,
      max(CASE WHEN dq >= 1 THEN t END)   AS last_late_t,
      max(CASE WHEN bap = 'F' THEN t END) AS last_forb_t
      FROM h WHERE t <= {s} GROUP BY loan_id),
    fut AS (SELECT loan_id, bool_or((dq >= 3 AND coalesce(bap,'') <> 'F')
                                    OR zb IN ('02','03','09','15')) AS y
            FROM h WHERE t > {s} GROUP BY loan_id)
    SELECT {s} AS s, now.loan_id, coalesce(fut.y, false)::INT AS y,
      now.dq_now, now.forb_now, now.modified, now.age, now.cur_rate,
      past.late_6m, past.late_12m,
      (past.last_late_t IS NOT NULL)::INT AS ever_late,
      least(coalesce({s} - past.last_late_t, 36), 36) AS months_since_late,
      (past.last_forb_t IS NOT NULL)::INT AS ever_forb,
      least(coalesce({s} - past.last_forb_t, 36), 36) AS months_since_forb,
      (past.last_forb_t > {s} - 6)::INT AS forb_6m
    FROM now JOIN past USING (loan_id) LEFT JOIN fut USING (loan_id)"""
# Features look back at most 36 months, so every release sees the same window:
# ever_late / ever_forb mean "in the last 3 years", and months_since_* are capped at 36.

snaps = TRAIN + VALID + TEST
con.execute(f"CREATE OR REPLACE TABLE feat AS {features_sql(snaps[0])}")
for s in snaps[1:]:
    con.execute(f"INSERT INTO feat {features_sql(s)}")
con.execute("CREATE OR REPLACE TABLE feat AS SELECT * FROM feat JOIN orig USING (loan_id)")
counts = con.execute("""SELECT s, count(*) AS loans, sum(y)::INT AS defaults,
  round(100*avg(y), 3) AS default_pct,
  round(100*sum(y * (dq_now = 0)::INT) / sum(y), 1) AS pct_defaults_from_current
  FROM feat GROUP BY s ORDER BY s""").df()
counts.insert(0, "set", counts.s.map(lambda s: "train" if s in TRAIN else "valid" if s in VALID else "test"))
counts.insert(1, "release", counts.s.map(label)); print(f"({time.time()-t0:.0f}s)"); counts.drop(columns="s")'''),
("md", "## Check: features use only data up to the release\n\nRebuild March 2024 (the first test release) with every value after that month blanked. Features must match exactly; only the outcome may change."),
("code", r'''s = TEST[0]
con.execute(f"""CREATE OR REPLACE TEMP TABLE m_cut AS
  SELECT * FROM m WHERE t <= {s}
  UNION ALL SELECT loan_id, t, NULL, NULL, NULL, NULL, NULL, NULL FROM m WHERE t > {s}""")
cols = "loan_id, dq_now, forb_now, modified, age, cur_rate, late_6m, late_12m, ever_late, months_since_late, ever_forb, months_since_forb, forb_6m"
a = con.execute(f"SELECT {cols} FROM ({features_sql(s, 'm_cut')}) ORDER BY loan_id").df()
b = con.execute(f"SELECT {cols} FROM feat WHERE s = {s} ORDER BY loan_id").df()
print("loans:", len(a), "| identical features:", a.equals(b))
con.execute("DROP TABLE m_cut")'''),
("code", r'''NUM_O = ["min_score", "has_cob", "n_borrowers", "dti", "ltv", "cltv", "orig_rate", "log_upb", "term",
         "units", "mi_pct", "high_balance"]
NUM_B = ["dq1", "dq2", "forb_now", "forb_6m", "ever_forb", "months_since_forb", "modified", "age", "rate_change",
         "late_6m", "late_12m", "ever_late", "months_since_late"]
CATS = ["purpose", "occ", "ptype", "channel", "fthb", "special", "state"]
train_df = con.execute(f"""SELECT * FROM feat WHERE s IN ({','.join(map(str, TRAIN))})
                           AND hash(loan_id) % 8 = 0""").df()          # 1-in-8 sample of loans
print(f"training rows: {len(train_df):,}  defaults: {train_df.y.sum():,}  rate {100*train_df.y.mean():.3f}%")
LEVELS = {c: sorted(train_df[c].dropna().unique()) for c in CATS}

def design(df, num):
    df = df.assign(dq1=(df.dq_now == 1).astype(float), dq2=(df.dq_now == 2).astype(float),
                   rate_change=df.cur_rate - df.orig_rate)
    X = df[num].astype("float32")
    dummies = [pd.get_dummies(pd.Categorical(df[c].where(df[c].isin(LEVELS[c])), categories=LEVELS[c]),
                              prefix=c, dtype="float32") for c in CATS]   # codes unseen in training -> all zeros
    return pd.concat([X.reset_index(drop=True)] + dummies, axis=1)

def fetch(snaps):
    return con.execute(f"SELECT * FROM feat WHERE s IN ({','.join(map(str, snaps))})").df()

valid_df = fetch(VALID)
models = {}
for name, num in [("L", NUM_O + NUM_B), ("O", NUM_O)]:
    Xtr, Xva = design(train_df, num), design(valid_df, num)
    best = None
    for C in (0.01, 0.1, 1.0):
        m_ = make_pipeline(SimpleImputer(strategy="median"), StandardScaler(),
                           LogisticRegression(C=C, max_iter=3000)).fit(Xtr, train_df.y)
        ap = average_precision_score(valid_df.y, m_.predict_proba(Xva)[:, 1])
        print(f"{name}  C={C:<5} validation PR-AUC={ap:.4f}")
        if best is None or ap > best[0]: best = (ap, C, m_)
    p_va = np.clip(best[2].predict_proba(Xva)[:, 1], 1e-6, 1 - 1e-6)
    cal = LogisticRegression().fit(np.log(p_va / (1 - p_va)).reshape(-1, 1), valid_df.y)
    models[name] = dict(model=best[2], C=best[1], num=num, cal=cal, features=list(Xtr.columns))
    print(f"{name}: chose C={best[1]}  ({time.time()-t0:.0f}s)")
del Xtr, Xva'''),
("code", r'''# Score the test releases one at a time (keeps memory small).
parts = []
for s in TEST:
    d = fetch([s])
    out = d[["s", "loan_id", "y", "start_year", "dq_now", "late_12m", "forb_now", "forb_6m", "months_since_late",
             "min_score", "dti", "ltv", "purpose"]].copy()
    for name, mm in models.items():
        p = np.clip(mm["model"].predict_proba(design(d, mm["num"]))[:, 1], 1e-6, 1 - 1e-6)
        out[f"p_{name}"] = p
        out[f"pcal_{name}"] = mm["cal"].predict_proba(np.log(p / (1 - p)).reshape(-1, 1))[:, 1]
    parts.append(out)
test = pd.concat(parts, ignore_index=True); del parts, d
test["group"] = np.where(test.start_year >= 2022, "newer (started 2022-24)", "older (started 2019-21)")
test["current_now"] = test.dq_now == 0
test["R1"] = test.dq_now >= 1
test["R2"] = test.dq_now >= 2
test["R3"] = test.late_12m > 0
test["R4"] = test.forb_6m == 1
test["R9"] = test.R1 | test.R3 | test.R4
test["R10"] = test.R9 | ((test.min_score < 660) & (test.dti > 45))
# Blank fields (e.g. never in forbearance) give missing values; a missing flag means "not flagged".
for c in ["current_now", "R1", "R2", "R3", "R4", "R9", "R10"]:
    test[c] = test[c].fillna(False).astype(bool)
print("rule flags (share of loan-releases):", test[["R1", "R2", "R3", "R4", "R9", "R10"]].mean().round(4).to_dict())
print(f"test loan-releases: {len(test):,}  defaults: {test.y.sum():,}  ({time.time()-t0:.0f}s)")'''),
("md", "## Overall ranking quality on the 2024 test releases"),
("code", r'''rows = []
subsets = [("all loans", test)] + [(g, d) for g, d in test.groupby("group")] + [(label(s), test[test.s == s]) for s in TEST]
for name in models:
    for lab, d in subsets:
        rows.append(dict(model=name, subset=lab, loans=len(d), defaults=int(d.y.sum()), base_rate_pct=100*d.y.mean(),
                         AUC=roc_auc_score(d.y, d[f"p_{name}"]), PR_AUC=average_precision_score(d.y, d[f"p_{name}"])))
pd.DataFrame(rows).round(4)'''),
("md", """## Model vs rules at the same list size

For each rule and each test release, the model gets a list of the same length as the rule's list (its highest-scoring loans). Results are summed over the four 2024 releases. **precision:** share of the list that defaulted. **recall:** share of all defaults on the list."""),
("code", r'''def same_size(df, rules, score):
    rows = []
    for r in rules:
        tp_rule = tp_model = n_list = 0
        for s, d in df.groupby("s"):
            k = int(d[r].sum())
            n_list += k
            tp_rule += int((d[r] & (d.y == 1)).sum())
            tp_model += int(d.nlargest(k, score).y.sum()) if k else 0
        pos = int(df.y.sum())
        rows.append(dict(rule=r, list_pct=100*n_list/len(df), rule_precision=100*tp_rule/n_list,
                         model_precision=100*tp_model/n_list, rule_recall=100*tp_rule/pos,
                         model_recall=100*tp_model/pos))
    return pd.DataFrame(rows).round(2)

print("Model L (behavioral)"); display(same_size(test, ["R2", "R1", "R4", "R3", "R9", "R10"], "p_L"))
print("Model O (origination only)"); display(same_size(test, ["R2", "R1", "R9"], "p_O"))'''),
("md", "### By loan age group\n\nThe same comparison inside each group (the model's list is drawn from the same group)."),
("code", r'''for g, d in test.groupby("group"):
    print(f"{g}: {len(d):,} loan-releases, {int(d.y.sum()):,} defaults, base rate {100*d.y.mean():.3f}%")
    display(same_size(d, ["R2", "R1", "R4", "R9", "R10"], "p_L"))'''),
("md", """## Loans that are current at the release

Delinquency rules (R1, R2) can't flag these. The comparison uses the rules that can (R3, R4, R10), restricted to current loans, against the model's top-ranked current loans at the same list size."""),
("code", r'''cur = test[test.current_now].copy()
print(f"current loan-releases: {len(cur):,}  defaults: {cur.y.sum():,}  base rate {100*cur.y.mean():.3f}%  "
      f"({100*cur.y.sum()/test.y.sum():.1f}% of all test defaults)")
print(f"AUC among current loans  L: {roc_auc_score(cur.y, cur.p_L):.4f}   O: {roc_auc_score(cur.y, cur.p_O):.4f}")
same_size(cur, ["R4", "R3", "R10"], "p_L")'''),
("code", r'''# Fixed short lists among current loans: top 1% and top 5% by model score, per release, summed.
rows = []
for frac in (0.01, 0.05):
    for name in models:
        tp = n = 0
        for s, d in cur.groupby("s"):
            k = int(round(frac * len(d))); n += k; tp += int(d.nlargest(k, f"p_{name}").y.sum())
        rows.append(dict(list=f"top {int(frac*100)}% of current loans", model=name, precision_pct=100*tp/n,
                         recall_pct=100*tp/cur.y.sum(), lift=(tp/n)/cur.y.mean()))
pd.DataFrame(rows).round(2)'''),
("md", """## Rules plus model

A practical setup: keep the rule list, and add the model's top-ranked **current** loans that no rule flags. Here the add-on is 1% of current loans per release."""),
("code", r'''rows = []
for r in ["R9", "R10"]:
    n_rule = tp_rule = n_add = tp_add = 0
    for s, d in test.groupby("s"):
        flagged = d[r]
        n_rule += int(flagged.sum()); tp_rule += int((flagged & (d.y == 1)).sum())
        pool = d[~flagged & d.current_now]
        k = int(round(0.01 * d.current_now.sum()))
        top = pool.nlargest(k, "p_L"); n_add += k; tp_add += int(top.y.sum())
    pos = int(test.y.sum())
    rows.append(dict(rule=r, rule_list_pct=100*n_rule/len(test), rule_recall=100*tp_rule/pos,
                     added_pct=100*n_add/len(test), added_precision=100*tp_add/max(n_add, 1),
                     combined_recall=100*(tp_rule+tp_add)/pos))
pd.DataFrame(rows).round(2)'''),
("md", """## Loans with no payment trouble

Loans that **no payment rule flags** (not on the R9 list): paying on time now, never late in the last 12 months, no forbearance in the last 6 months. Payment rules can't rank these at all, so this is where a model has to justify itself.

The comparison: the model's top-ranked loans against simple rules built from loan details only, each at the same list size inside this group:

* **S1:** credit score under 660
* **S2:** debt-to-income over 45%
* **S3:** loan-to-value over 95%
* **S4:** S1 and S2 together
* **S5:** purchase or cash-out refinance (not a rate/term refinance)

Model O (origination only) is shown too: if L beats O here, payment history still adds something even for loans with a clean record."""),
("code", r'''clean = test[~test.R9].copy()
clean["S1"] = clean.min_score < 660
clean["S2"] = clean.dti > 45
clean["S3"] = clean.ltv > 95
clean["S4"] = clean.S1 & clean.S2
clean["S5"] = clean.purpose.isin(["P", "C"])
for c in ["S1", "S2", "S3", "S4", "S5"]:
    clean[c] = clean[c].fillna(False).astype(bool)
print(f"loans with no payment trouble: {len(clean):,} loan-releases ({100*len(clean)/len(test):.1f}% of all)")
print(f"their defaults: {int(clean.y.sum()):,} ({100*clean.y.sum()/test.y.sum():.1f}% of all test defaults), "
      f"base rate {100*clean.y.mean():.3f}%")
print(f"AUC inside this group   L: {roc_auc_score(clean.y, clean.p_L):.4f}   O: {roc_auc_score(clean.y, clean.p_O):.4f}")
print("\nModel L vs loan-detail rules, same list size:")
display(same_size(clean, ["S4", "S1", "S3", "S2", "S5"], "p_L"))
print("Model O vs the same rules:")
display(same_size(clean, ["S4", "S1", "S3", "S2"], "p_O"))'''),
("code", r'''# Fixed short lists inside the group: top 0.5%, 1%, 5% by model score, per release, summed.
rows = []
for frac in (0.005, 0.01, 0.05):
    for name in models:
        tp = n = 0
        for s, d in clean.groupby("s"):
            k = int(round(frac * len(d))); n += k; tp += int(d.nlargest(k, f"p_{name}").y.sum())
        rows.append(dict(list=f"top {frac*100:g}% of no-trouble loans", model=name, loans_per_release=n // len(TEST),
                         defaulted_pct=100*tp/n, share_of_group_defaults_pct=100*tp/clean.y.sum(),
                         times_base_rate=(tp/n)/clean.y.mean()))
clean_tbl = pd.DataFrame(rows).round(2)
clean_tbl'''),
("md", """### Model vs a simple score anyone could build

S1–S5 are yes/no flags, so each one is tested at a single list size. A fairer simple competitor ranks every loan, so it works at any list size. Two simple rankings, applied in each release:

* **Credit score:** lowest credit score first.
* **Risk points:** one point each for credit score under 660, DTI over 45% and LTV over 95% (S1 + S2 + S3); most points first, then lowest credit score.

At the same short lists as above (top 0.5%, 1%, 5% of loans with no payment trouble), against models L and O. If the model's lists don't default clearly more often than these, a model isn't needed here."""),
("code", r'''def simple_rank(d, how):
    score = d.min_score.fillna(9999)                      # missing credit score: ranked last
    if how == "credit score":
        return d.assign(_k=score).sort_values("_k", kind="stable")
    pts = d.S1.astype(int) + d.S2.astype(int) + d.S3.astype(int)
    return d.assign(_p=-pts, _k=score).sort_values(["_p", "_k"], kind="stable")

rows = []
for frac in (0.005, 0.01, 0.05):
    for order in ["model L", "model O", "credit score", "risk points"]:
        tp = n = 0
        for s, d in clean.groupby("s"):
            k = int(round(frac * len(d))); n += k
            if order.startswith("model"):
                tp += int(d.nlargest(k, f"p_{order[-1]}").y.sum())
            else:
                tp += int(simple_rank(d, order).head(k).y.sum())
        rows.append(dict(list=f"top {frac*100:g}%", order=order, loans_per_release=n // len(TEST),
                         defaulted_pct=100*tp/n, share_of_group_defaults_pct=100*tp/clean.y.sum(),
                         times_base_rate=(tp/n)/clean.y.mean()))
simple_tbl = pd.DataFrame(rows).round(2)
simple_tbl.to_csv(f"{OUT}/no_trouble_simple_scores_2024.csv", index=False)
simple_tbl'''),
("md", """## Which flagged loans to review first

R9 flags about 3.7% of loans each release (about 82,000 in our 20% sample, so roughly 400,000 in the full book). An analyst team can't review that many, so the order matters. Three ways to order the R9 list, each applied separately in every release:

* **Model:** highest model L score first.
* **Tiers (a simple rule):** 60+ days late first, then 30 days late, then in forbearance now or in the last 6 months, then current but late in the last 12 months. Inside a tier: most recent late payment first, then lowest credit score.
* **No order:** what you'd get reviewing the list in any order (the R9 default rate).

For each review capacity (top 5%, 10%, 25% and 50% of the list): share of reviewed loans that default, and share of the list's defaults found."""),
("code", r'''def tier_order(d):
    dq = d.dq_now.fillna(0).astype(int).to_numpy()
    forb = (d.forb_now.fillna(0).astype(int).to_numpy() == 1) | (d.forb_6m.fillna(0).astype(int).to_numpy() == 1)
    tier = np.select([dq >= 2, dq == 1, forb], [1, 2, 3], 4)
    return d.assign(tier=tier).sort_values(["tier", "months_since_late", "min_score"], kind="stable")

rows = []
for frac in (0.05, 0.10, 0.25, 0.50):
    agg = {"model": [0, 0], "tiers": [0, 0]}; n_rev = 0; tp_list = 0; n_list = 0
    for s, d in test[test.R9].groupby("s"):
        k = int(round(frac * len(d))); n_rev += k; tp_list += int(d.y.sum()); n_list += len(d)
        agg["model"][0] += int(d.nlargest(k, "p_L").y.sum())
        agg["tiers"][0] += int(tier_order(d).head(k).y.sum())
    for name, (tp, _) in agg.items():
        rows.append(dict(review_top=f"{int(frac*100)}% of list", loans_reviewed_per_release=n_rev // len(TEST),
                         order=name, default_rate_pct=100*tp/n_rev, share_of_list_defaults_found_pct=100*tp/tp_list))
    rows.append(dict(review_top=f"{int(frac*100)}% of list", loans_reviewed_per_release=n_rev // len(TEST),
                     order="no order", default_rate_pct=100*tp_list/n_list, share_of_list_defaults_found_pct=100*frac))
order_tbl = pd.DataFrame(rows).round(2)
order_tbl'''),
("code", r'''# How big is each tier, and how often does it default? (all four releases)
t = tier_order(test[test.R9])
t.groupby("tier").agg(loans=("y", "size"), defaults=("y", "sum"), default_rate=("y", "mean"),
                      mean_model_score=("pcal_L", "mean")).assign(
    share_of_list=lambda x: x.loans / x.loans.sum()).round(4)'''),
("md", "## Calibration\n\nRaw probabilities reflect the training years. The calibrated scores are adjusted on the March 2023 validation release. Mean predicted vs actual on the 2024 test releases:"),
("code", r'''pd.DataFrame([dict(model=n, actual_rate=test.y.mean(), mean_raw=test[f"p_{n}"].mean(), mean_calibrated=test[f"pcal_{n}"].mean(),
                   brier_raw=brier_score_loss(test.y, test[f"p_{n}"]), brier_calibrated=brier_score_loss(test.y, test[f"pcal_{n}"]))
              for n in models]).round(5)'''),
("md", "## Strongest drivers in model L\n\nStandardized coefficients (effect of one standard deviation). Positive means higher default risk."),
("code", r'''lr = models["L"]["model"][-1]
coef = pd.Series(lr.coef_[0], index=models["L"]["features"])
display(coef.reindex(coef.abs().sort_values(ascending=False).index).head(15).round(3).to_frame("coefficient"))
print("Payment-history and forbearance features:")
coef[NUM_B].round(3).to_frame("coefficient")'''),
("md", """## Takeaways

1. **After the pandemic, the model roughly ties the rules on the full list.** At the same list size it catches slightly more defaults than R1 (51% vs 48%), R4 (18% vs 15%) and R9 "any payment trouble" (70% vs 69% at 3.7% of loans). The 60+ days late rule (R2) still beats it (25% vs 21%). The pattern is the same for older and newer loans.
2. **The model's clear edge is ranking current loans.** About half of 2024 defaults (52%) come from loans that are current at the release. Among those, model L ranks better than origination data alone (AUC 0.86 vs 0.79). Its top 1% of current loans has 11% defaults and catches 29% of the current-loan defaults (29 times the base rate). At the size of the forbearance rule's list among current loans, the model's list has 25% defaults against the rule's 14%.
3. **Much of that edge is still payment history.** The strongest behavioral feature is months since the last late payment. A loan that was late recently and caught up is the main risk the model ranks well. For loans with no payment trouble at all (no rule flag), adding the model's top-ranked 1% of current loans to the R9 list adds 3.0 points of recall (69% → 72%), at about 2.2% precision.
4. **Calibration works this time.** The calibrated scores average 0.67% against an actual 0.74%, close enough to show as a probability. In notebook 08 they were off by more than double.
5. **Compared with notebook 08:** training on a normal period with forbearance data turns "the rules win" into "the model matches the rules and ranks current loans better." The margins on the full list are small (1–3 points of recall), so the simple rules remain a strong, transparent baseline. The model's practical value is ordering loans within and beyond the rule lists, and giving each one a probability.
6. **Limits:** loans that started before 2019 aren't in our files (a small, old part of the 2024 book). The model trains on a 1-in-8 sample of loans. No economic data is used. The `RuntimeWarning` printed while fitting model O comes from the macOS math library; the scores have no missing values (the AUC calculation would fail otherwise).
7. **Ordering the flagged list matters more than choosing between rules and model.** R9 flags about 82,000 loans per release in our sample (roughly 400,000 in the full book). Reviewing them in a sensible order finds most defaults early: the top quarter of the list holds 65–69% of the list's defaults, against 25% with no order. The simple tier order (60+ days late, then 30 days, then forbearance, then recently late) is best for the first 5–10% of the list (67% vs 58% of reviewed loans default at the top 5%). The model is better from about the top quarter down (69% vs 65% of the list's defaults found at 25%; 89% vs 86% at 50%). At the top quarter the tier order is still working through the 30-days-late loans, with only credit score to sort them; the model picks the riskier ones first and pulls a few very risky caught-up loans ahead of them. The gap (about 425 more defaults found per release, out of 11,400 on the list) is far larger than sampling noise, but it is one test year. A combination (tiers 1–2 first, then the model's order) is untested.
8. **Loans with no payment trouble: the model beats every simple loan-detail rule.** These are 96% of loans and hold 31% of defaults, at a base rate of 0.24%. At the same list size, the model's list has 1.6 to 2.5 times the default rate of each rule: credit score under 660 (1.0% vs 1.6%), LTV over 95% (0.55% vs 1.35%), DTI over 45% (0.41% vs 0.87%), low score and high DTI together (1.25% vs 2.9%). Its top 0.5% of these loans defaults at 2.7%, 11 times the group's rate. Two caveats: most of this comes from combining loan details (the origination-only model is nearly as good here: AUC 0.78 vs 0.79), and even the top of this list has far fewer defaults than the payment-rule lists (about 1 in 37 vs 1 in 7 for R9), so it suits lighter-touch monitoring rather than full review."""),
("code", r'''summary = pd.concat([same_size(test, ["R2", "R1", "R4", "R3", "R9", "R10"], "p_L").assign(subset="all loans"),
                     same_size(cur, ["R4", "R3", "R10"], "p_L").assign(subset="current loans")]
                    + [same_size(d, ["R2", "R1", "R4", "R9", "R10"], "p_L").assign(subset=g) for g, d in test.groupby("group")])
summary.to_csv(f"{OUT}/model_vs_rules_2024.csv", index=False)
order_tbl.to_csv(f"{OUT}/review_order_2024.csv", index=False)
pd.concat([same_size(clean, ["S4", "S1", "S3", "S2", "S5"], "p_L").assign(model="L"),
           same_size(clean, ["S4", "S1", "S3", "S2"], "p_O").assign(model="O")]).to_csv(
    f"{OUT}/no_trouble_loans_2024.csv", index=False)
print("saved", f"{OUT}/model_vs_rules_2024.csv", f"({time.time()-t0:.0f}s)")'''),
])

import sys
ALL = [("01_ingestion_and_sampling", nb01), ("02_schema_and_data_quality", nb02),
       ("03_default_label", nb03), ("04_context_sources", nb04),
       ("05_models_and_decision_rule", nb05), ("06_eda", nb06), ("07_rules_baseline", nb07),
       ("08_model_vs_rules", nb08), ("09_model_vs_rules_2024", nb09)]
# Optional arguments pick which notebooks to write (e.g. "07"), so executed ones are not overwritten.
wanted = sys.argv[1:]
for name, n in ALL:
    if wanted and not any(name.startswith(w) for w in wanted):
        continue
    nbf.write(n, HERE / f"{name}.ipynb")
    print("wrote", name)
