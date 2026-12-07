import pandas as pd, numpy as np
from sklearn.model_selection import train_test_split
from sklearn.metrics import roc_auc_score
from xgboost import XGBClassifier

d = pd.read_csv("train_2020Q1.csv", dtype={"loan_id": str})
y = d.y.values
num_A = ["orig_rate","orig_upb","term","credit_score","ltv","dti","units","mi_pct"]
cat_A = ["fthb","purpose","ptype","occ","channel","amort","prepay_pen","special"]
groups = {"hmda": (["hmda_denial_rate"], ["hmda_source"]),
          "hpi":  (["hpi_chg"], ["hpi_src"]),
          "ur":   (["ur"], ["ur_src"]),
          "fred": (["fred_spread"], [])}

def build(gs):
    nums, cats = list(num_A), list(cat_A)
    for g in gs:
        nums += groups[g][0]; cats += groups[g][1]
    parts = [d[nums].astype(float).reset_index(drop=True)]
    if cats:
        parts.append(pd.get_dummies(d[cats].astype(str), prefix=cats).astype(float).reset_index(drop=True))
    return pd.concat(parts, axis=1)

def auc(gs, seed=42):
    Xm = build(gs)
    tr, te = train_test_split(np.arange(len(d)), test_size=0.3, stratify=y, random_state=seed)
    m = XGBClassifier(n_estimators=400, learning_rate=0.05, max_depth=4, subsample=0.8,
                      colsample_bytree=0.8, eval_metric="logloss", random_state=seed)
    m.fit(Xm.iloc[tr], y[tr])
    return roc_auc_score(y[te], m.predict_proba(Xm.iloc[te])[:, 1])

ALL = list(groups)
print(f"origination only (A):        {auc([]):.4f}")
for g in ALL:
    print(f"A + {g:5s} only:              {auc([g]):.4f}")
print(f"full economic (B):           {auc(ALL):.4f}")
for g in ALL:
    rest = [x for x in ALL if x != g]
    print(f"B minus {g:5s}:               {auc(rest):.4f}")

print("\nB minus A across three splits (seed 1, 2, 3):")
for s in (1, 2, 3):
    print(f"  seed {s}: gain {auc(ALL, s) - auc([], s):+.4f}")
