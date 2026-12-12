"""Analyst-sized cuts from the saved scores, as fixed in plan.md before the run."""

import os

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
SCORES = os.path.expanduser(
    os.environ.get("LOANSIGHT_SCORES", "~/fannie_raw/analysis/scores_v2_r2_2026-12-11.parquet")
)
d = pd.read_parquet(SCORES)
RELEASES = sorted(d.s.unique())
KS = {50: 10, 100: 20, 250: 50, 500: 100, 1000: 200}  # full-data N -> sample K
MAIN_N = 250
MODELS = ["L_trouble_v2", "L_trouble", "O_all"]
rng = np.random.default_rng(0)
BOOT = 2000


def label(s: int) -> str:
    return f"{(s - 1) // 12}-{(s - 1) % 12 + 1:02d}"


# One row per loan per release: r2 rank and each model's probability.
wide = d.pivot_table(
    index=["s", "loan_id", "tier", "y", "rules_rank"], columns="variant", values="p"
).reset_index()

SCOPES = {
    "A: tiers 2+4 (early-stage queue)": wide.tier.isin([2, 4]),
    "B: tier 1": wide.tier == 1,
    "B: tier 2": wide.tier == 2,
    "B: tier 3": wide.tier == 3,
    "B: tier 4": wide.tier == 4,
    "C: whole list": wide.tier.between(1, 4),
}


def top(g: pd.DataFrame, by: str, k: int) -> pd.DataFrame:
    if by == "r2":
        return g.sort_values(["rules_rank"]).head(k)
    return g.sort_values([by, "loan_id"], ascending=[False, True]).head(k)


def compare(scope: pd.Series, model: str, k: int) -> dict:
    per_rel, a_only, b_only = [], [], []
    for s in RELEASES:
        g = wide[scope & (wide.s == s)]
        tm, tr = top(g, model, k), top(g, "r2", k)
        per_rel.append((s, len(g), int(tr.y.sum()), int(tm.y.sum())))
        a_only.append(tm[~tm.loan_id.isin(tr.loan_id)].y.to_numpy())
        b_only.append(tr[~tr.loan_id.isin(tm.loan_id)].y.to_numpy())
    rel = pd.DataFrame(per_rel, columns=["s", "n", "r2", "model"])
    diffs = np.zeros(BOOT)
    for a, b in zip(a_only, b_only, strict=True):
        if len(a):
            diffs += rng.choice(a, (BOOT, len(a))).sum(1) - rng.choice(b, (BOOT, len(b))).sum(1)
    lo, hi = np.percentile(diffs, [2.5, 97.5])
    n_loans = k * len(RELEASES)
    return {
        "K": k,
        "loans": n_loans,
        "r2": int(rel.r2.sum()),
        "model": int(rel.model.sum()),
        "r2 /100": round(100 * rel.r2.sum() / n_loans, 1),
        "model /100": round(100 * rel.model.sum() / n_loans, 1),
        "diff": int(rel.model.sum() - rel.r2.sum()),
        "95% interval": f"{lo:+.0f} to {hi:+.0f}",
        "ahead": int((rel.model > rel.r2).sum()),
        "behind": int((rel.model < rel.r2).sum()),
        "_rel": rel,
        "_lo": lo,
    }


print("Scope sizes per release (sample loans, min-max):")
for name, scope in SCOPES.items():
    n = wide[scope].groupby("s").size()
    print(f"  {name}: {n.min():,}-{n.max():,} (full data about x5)")

main = None
for name, scope in SCOPES.items():
    print(f"\n=== {name} ===")
    for model in MODELS if name.startswith(("A", "B: tier 1", "B: tier 2")) else ["L_trouble_v2"]:
        rows = []
        for n_full, k in KS.items():
            r = compare(scope, model, k)
            if name.startswith("A") and model == "L_trouble_v2" and n_full == MAIN_N:
                main = r
            rows.append({"N full": n_full, **{c: v for c, v in r.items() if not c.startswith("_")}})
        print(f"{model} against r2 (14 releases summed):")
        print(pd.DataFrame(rows).to_string(index=False))

print("\n=== Main cut, release by release: A, v2 against r2, top 50 per release (N = 250) ===")
rel = main["_rel"].assign(release=lambda x: x.s.map(label))
print(rel[["release", "n", "r2", "model"]].rename(columns={"model": "v2"}).to_string(index=False))
ok = main["model"] > main["r2"] and main["_lo"] > 0 and main["ahead"] >= 10
print(
    f"\nPass rule: v2 {main['model']} vs r2 {main['r2']} defaults; interval {main['95% interval']}; "
    f"ahead in {main['ahead']} of 14 -> {'PASSES' if ok else 'FAILS'}"
)
