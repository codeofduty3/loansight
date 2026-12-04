import duckdb, pandas as pd, numpy as np, shap
from sklearn.model_selection import train_test_split
from sklearn.metrics import roc_auc_score, log_loss, brier_score_loss
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.impute import SimpleImputer
from xgboost import XGBClassifier

LAG = 2
for f in ["bls_state_unemp.csv", "bls_metro_unemp.csv", "hmda_features_2020Q1.csv",
          "hpi_multid_parent.tsv", "hpi_po_metro_mapped.txt", "hpi_po_state.txt",
          "fred_mortgage30_monthly_clean.csv", "2020Q1.csv"]:
    open(f).close()

con = duckdb.connect()
con.execute("SET memory_limit='8GB'")
cols = {f"f{i}": "VARCHAR" for i in range(1, 115)}
con.execute(f"""CREATE VIEW perf AS SELECT * FROM read_csv('2020Q1.csv', delim='|',
  header=false, columns={cols}, all_varchar=true)""")

# 1. Label
con.execute("""CREATE VIEW ev AS SELECT f2 AS loan_id, f40, f44, f102,
  (try_cast(substr(f3,3,4) AS INT)*12+try_cast(substr(f3,1,2) AS INT))
  -(try_cast(substr(f15,3,4) AS INT)*12+try_cast(substr(f15,1,2) AS INT))+1 AS age
  FROM perf""")
con.execute("""CREATE TABLE lab AS SELECT loan_id, max(age) AS maxage,
  coalesce(bool_or((try_cast(f40 AS INT)>=3 AND coalesce(f102,'')<>'F' AND age<=36)
        OR (f44 IN ('02','03','09','15') AND age<=36)), false) AS def36,
  coalesce(bool_or(f44='01' AND age<=36), false) AS pre36,
  coalesce(bool_or(f44 IN ('06','16','96') AND age<=36), false) AS nd36
  FROM ev GROUP BY loan_id""")

# 2. Origination features
con.execute("""CREATE TABLE orig AS SELECT f2 AS loan_id,
  try_cast(f8 AS DOUBLE) AS orig_rate, try_cast(f10 AS DOUBLE) AS orig_upb,
  try_cast(f13 AS DOUBLE) AS term, try_cast(f24 AS DOUBLE) AS credit_score,
  try_cast(f20 AS DOUBLE) AS ltv, try_cast(f23 AS DOUBLE) AS dti,
  f26 AS fthb, f27 AS purpose, f28 AS ptype, try_cast(f29 AS DOUBLE) AS units,
  f30 AS occ, f31 AS state, lpad(trim(f32),5,'0') AS msa, f4 AS channel,
  try_cast(f34 AS DOUBLE) AS mi_pct, f35 AS amort, f36 AS prepay_pen, f79 AS special,
  substr(f14,3,4)||'-'||substr(f14,1,2) AS orig_month,
  try_cast(substr(f14,3,4) AS INT)*12+try_cast(substr(f14,1,2) AS INT)-1 AS om,
  try_cast(substr(f14,3,4) AS INT)*4+(try_cast(substr(f14,1,2) AS INT)-1)//3 AS yq
  FROM perf QUALIFY row_number() OVER (PARTITION BY f2 ORDER BY f3)=1""")

# 3. HPI (source tiers; quarterly; lag applied)
opts = "delim='\\t', header=true, all_varchar=true"
con.execute(f"""CREATE TABLE geo_q AS
  SELECT 'M' AS src, lpad(cbsa,5,'0') AS key,
         try_cast(yr AS INT)*4+try_cast(qtr AS INT)-1 AS yq, try_cast(index_nsa AS DOUBLE) AS idx
  FROM read_csv('hpi_multid_parent.tsv', {opts})
  UNION ALL
  SELECT 'P', lpad(cbsa,5,'0'), try_cast(yr AS INT)*4+try_cast(qtr AS INT)-1,
         try_cast(index_nsa AS DOUBLE)
  FROM read_csv('hpi_po_metro_mapped.txt', {opts}) WHERE metro_name NOT LIKE '%(MSAD)%'
  UNION ALL
  SELECT 'S', state, try_cast(yr AS INT)*4+try_cast(qtr AS INT)-1, try_cast(indx_nsa AS DOUBLE)
  FROM read_csv('hpi_po_state.txt', {opts})""")
