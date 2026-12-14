# Lasso stability check: which of `L_trouble_v2`'s inputs carry no signal

**Run:** 2026-12-13, 20% loan sample, payment-trouble (R9) loan-releases in the 18 releases March 2021 – June 2025 (1,354,619 rows, 288,238 loans) · **Status:** development evidence; no input has been removed from the model yet. The 43-column model's review-queue test is [below](#review-queue-test-the-43-column-model-l43)

Which of the within-tier model's inputs could be dropped without losing accuracy? Selection is done once, on the sample only. The loans outside the sample stay untouched for the confirmation ([`docs/model.md` 8, rule 0](../../../docs/model.md#8-evaluation-and-decision-rules-planned)).

- **Inputs:** `L_trouble_v2`'s design ([`within_tier_v2_r2.py`](../queue_v2_r2/within_tier_v2_r2.py), `design_v2`): 28 numeric inputs and 12 categorical groups, 182 columns. State and servicer levels on fewer than 0.5% of rows are merged into "other" (17 states, 35 servicers), which leaves 130 columns.
- **Model:** L1 logistic regression (median impute, standardize, saga solver).
- **Penalty:** trained on releases 2021-03 to 2023-12, PR-AUC on each release from 2024-03 to 2025-06, using the 1-SE rule. Every later fit has the same penalty per row.
- **Stability:** 50 fits on random halves of the loans (seed 0) and one fit per year 2021–2025. A group is kept in a fit if any of its columns is nonzero. **Keep:** kept in at least 80% of half-samples. **Drop candidate:** kept in 20% or fewer. **Unstable:** in between.

## Results

**Penalty.** Mean PR-AUC on the 6 validation releases peaked at C = 0.001 with 53 columns kept (0.5231). The unpenalized end, C = 1 with 129 columns, scored 0.5216. Adding inputs past 53 columns did not help. The default rate, which is a random order's PR-AUC, was 0.13–0.15.

**Groups at C = 0.001** (full table in [`lasso_stability_results.txt`](lasso_stability_results.txt); data in [`lasso_groups.csv`](lasso_groups.csv) and [`lasso_columns.csv`](lasso_columns.csv)):

| Verdict | Groups |
|---|---|
| Keep, strong (largest coefficient ≥ 0.02) | `since_late`, `worst_dq_12m`, `tier`, `forb_now`, `forb_months_12m`, `late12`, `t1_forb`, `orig_rate`, `late6`, `min_score`, `has_cob`, `dti`, `occ`, `cures_36m`, `cltv`, `age`, `svc` (9 servicers), `purpose`, `mi_pct`, `rate_change`, `dq2`, `term`, `fthb` |
| Kept, weak (largest coefficient < 0.02) | `t1_score` (92%), `n_borrowers` (80%), `log_upb` (84%), `state` (100%, but only `state_VA` is kept in ≥ 80%; largest coefficient 0.006), `ptype` (82%; 0.002) |
| Unstable | `channel` (60%), `high_balance` (44%), `ever_forb` (24%), `special` (24%) |
| Drop candidate | `ever_late` (16%), `consec_late` (12%), `forb_6m` (12%), `dq1` (6%), `ltv` (6%), `months_since_forb` (4%), `ltv_now` (4%), `modified` (0%) |

Coefficients are on the standardized scale and are the mean over the half-samples.

**What the year fits show:**
- `ltv`, `ltv_now` and `cltv` carry the same signal. Each year keeps one of them: `ltv` in 2021, `ltv_now` in 2022, `cltv` from 2023. The pooled fits keep `cltv`.
- `consec_late` changes sign: +0.149 in 2021, then −0.025 to −0.066 in 2023–2025.
- `ever_forb` is zero in 2021–2022 and positive (0.04–0.07) in 2023–2025. A loan that was ever in forbearance became a risk signal after the 2020–2021 forbearance wave.
- `modified` is zero in every half-sample but small and negative in 2021–2024 (−0.003 to −0.039).

**Limits.**
- A year fit has about 20% of the rows, against 50% for a half-sample. At the same penalty per row, a smaller fit lets more noise inputs in, so `years_kept` overstates weak inputs. The verdicts use the half-samples.
- The check is on the same sample and releases that `L_trouble_v2` and r2 were chosen on.
- Dropping the candidates has not been tested on the model's own measure (defaults in each tier's review queue).

## Review-queue test: the 43-column model `L43`

