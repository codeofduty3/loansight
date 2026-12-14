"""Review-queue cuts: `L43` against `L_trouble_v2` and the r2 rule order (20% sample, 14 releases).

Same cuts and interval as risk/analysis/queue_v2_r2/analyst_cuts.py: the sample's top K stands in for
the full data's top N = 5K; defaults in the top K, summed over March 2022 - June 2025; 95% bootstrap
interval of the difference, resampling the loans in one top K but not the other within each release
(2,000 draws, seed 0). `L_trouble_v2` and r2 come from the 2026-12-11 scores; `L43` from queue_l43.py.

    risk/.venv/bin/python risk/analysis/lasso_stability/queue_l43_cuts.py \
        > risk/analysis/lasso_stability/queue_l43_results.txt
"""

import os

import numpy as np
import pandas as pd

V2 = os.path.expanduser(
    os.environ.get("LOANSIGHT_SCORES", "~/fannie_raw/analysis/scores_v2_r2_2026-12-11.parquet")
)
L43 = os.path.expanduser(
    os.environ.get("LOANSIGHT_SCORES_L43", "~/fannie_raw/analysis/scores_l43_2026-12-13.parquet")
)
KS = {50: 10, 100: 20, 250: 50, 500: 100, 1000: 200}  # full-data N -> sample K
BOOT = 2000
pd.set_option("display.width", 200)

v2 = pd.read_parquet(V2).query("variant == 'L_trouble_v2'")
l43 = pd.read_parquet(L43)
key = ["s", "loan_id"]
wide = v2.drop(columns="variant").rename(columns={"p": "v2"})
wide = wide.merge(
    l43[[*key, "tier", "y", "rules_rank", "p"]].rename(columns={"p": "l43"}), on=key, how="outer"
)
assert wide.l43.notna().all(), "L43 is missing loans the v2 run scored"
assert wide.v2.notna().all(), "v2 is missing loans the L43 run scored"
for c in ("tier", "y", "rules_rank"):
    assert (wide[f"{c}_x"] == wide[f"{c}_y"]).all(), f"{c} differs between the runs"
    wide[c] = wide.pop(f"{c}_x")
    wide.pop(f"{c}_y")
RELEASES = sorted(wide.s.unique())
print(f"{len(wide):,} R9 loan-releases in {len(RELEASES)} releases; both runs score the same loans")
print(
    "Score correlation L43 vs v2 (Spearman, all loans): "
    f"{wide[['l43', 'v2']].corr('spearman').iloc[0, 1]:.4f}"
)


def label(s: int) -> str:
    return f"{(s - 1) // 12}-{(s - 1) % 12 + 1:02d}"


def top(g: pd.DataFrame, by: str, k: int) -> pd.DataFrame:
    if by == "r2":
        return g.sort_values(["rules_rank"]).head(k)
    return g.sort_values([by, "loan_id"], ascending=[False, True]).head(k)


def compare(scope: pd.Series, a: str, b: str, k: int) -> dict:
    """Defaults in a's top k against b's, summed over releases, with the bootstrap interval of a - b."""
    rng = np.random.default_rng(0)
    per_rel, a_only, b_only = [], [], []
    for s in RELEASES:
        g = wide[scope & (wide.s == s)]
        ta, tb = top(g, a, k), top(g, b, k)
        per_rel.append((int(ta.y.sum()), int(tb.y.sum())))
        a_only.append(ta[~ta.loan_id.isin(tb.loan_id)].y.to_numpy())
        b_only.append(tb[~tb.loan_id.isin(ta.loan_id)].y.to_numpy())
    rel = np.array(per_rel)
    diffs = np.zeros(BOOT)
    for x, z in zip(a_only, b_only, strict=True):
        if len(x):
            diffs += rng.choice(x, (BOOT, len(x))).sum(1) - rng.choice(z, (BOOT, len(z))).sum(1)
    lo, hi = np.percentile(diffs, [2.5, 97.5])
    return {
        a: int(rel[:, 0].sum()),
        b: int(rel[:, 1].sum()),
        "diff": int(rel[:, 0].sum() - rel[:, 1].sum()),
        "95% interval": f"{lo:+.0f} to {hi:+.0f}",
        "ahead": int((rel[:, 0] > rel[:, 1]).sum()),
        "behind": int((rel[:, 0] < rel[:, 1]).sum()),
    }


SCOPES = {
    "Tier 1: 60+ days late": wide.tier == 1,
    "Tier 2: 30 days late": wide.tier == 2,
    "Tier 3: forbearance": wide.tier == 3,
    "Tier 4: current, late in last 12 months": wide.tier == 4,
    "Early-stage queue: tiers 2 and 4": wide.tier.isin([2, 4]),
}
PAIRS = [("l43", "v2"), ("l43", "r2"), ("v2", "r2")]

for name, scope in SCOPES.items():
    print(f"\n=== {name} ===")
    for a, b in PAIRS:
        rows = [{"N full": n, "K sample": k, **compare(scope, a, b, k)} for n, k in KS.items()]
        print(f"{a} against {b}, 14 releases summed:")
        print(pd.DataFrame(rows).to_string(index=False))

print("\n=== Rule 0 measure: first 50 of each tier (sample K = 10), tiers 1-4 and 14 releases summed ===")
tot = dict.fromkeys(("r2", "v2", "l43"), 0)
for t in (1, 2, 3, 4):
    g = wide.tier == t
    row = {m: sum(int(top(wide[g & (wide.s == s)], m, 10).y.sum()) for s in RELEASES) for m in tot}
    print(f"  tier {t}: " + ", ".join(f"{m} {n}" for m, n in row.items()))
    tot = {m: tot[m] + row[m] for m in tot}
print("  total: " + ", ".join(f"{m} {n}" for m, n in tot.items()))
for period, keep in (
    ("2020 in training (to 2023-12)", lambda s: s <= 2023 * 12 + 12),
    ("no 2020", lambda s: s > 2023 * 12 + 12),
):
    rel = [s for s in RELEASES if keep(s)]
    sub = wide[wide.s.isin(rel)]
    res = {
        m: sum(
            int(top(sub[(sub.tier == t) & (sub.s == s)], m, 10).y.sum()) for t in (1, 2, 3, 4) for s in rel
        )
        for m in ("r2", "v2", "l43")
    }
    print(f"  {period}, {len(rel)} releases: " + ", ".join(f"{m} {n}" for m, n in res.items()))
