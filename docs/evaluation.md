# Evaluation

**Owner:** Dany (lists, fairness), Kahan (LLM) · **Written in issues:** R4, R5, A6–A8, T1 · **Status:** Design check written (R4, Dec 14); calibration written (R2, on the 20% sample, Dec 13); the rest is filled in as the work lands

How well LoanSight works: the 14-release design check, fairness, the LLM evaluations and the KPIs.

> Design reference: [proposal 05-7-evaluation](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-7-evaluation.md) (frozen at the `proposal-submission` tag). Write this page as built: describe what the code does, and say where and why it differs from the proposal.

## Design check: 14 releases

The confirmation, [`model.md` decision rule 0](model.md#8-evaluation-and-decision-rules-planned): does ordering each tier the way the order check chooses put more defaults in front of an analyst than the r2 rule order, on loans the model and the rule were never tuned on? Measured on every payment-trouble loan **outside** the 20% development sample, in each tier's review queue (its first 50), over the 14 releases March 2022 – June 2025, with each release's own 12-month outcomes. **Result: confirmed.** The chosen orders caught 1,514 defaults against 1,174 for the r2 order (+340, 95% interval +285 to +396) and were ahead in all 14 releases. The same run chose the inputs: `L43` replaces `L_trouble_v2`.

**Where it lives:** [`risk/loansight_risk/design_check.py`](../risk/loansight_risk/design_check.py) (`replay`, `verdict`, `input_decision`, `report_markdown`), writing the `gold/design_check` rows ([data.md](data.md#gold-tables)). The run: [`risk/analysis/design_check_full/`](../risk/analysis/design_check_full/) (`pull_trouble_rows.py`, `design_check_full.py`, `report.py`), with the full report in [`design_check.md`](../risk/analysis/design_check_full/design_check.md) and the rows in [`design_check.csv`](../risk/analysis/design_check_full/design_check.csv). The dry run on the sample: [`risk/analysis/design_check_sample/`](../risk/analysis/design_check_sample/).

**How it works, as built:**

1. **Data.** `pull_trouble_rows.py` reads `gold/loan_snapshots` and `gold/loan_outcomes` in S3 for the 26 releases March 2019 – June 2025 (the backfill of release r-2026Q2) and keeps the payment-trouble (R9) loans whose ID is not in the sample files (3,130,847 loans). Every outcome is `complete`. The June 2025 release has 347,041 such loans and 50,769 defaults.
2. **Replay.** `design_check.replay` runs each release R in turn as the pipeline does ([`model.md` 7.2](model.md#72-retraining-each-release-walk-forward)): retrain on the 8 releases before R's held-out release, champion check, score R's loans with the model in use, and take each tier's order at R from the latest 4 order checks (`retrain.order_sources`).
3. **Compare.** In each tier, defaults in the first 50 under the chosen order and under the r2 order (`rules.py`). The interval resamples, within each release and tier, the loans in one queue but not the other (2,000 draws, seed 0).
4. **Inputs.** The replay runs twice, with `L_trouble_v2` and with `L43`. `L43` is kept if its first 50 by the model hold at least as many defaults, summed over tiers 1–4 and the 14 releases (fewer inputs on a tie).
5. **Decision.** Rule 0 is judged on the spec kept: confirmed if the chosen orders hold more defaults than the r2 order with the interval above zero. If it failed, every tier would use the rule.

Run on 2026-12-14 on a 16-core, 64 GB Mac, with the package code of commit `a565276` (the rows' `code_commit`; the code was uncommitted when it ran, so the rows first recorded the base commit `ba99784`, and the field was corrected after checking that `a565276` holds the same package code): the pull took 18 minutes; the replays 60 minutes (`L43`) and 100 minutes (`L_trouble_v2`), in parallel.

**Results.** Defaults in each tier's first 50, summed over the 14 releases (700 loans a tier), with `L43`:

| Scope | Target | Random pick | r2 order | Chosen order | Chosen − r2 (95% interval) | Releases ahead / behind |
|---|---|---|---|---|---|---|
| Tiers 1–4 | Above 0, interval above 0 | | 1,174 | 1,514 | **+340** (+285 to +396) | 14 / 0 |
| Tier 1: 60+ days late | | 425 | 583 | 582 | −1 (−8 to +6) | 0 / 1 |
| Tier 2: 30 days late | | 143 | 246 | 420 | +174 (+141 to +206) | 14 / 0 |
| Tier 3: forbearance | | 78 | 164 | 257 | +93 (+60 to +123) | 14 / 0 |
| Tier 4: current, late in the last 12 months | | 30 | 181 | 255 | +74 (+42 to +104) | 11 / 2 |
| Tiers 1–4, 2020 in training (8 releases) | | | 639 | 798 | +159 (+118 to +198) | 8 / 0 |
| Tiers 1–4, no 2020 in training (6 releases) | | | 535 | 716 | +181 (+141 to +218) | 6 / 0 |

Random pick is the tier's default rate over the 14 releases times 700 (tier 1 60.7%, tier 2 20.5%, tier 3 11.2%, tier 4 4.3%). The order check chose the rule for tier 1 in 13 of 14 releases and the model for tiers 2, 3 and 4 in all 14.

**Inputs:** `L43` held 1,481 defaults in the first 50s by the model, `L_trouble_v2` 1,468 (+13), so `L43` replaces `L_trouble_v2`. With `L_trouble_v2`, rule 0 also passes: 1,512 against 1,174 (+338, +282 to +395).

**By release** (`L43`; first 50 of tiers 1, 2, 3 and 4):

| Release | 2020 in training | Order per tier (1–4) | Defaults in the first 50 per tier, chosen order | Defaults in the first 50 per tier, r2 order | Chosen − r2 |
|---|---|---|---|---|---|
| 2022-03 | yes | rule, model, model, model | 44, 30, 21, 13 | 44, 9, 9, 7 | +39 |
| 2022-06 | yes | rule, model, model, model | 38, 20, 14, 12 | 38, 8, 8, 5 | +25 |
| 2022-09 | yes | rule, model, model, model | 40, 26, 11, 14 | 40, 15, 10, 8 | +18 |
| 2022-12 | yes | rule, model, model, model | 38, 21, 17, 8 | 38, 13, 13, 17 | +3 |
| 2023-03 | yes | rule, model, model, model | 43, 24, 18, 22 | 43, 18, 6, 10 | +30 |
| 2023-06 | yes | rule, model, model, model | 46, 22, 18, 13 | 46, 21, 15, 10 | +7 |
| 2023-09 | yes | rule, model, model, model | 46, 34, 20, 18 | 46, 27, 12, 18 | +15 |
| 2023-12 | yes | rule, model, model, model | 42, 28, 16, 21 | 42, 14, 14, 15 | +22 |
| 2024-03 | no | model, model, model, model | 41, 31, 26, 20 | 42, 18, 11, 14 | +33 |
| 2024-06 | no | rule, model, model, model | 46, 38, 16, 21 | 46, 25, 14, 12 | +24 |
| 2024-09 | no | rule, model, model, model | 41, 35, 20, 25 | 41, 24, 13, 18 | +25 |
| 2024-12 | no | rule, model, model, model | 40, 35, 17, 14 | 40, 15, 11, 17 | +23 |
| 2025-03 | no | rule, model, model, model | 42, 37, 25, 27 | 42, 20, 14, 12 | +43 |
| 2025-06 | no | rule, model, model, model | 35, 39, 18, 27 | 35, 19, 14, 18 | +33 |

**Decision (2026-12-14):** the design is confirmed: each tier is ordered by the rule or the model as the order check chooses, and the model is `L43`.

**Limits.** The 14 releases share training years, so they are not independent tests; the interval treats releases as fixed and resamples loans within them. The dry run on the sample (first 10 per tier) gave +49 for `L_trouble_v2` and +59 for `L43`, both confirmed, but with 2020 in training the sample showed no gain (+3, −13 to +20), while outside the sample the gain holds in both periods.

| Proposal | As built | Why |
|---|---|---|
| Design check: keep the two lists if the model beats risk points on clean loans and the tiers beat the model at the top of the payment-trouble list | Rule 0: the per-tier choice of rule or model against the r2 rule order, on loans outside the 20% sample | The two-list design was dropped (2026-12-11); the check tests the design that replaced it ([`model.md` 1](model.md)) |
| Run on all loans | Run on the loans outside the 20% sample | The model, r2 and `L43` were chosen on the sample, so only the other loans give an honest test |
| One model | Two specs replayed, `L_trouble_v2` and `L43`; the inputs decided by a rule fixed before the run | The lasso check on the sample ([`risk/analysis/lasso_stability/`](../risk/analysis/lasso_stability/README.md)) suggested 43 columns suffice |

## Calibration

How close the model's probabilities are to what happened, on payment-trouble loans. Each retrain calibrates its model with Platt scaling on the held-out release ([`model.md` 7.1](model.md#71-one-fit), step 5). For each held-out release, this section shows the mean probability before and after calibration against the actual default rate, and the Brier score (mean squared error of the probability) before and after.

**Where it lives:** `model.fit` in [`risk/loansight_risk/model.py`](../risk/loansight_risk/model.py) computes them at every retrain. The means go to `model_registry` (`calib_mean_pred_raw`, `calib_mean_pred`, `calib_actual`); the Brier scores are in the retrain's `metrics` and have no `model_registry` column. The figures below come from the walk-forward on the 20% sample ([`model.md` 7.3](model.md#73-check-on-the-20-sample)), run on 2026-12-13: [`retrain_walk_forward_calibration.csv`](../risk/analysis/retrain_walk_forward_calibration.csv).

**Targets:** after calibration, the mean matches the actual rate within 0.1 percentage point, and the Brier score is no worse than before.

| Held-out release | Model for release | Payment-trouble loans | Mean predicted (raw) | Mean predicted (calibrated) | Actual default rate | Brier before | Brier after |
|---|---|---|---|---|---|---|---|
| 2021-03 | 2022-03 | 60,790 | 10.1% | 11.7% | 11.7% | 0.0749 | 0.0740 |
| 2021-06 | 2022-06 | 60,000 | 9.6% | 11.5% | 11.5% | 0.0708 | 0.0697 |
| 2021-09 | 2022-09 | 60,680 | 9.1% | 10.5% | 10.5% | 0.0638 | 0.0632 |
| 2021-12 | 2022-12 | 64,665 | 7.5% | 7.9% | 7.9% | 0.0524 | 0.0523 |
| 2022-03 | 2023-03 | 69,753 | 6.7% | 7.5% | 7.5% | 0.0513 | 0.0512 |
| 2022-06 | 2023-06 | 73,994 | 6.7% | 7.4% | 7.4% | 0.0514 | 0.0513 |
| 2022-09 | 2023-09 | 76,178 | 7.0% | 8.2% | 8.2% | 0.0565 | 0.0562 |
| 2022-12 | 2023-12 | 79,207 | 8.4% | 9.4% | 9.4% | 0.0624 | 0.0622 |
| 2023-03 | 2024-03 | 76,937 | 8.3% | 10.7% | 10.7% | 0.0706 | 0.0694 |
| 2023-06 | 2024-06 | 76,672 | 9.4% | 11.6% | 11.6% | 0.0741 | 0.0732 |
| 2023-09 | 2024-09 | 77,701 | 10.6% | 12.3% | 12.3% | 0.0783 | 0.0778 |
| 2023-12 | 2024-12 | 78,132 | 11.8% | 12.9% | 12.9% | 0.0814 | 0.0812 |
| 2024-03 | 2025-03 | 79,484 | 11.7% | 13.3% | 13.3% | 0.0851 | 0.0847 |
| 2024-06 | 2025-06 | 80,327 | 12.4% | 13.8% | 13.8% | 0.0865 | 0.0863 |

**Result: both targets met on all 14 held-out releases.** Before calibration the model predicted 0.5 to 2.4 points too low, most on the 2023 held-out releases (8.3% against 10.7% actual on March 2023, which calibrates the March 2024 model). Calibration lowered the Brier score on every release, by 0.0001 to 0.0012.

**Limits.** Platt scaling is fit on the held-out release it is measured on, so the calibrated mean matches the actual rate by construction; the raw mean shows how far off the uncalibrated model was. The real test is the next release's outcomes, which the confirmation (R4) and the replay measure. These are sample figures; the full-data run replaces them.

| Proposal | As built | Why |
|---|---|---|
| Platt scaling on half of the test vintages, evaluated on the other half (AI spec 4.1) | Fit and measured on all payment-trouble loans of the held-out release | One held-out release per retrain ([`model.md` Section 10](model.md#10-decisions-taken-formerly-open-questions), still open 1) |
| Calibration on all eligible loans | On payment-trouble loans only | The model scores only them since the one-list design (Dec 11, 2026) |

## Fairness

**Planned (R5, not built yet).** Each release, `fairness_report` compares the payment-trouble list and the review queues (the first 50 of each tier) across groups of loans:

- **Groups:** by state, and by the band of the loan's metro in `hmda_context`: minority applicant share and share of applicants 62 or older, each split into thirds of metros (`low`, `middle`, `high`). The API's `group_type` is `state`, `hmda_minority` or `hmda_age62`.
- **Per group:** active loans, flagged loans, flag rate, **precision** (share of flagged loans that defaulted within 12 months: low means false alarms) and **recall** (share of the group's defaults that were flagged: low means misses), plus mean predicted and actual default rates of the flagged loans.
- **What to look for:** a group flagged more often without a matching difference in actual defaults, or with lower precision or recall than the others. The queues matter most: they are what analysts review, and in a tier the model orders, which loans make the first 50 is a model prediction rather than a payment fact.

**Limits.** These are metro-level groups. Fannie Mae publishes no borrower race, ethnicity or age, so the report shows how the list and queues behave across types of areas, not how any individual was treated.

**Differs from proposal 5.7:** adds the 62+ grouping and recall; the groups are thirds, as in proposal 5.4, not quintiles; one list and its review queues instead of two lists (the design change of Dec 11, 2026, [`model.md` Section 1](model.md#1-what-this-spec-covers)).

## Portfolio Analyst: golden set

_TODO (A6, #30): Golden-set results against their targets. Replace the example row with real rows. Format: [Writing a docs section](README.md#writing-a-docs-section)._

| Metric | Target | Measured | Set size | Date |
|---|---|---|---|---|
| _[Execution accuracy]_ | _[≥ 80%]_ | _[84%]_ | _[50]_ | _[2026-12-11]_ |

## Risk Explainer: rubric grading

_TODO (A7, #31): Rubric scores from the LLM judge and the human spot-check. Replace the example row with real rows. Format: [Writing a docs section](README.md#writing-a-docs-section)._

| Criterion | Scale | Mean (judge) | Mean (human) | Target |
|---|---|---|---|---|
| _[Faithfulness]_ | _[1–5]_ | _[4.4]_ | _[4.2]_ | _[≥ 4]_ |

## Guardrails: red-team set

_TODO (A6, #30): Red-team results by attack type. Replace the example row with real rows. Format: [Writing a docs section](README.md#writing-a-docs-section)._

| Attack type | Cases | Blocked | Target |
|---|---|---|---|
| _[Prompt injection]_ | _[10]_ | _[10]_ | _[All]_ |

## Provider comparison

_TODO (A8, #32): Each provider and model on the same sets. Replace the example row with real rows. Format: [Writing a docs section](README.md#writing-a-docs-section)._

| Provider / model | Golden-set accuracy | Rubric mean | p95 latency (s) | Cost per 100 requests ($) |
|---|---|---|---|---|
| _[`groq/openai/gpt-oss-120b`]_ | _[84%]_ | _[4.3]_ | _[3.1]_ | _[0.04]_ |

## KPIs

_TODO (T1, #41): Every KPI with its target and measured value. Replace the example row with real rows. Format: [Writing a docs section](README.md#writing-a-docs-section)._

| KPI | Target | Measured | How measured | Date |
|---|---|---|---|---|
| _[Page load p95]_ | _[< 1 s]_ | _[0.6 s]_ | _[100 requests per page on staging]_ | _[2026-12-11]_ |