con.execute("""CREATE TABLE msrc AS SELECT key AS msa,
  CASE WHEN bool_or(src='M') THEN 'M' ELSE 'P' END AS src
  FROM geo_q WHERE src IN ('M','P') GROUP BY key""")
con.execute(f"""CREATE TABLE hpi AS
  WITH k AS (SELECT o.loan_id, o.yq, coalesce(m.src,'S') AS src, coalesce(m.msa,o.state) AS key
             FROM orig o LEFT JOIN msrc m ON m.msa=o.msa)
  SELECT k.loan_id, k.src AS hpi_src,
         100.0*(max(CASE WHEN q.yq=k.yq-{LAG} THEN q.idx END)
              / max(CASE WHEN q.yq=k.yq-{LAG}-4 THEN q.idx END) - 1) AS hpi_chg
  FROM k LEFT JOIN geo_q q ON q.src=k.src AND q.key=k.key
         AND q.yq IN (k.yq-{LAG}, k.yq-{LAG}-4)
  GROUP BY k.loan_id, k.src""")

# 4. BLS, one-month lag
con.execute("""CREATE TABLE ur_m AS SELECT CASE WHEN cbsa='17410' THEN '17460' ELSE cbsa END AS msa,
  try_cast(year AS INT)*12+try_cast(month AS INT)-1 AS m, try_cast(value AS DOUBLE) AS ur
  FROM read_csv('bls_metro_unemp.csv', header=true, all_varchar=true)
  WHERE try_cast(value AS DOUBLE) IS NOT NULL""")
con.execute("""CREATE TABLE ur_s AS SELECT st,
  try_cast(year AS INT)*12+try_cast(month AS INT)-1 AS m, try_cast(value AS DOUBLE) AS ur
  FROM read_csv('bls_state_unemp.csv', header=true, all_varchar=true)
  WHERE try_cast(value AS DOUBLE) IS NOT NULL""")

# 5. FRED spread
con.execute("""CREATE TABLE fred AS SELECT month, try_cast(mortgage_rate_30y AS DOUBLE) AS mkt
  FROM read_csv('fred_mortgage30_monthly_clean.csv', header=true, all_varchar=true)""")
con.execute("""CREATE TABLE econ AS SELECT o.loan_id, h.hpi_src, h.hpi_chg,
  coalesce(um.ur, us.ur) AS ur,
  CASE WHEN um.ur IS NOT NULL THEN 'metro' WHEN us.ur IS NOT NULL THEN 'state' ELSE 'none' END AS ur_src,
  o.orig_rate - f.mkt AS fred_spread
  FROM orig o
  LEFT JOIN hpi h ON h.loan_id=o.loan_id
  LEFT JOIN ur_m um ON um.msa=o.msa AND um.m=o.om-1
  LEFT JOIN ur_s us ON us.st=o.state AND us.m=o.om-1
  LEFT JOIN fred f ON f.month=o.orig_month""")

# 6. Assemble, add HMDA, restrict to labeled population
df = con.execute("""SELECT o.*, l.maxage, l.def36, l.pre36, l.nd36,
  e.hpi_src, e.hpi_chg, e.ur, e.ur_src, e.fred_spread
  FROM orig o JOIN lab l USING (loan_id) JOIN econ e USING (loan_id)""").df()
hm = pd.read_csv("hmda_features_2020Q1.csv", dtype={"loan_id": str})
df = df.merge(hm[["loan_id","hmda_denial_rate","hmda_source"]], on="loan_id", how="left")
for c in ["def36","pre36","nd36"]:
    df[c] = df[c].fillna(False).astype(bool)