**Run:** 2026-12-13, 20% sample, the 14 releases March 2022 – June 2025, the same walk-forward setup as [`queue_v2_r2`](../queue_v2_r2/README.md).

`L43` is `L_trouble_v2` cut to the 43 columns kept in at least 80% of the half-samples. Everything else is the same: L2 logistic regression, C chosen from {0.01, 0.1, 1.0} on the held-out release, the champion check, and retraining on the 8 releases before the held-out one. It was promoted in all 14 releases. `L_trouble_v2` and r2 come from the 2026-12-11 scores. Both runs score the same 1,108,484 loan-releases, and the rule order's tier counts match. The Spearman correlation between `L43`'s and `L_trouble_v2`'s scores is 0.979.

Defaults in the queue, summed over the 14 releases (sample top K = N / 5), `L43` / `L_trouble_v2` / r2, with the 95% interval of `L43` − `L_trouble_v2`:

| Queue | N = 50 | N = 250 | N = 1,000 |
|---|---|---|---|
| Tier 1 | 98 / 94 / **127** (−5 to +13) | 520 / 496 / **586** (+4 to +43) | 2,092 / 2,057 / **2,133** (−1 to +69) |
| Tier 2 | **75** / 71 / 49 (−6 to +14) | **377** / 344 / 287 (+13 to +53) | **1,445** / 1,356 / 1,039 (+50 to +128) |
| Tier 3 | 47 / **53** / 38 (−13 to +1) | 208 / 208 / 162 (−18 to +18) | **706** / 672 / 576 (+6 to +62) |
| Tier 4 | 46 / **56** / 35 (−19 to −1) | 223 / **231** / 167 (−28 to +11) | 807 / 807 / 615 (−38 to +35) |
| Tiers 2 and 4 together | **75** / 70 / 49 (−5 to +15) | **376** / 342 / 287 (+13 to +54) | **1,443** / 1,352 / 1,039 (+53 to +128) |

- **Rule 0 measure** (the first 50 of each tier, tiers 1–4 summed): r2 249, `L_trouble_v2` 274, `L43` 266. With 2020 in training (8 releases): 141 / 121 / 124. Without 2020 (6 releases): 108 / 153 / 142.
- **Tiers 2 and 4 together at N = 250**, the test fixed in [`queue_v2_r2/plan.md`](../queue_v2_r2/plan.md): `L43` caught 376 defaults against r2's 287 (+89, interval +56 to +121) and was ahead in 10 of 14 releases. That meets the bar `L_trouble_v2` missed (8 of 14).
- **Tier 1:** r2 is still better than both models at every queue size up to 500.

**Limits.**
- The 43 columns were chosen on the same sample, over releases that overlap these 14. This result is therefore optimistic for `L43`, and the plan.md bar was fixed for `L_trouble_v2`, not for `L43`.
- The 10-loan queues (N = 50) hold 35–127 defaults each over 14 releases, so their differences are noisy.
- Both points need the confirmation on loans outside the sample (rule 0).

## Files

| File | What it is |
|---|---|
| [`lasso_stability.py`](lasso_stability.py) | The check. About 8 minutes on 8 cores once the design is cached, plus about 5 minutes the first time to build the cache |
| [`lasso_stability_results.txt`](lasso_stability_results.txt) | Its output, with each fit's time |
| [`lasso_groups.csv`](lasso_groups.csv), [`lasso_columns.csv`](lasso_columns.csv) | Per group and per column: share of half-samples kept, years kept, mean coefficient, each year's coefficient |
| [`queue_l43.py`](queue_l43.py), [`queue_l43_log.txt`](queue_l43_log.txt), [`queue_l43.csv`](queue_l43.csv) | Walk-forward scoring of `L43` (about 8 minutes); its log and per-release rows. Scores are saved outside Git in `$LOANSIGHT_SCORES_L43` (default `~/fannie_raw/analysis/scores_l43_2026-12-13.parquet`) because they hold loan IDs |
| [`queue_l43_cuts.py`](queue_l43_cuts.py), [`queue_l43_results.txt`](queue_l43_results.txt) | The queue cuts: `L43` against `L_trouble_v2` and r2 |

The design is cached outside Git in `$LOANSIGHT_LASSO_CACHE` (default `~/fannie_raw/analysis/lasso_design.npz`). It holds no loan IDs. To rebuild it and rerun:

```bash
REBUILD=1 risk/.venv/bin/python risk/analysis/lasso_stability/lasso_stability.py > risk/analysis/lasso_stability/lasso_stability_results.txt
```
