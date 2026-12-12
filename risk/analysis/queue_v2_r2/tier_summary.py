"""Per-tier queue results, `L_trouble_v2` against the r2 rule order, by training period.

For each tier, the early-stage queue (tiers 2 and 4 together) and each queue size N (loans an analyst
reviews per release on full data; the 20% sample's top N / 5 stands in for it), compares the rule's
top N with the model's top N on the same loans. Periods follow the retraining rule (docs/model.md
7.2): releases up to December 2023 were scored by models whose 8-release training window includes
2020; from March 2024 the windows start in 2021.

Writes tier_summary.csv and tier_summary.md (two tables per scope: defaults per 100 loans, and the
counts behind them) next to this file. Reads the saved scores (outside Git):

    risk/.venv/bin/python risk/analysis/queue_v2_r2/tier_summary.py
"""

import os

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
SCORES = os.path.expanduser(
    os.environ.get("LOANSIGHT_SCORES", "~/fannie_raw/analysis/scores_v2_r2_2026-12-11.parquet")
)
LAST_2020_WINDOW = 2023 * 12 + 12  # releases up to Dec 2023 train on windows that include 2020
KS = {50: 10, 100: 20, 250: 50, 500: 100, 1000: 200}  # full-data N -> sample K
SCOPES = {
    "Tier 1: 60+ days late": [1],
    "Tier 2: 30 days late": [2],
    "Tier 3: forbearance": [3],
    "Tier 4: current, late in the last 12 months": [4],
    "Early-stage queue: tiers 2 and 4 together": [2, 4],
}
PERIODS = {
    "All 14 releases": lambda s: True,
    "2020 in training (Mar 2022 - Dec 2023, 8 releases)": lambda s: s <= LAST_2020_WINDOW,
    "No 2020 in training (Mar 2024 - Jun 2025, 6 releases)": lambda s: s > LAST_2020_WINDOW,
}
BOOT = 2000

d = pd.read_parquet(SCORES)
d = d[d.variant == "L_trouble_v2"]
rng = np.random.default_rng(0)

rows = []
for scope, tiers in SCOPES.items():
    g0 = d[d.tier.isin(tiers)]
    for period, keep in PERIODS.items():
        rels = [s for s in sorted(g0.s.unique()) if keep(s)]
        g = g0[g0.s.isin(rels)]
        for n_full, k in KS.items():
            rule = model = ahead = 0
            boot = np.zeros(BOOT)
            for s in rels:
                x = g[g.s == s]
                tr = x.nsmallest(k, "rules_rank")
                tm = x.sort_values(["p", "loan_id"], ascending=[False, True]).head(k)
                rule += int(tr.y.sum())
                model += int(tm.y.sum())
                ahead += int(tm.y.sum() > tr.y.sum())
                a = tm[~tm.loan_id.isin(tr.loan_id)].y.to_numpy()
                b = tr[~tr.loan_id.isin(tm.loan_id)].y.to_numpy()
                if len(a):
                    boot += rng.choice(a, (BOOT, len(a))).sum(1) - rng.choice(b, (BOOT, len(b))).sum(1)
            lo, hi = np.percentile(boot, [2.5, 97.5])
            loans = k * len(rels)
            rows.append(
                {
                    "scope": scope,
                    "period": period,
                    "queue_full_data": n_full,
                    "queue_sample": k,
                    "releases": len(rels),
                    "loans_reviewed": loans,
                    "random_per_100": round(100 * g.y.mean(), 1),
                    "random_defaults": round(g.y.mean() * loans),
                    "rule_defaults": rule,
                    "model_defaults": model,
                    "extra_defaults": model - rule,
                    "ci95_low": round(lo),
                    "ci95_high": round(hi),
                    "rule_per_100": round(100 * rule / loans, 1),
                    "model_per_100": round(100 * model / loans, 1),
                    "model_ahead": ahead,
                }
            )
t = pd.DataFrame(rows)
t.to_csv(os.path.join(HERE, "tier_summary.csv"), index=False)


def bold(a: float, b: float) -> tuple[str, str]:
    """Bold the larger of two rounded values; leave ties plain."""
    a_s, b_s = f"{a:.0f}", f"{b:.0f}"
    if a_s == b_s:
        return a_s, b_s
    return (f"**{a_s}**", b_s) if a > b else (a_s, f"**{b_s}**")


short = {p: p.split(" (")[0] for p in PERIODS}
md = []
for scope in SCOPES:
    s = t[t.scope == scope]
    rnd = s.groupby("period", sort=False).random_per_100.first()
    md.append(f"### {scope}\n")
    md.append(
        "Random pick: " + ", ".join(f"{rnd[p]:.1f} per 100 ({short[p].lower()})" for p in PERIODS) + ".\n"
    )
    md.append("**Defaults per 100 loans in the queue: rule / model (releases where the model is ahead)**\n")
    md.append("| Queue | " + " | ".join(short.values()) + " |")
    md.append("|---" * (len(PERIODS) + 1) + "|")
    for n_full in KS:
        cells = []
        for p in PERIODS:
            r = s[(s.period == p) & (s.queue_full_data == n_full)].iloc[0]
            a, b = bold(r.rule_per_100, r.model_per_100)
            cells.append(f"{a} / {b} ({r.model_ahead} of {r.releases})")
        md.append(f"| {n_full:,} | " + " | ".join(cells) + " |")
    md.append("")
    md.append("**Counts: defaults caught in the sample's queues, summed over the releases**\n")
    md.append("| Period | Queue | Loans reviewed | Random | Rule | Model | Extra (95% interval) |")
    md.append("|---|---|---|---|---|---|---|")
    for p in PERIODS:
        for n_full in KS:
            r = s[(s.period == p) & (s.queue_full_data == n_full)].iloc[0]
            md.append(
                f"| {short[p]} | {n_full:,} | {r.loans_reviewed:,} | {r.random_defaults:,} "
                f"| {r.rule_defaults:,} "
                f"| {r.model_defaults:,} | {r.extra_defaults:+,} ({r.ci95_low:+,} to {r.ci95_high:+,}) |"
            )
    md.append("")
with open(os.path.join(HERE, "tier_summary.md"), "w") as f:
    f.write("\n".join(md) + "\n")
print("\n".join(md))
