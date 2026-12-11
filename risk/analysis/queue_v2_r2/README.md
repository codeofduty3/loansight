# Queue-sized test: `L_trouble_v2` against the r2 rule order

**Run:** 2026-12-11, 20% loan sample, the 14 releases March 2022 – June 2025 · **Status:** development evidence; not yet confirmed on loans outside the sample

Does ranking loans with the model put more defaults in front of an analyst than the r2 rule order ([`docs/model.md` 6.1.2](../../../docs/model.md#612-r2-months-behind-in-tier-1-late-months-in-tier-2)), at the number of loans an analyst actually reviews?

- **Model:** `L_trouble_v2` from the issue #22 within-tier test, unchanged: trained only on payment-trouble loans, retrained each release on the 8 releases before the held-out one, with its champion check. It was in use (promoted) in all 14 releases.
- **Rule:** r2 from `loansight_risk.rules` (`r2-2026-12-11`).
- **Queue size N:** loans reviewed per release on full data: 50, 100, 250, 500, 1,000. The sample holds 20% of loans, so the sample's top N / 5 stands in for the full data's top N. Defaults per 100 carry over to full data; counts are about 5 times larger on full data.
- **Periods:** by the retraining rule ([`docs/model.md` 7.2](../../../docs/model.md#72-retraining-each-release-walk-forward)). Releases up to December 2023 were scored by models whose training window includes 2020 (8 releases); from March 2024 the windows start in 2021 (6 releases). Every later release, the live one included, trains without 2020. The split was made after the main result was seen.
- **Interval:** loans in one top N but not the other decide the difference; 95% bootstrap interval resampling those loans within each release (2,000 draws, seed 0).

## Results

Full tables, both as defaults per 100 and as counts with intervals: [`tier_summary.md`](tier_summary.md) (data: [`tier_summary.csv`](tier_summary.csv)).

Defaults per 100 loans in a 250-loan queue, rule / model (releases where the model is ahead):

| Where | Random pick, no 2020 | 2020 in training | No 2020 in training |
|---|---|---|---|
| Tier 1: 60+ days late | 66.5 | **80** / 65 (0 of 8) | **89** / 79 (0 of 6) |
| Tier 2: 30 days late | 22.0 | 39 / 39 (3 of 8) | 44 / **63** (5 of 6) |
| Tier 3: forbearance | 12.3 | 24 / **29** (6 of 8) | 22 / **30** (5 of 6) |
| Tier 4: current, late in last 12 months | 5.9 | 20 / **21** (5 of 8) | 29 / **49** (6 of 6) |
| Early-stage queue: tiers 2 and 4 | 9.7 | **39** / 38 (3 of 8) | 44 / **63** (5 of 6) |

- **Tier 1:** the rule is better in both periods and at every queue size up to 500.
- **Tiers 2, 3 and 4:** with 2020 in training the model ties or beats the rule; without it, the model is better at every queue size, with the 95% interval above zero.
- **The test fixed before the run** ([`plan.md`](plan.md)): the early-stage queue at N = 250 over all 14 releases. The model caught 342 defaults against the rule's 287 (+55, interval +23 to +87) but was ahead in 8 of 14 releases, short of the 10 the plan required, so it **fails** ([`analyst_cuts_results.txt`](analyst_cuts_results.txt)).

**Limits.** r2 and `L_trouble_v2` were both tuned on this sample and these releases. The no-2020 period has 6 releases. The confirmation is a rerun on the loans outside the sample, with the pass rule written before it runs.

## Files

| File | What it is |
|---|---|
| [`plan.md`](plan.md) | Queue sizes, comparisons and the pass rule, written before the run |
| [`within_tier_v2_r2.py`](within_tier_v2_r2.py) | The scoring run: issue #22's round-2 script with the r2 baseline, saving every payment-trouble loan's scores. About 32 minutes and 30 GB of memory |
| [`within_tier_v2_r2_results.txt`](within_tier_v2_r2_results.txt) | Its output: the top 10% and 25% of each tier against r2 |
| [`scoring_run_log.txt`](scoring_run_log.txt) | Log of the run that saved the scores (same models and numbers) |
| [`analyst_cuts.py`](analyst_cuts.py), [`analyst_cuts_results.txt`](analyst_cuts_results.txt) | The comparisons in `plan.md`, with each model, and the pass rule |
| [`tier_summary.py`](tier_summary.py) | Writes `tier_summary.md` and `tier_summary.csv`: each tier by queue size and period |

The scores hold real loan IDs, so they stay out of Git, in `$LOANSIGHT_SCORES` (default `~/fannie_raw/analysis/scores_v2_r2_2026-12-11.parquet`). To rebuild:

```bash
risk/.venv/bin/python risk/analysis/queue_v2_r2/within_tier_v2_r2.py > risk/analysis/queue_v2_r2/within_tier_v2_r2_results.txt
```

```bash
risk/.venv/bin/python risk/analysis/queue_v2_r2/tier_summary.py
```
