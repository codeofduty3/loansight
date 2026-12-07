import pandas as pd, numpy as np, shap
from sklearn.metrics import roc_auc_score, log_loss, brier_score_loss
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.impute import SimpleImputer
from xgboost import XGBClassifier

df = pd.read_parquet("train_stack.parquet")
d = df[df.in_pop].reset_index(drop=True)
y = d.y.values
train = d.vintage.str.startswith("2019").values
test = ~train
year = d.vintage.str[:4].values
print(f"train (2019): {train.sum():,} loans, rate {100*y[train].mean():.2f}%")
print(f"test (2020-2021): {test.sum():,} loans, rate {100*y[test].mean():.2f}%")

num_A = ["orig_rate","orig_upb","term","credit_score","ltv","dti","units","mi_pct"]
cat_A = ["fthb","purpose","ptype","occ","channel","amort","prepay_pen","special"]
num_E = ["hmda_denial_rate","hpi_chg","ur","fred_spread"]
cat_E = ["hmda_source","hpi_src","ur_src"]

def X(nums, cats):
    dm = pd.get_dummies(d[cats].astype(str), prefix=cats).astype(float)
    dm = dm[sorted(dm.columns)]
    return pd.concat([d[nums].astype(float), dm], axis=1)
XA = X(num_A, cat_A)
XB = X(num_A + num_E, cat_A + cat_E)

def xgb(Xm, seed):
    m = XGBClassifier(n_estimators=400, learning_rate=0.05, max_depth=4, subsample=0.8,
                      colsample_bytree=0.8, eval_metric="logloss", random_state=seed)
    m.fit(Xm[train], y[train]); return m, m.predict_proba(Xm[test])[:, 1]

lr = make_pipeline(SimpleImputer(strategy="median"), StandardScaler(), LogisticRegression(max_iter=2000))
lr.fit(XA[train], y[train]); p0 = lr.predict_proba(XA[test])[:, 1]
yt, yr = y[test], year[test]

def rep(name, p):
    by = "  ".join(f"{yy}: {roc_auc_score(yt[yr==yy], p[yr==yy]):.4f}" for yy in ("2020","2021"))
    return f"{name:30s} AUC={roc_auc_score(yt,p):.4f}  logloss={log_loss(yt,p):.4f}  brier={brier_score_loss(yt,p):.4f}  | {by}"

print("\n" + rep("Model 0 logistic (origination)", p0))
gains = []
for seed in (42, 1, 2):
    mA, pA = xgb(XA, seed); mB, pB = xgb(XB, seed)
    if seed == 42:
        print(rep("Model A xgboost (origination)", pA))
        print(rep("Model B xgboost (+ economic)", pB))
        rng = np.random.default_rng(42); diffs = []
        for _ in range(200):
            b = rng.integers(0, len(yt), len(yt))
            diffs.append(roc_auc_score(yt[b], pB[b]) - roc_auc_score(yt[b], pA[b]))
        lo, hi = np.percentile(diffs, [2.5, 97.5])
        mB42 = mB
    gains.append(roc_auc_score(yt, pB) - roc_auc_score(yt, pA))
    print(f"seed {seed}: AUC gain B minus A {gains[-1]:+.4f}")

keep = min(gains) >= 0.005 and lo > 0
print(f"\nseed-42 gain CI [{lo:+.4f}, {hi:+.4f}]  min gain across seeds {min(gains):+.4f}")
print("decision (gain >= 0.005 on every seed and CI excludes 0):", "KEEP" if keep else "DO NOT KEEP")

sample = XB[test].iloc[:3000]
sv = shap.TreeExplainer(mB42).shap_values(sample)
imp = pd.Series(np.abs(sv).mean(axis=0), index=XB.columns).sort_values(ascending=False)
print("\nModel B top 15 drivers (mean |SHAP|):")
print(imp.head(15).round(4).to_string())