pop = df.def36 | ((df.maxage >= 36) & ~df.pre36 & ~df.nd36)
d = df[pop].copy().reset_index(drop=True)
d["y"] = d.def36.astype(int)
d.to_csv("train_2020Q1.csv", index=False)
print(f"labeled population: {len(d):,}  defaults: {d.y.sum():,}  rate: {100*d.y.mean():.2f}%")

# 7. Features
num_A = ["orig_rate","orig_upb","term","credit_score","ltv","dti","units","mi_pct"]
cat_A = ["fthb","purpose","ptype","occ","channel","amort","prepay_pen","special"]
num_E = ["hpi_chg","ur","fred_spread","hmda_denial_rate"]
cat_E = ["hpi_src","ur_src","hmda_source"]
def X(frame, nums, cats):
    dummies = pd.get_dummies(frame[cats].astype(str), prefix=cats).astype(float)
    return pd.concat([frame[nums].astype(float).reset_index(drop=True),
                      dummies.reset_index(drop=True)], axis=1)
XA = X(d, num_A, cat_A)
XB = X(d, num_A + num_E, cat_A + cat_E)
y = d.y.values

# 8. Same rows for all three models
tr, te = train_test_split(np.arange(len(d)), test_size=0.3, stratify=y, random_state=42)
yt = y[te]

def fit_lr(Xm):
    m = make_pipeline(SimpleImputer(strategy="median"), StandardScaler(),
                      LogisticRegression(max_iter=2000))
    m.fit(Xm.iloc[tr], y[tr]); return m.predict_proba(Xm.iloc[te])[:, 1]
def fit_xgb(Xm):
    m = XGBClassifier(n_estimators=400, learning_rate=0.05, max_depth=4,
                      subsample=0.8, colsample_bytree=0.8, eval_metric="logloss", random_state=42)
    m.fit(Xm.iloc[tr], y[tr]); return m, m.predict_proba(Xm.iloc[te])[:, 1]

p0 = fit_lr(XA)
mA, pA = fit_xgb(XA)
mB, pB = fit_xgb(XB)

def row(name, p):
    return f"{name:34s} AUC={roc_auc_score(yt,p):.4f}  logloss={log_loss(yt,p):.4f}  brier={brier_score_loss(yt,p):.4f}"
print(f"\nholdout n={len(te):,}  defaults={yt.sum():,}")
print(row("Model 0 logistic (origination)", p0))
print(row("Model A xgboost (origination)", pA))
print(row("Model B xgboost (+ economic)", pB))

rng = np.random.default_rng(42)
def boot(p1, p2):
    out = []
    for _ in range(500):
        b = rng.integers(0, len(te), len(te))
        if yt[b].min() == yt[b].max(): continue
        out.append(roc_auc_score(yt[b], p1[b]) - roc_auc_score(yt[b], p2[b]))
    return np.percentile(out, [2.5, 97.5])
lo, hi = boot(pB, pA)
gain = roc_auc_score(yt, pB) - roc_auc_score(yt, pA)
print(f"\nAUC gain B minus A: {gain:+.4f}  95% CI [{lo:+.4f}, {hi:+.4f}]")
print("decision (gain >= 0.005 and CI excludes 0):",
      "KEEP economic features" if (gain >= 0.005 and lo > 0) else "DO NOT KEEP")
print(f"A minus logistic baseline: {roc_auc_score(yt,pA)-roc_auc_score(yt,p0):+.4f}")

# 9. SHAP drivers for Model B
sample = XB.iloc[te[:3000]]
sv = shap.TreeExplainer(mB).shap_values(sample)
imp = pd.Series(np.abs(sv).mean(axis=0), index=XB.columns).sort_values(ascending=False)
print("\nModel B top 15 drivers (mean |SHAP|):")
print(imp.head(15).round(4).to_string())
