# Evaluation

**Owner:** Dany (lists, fairness), Kahan (LLM) · **Written in issues:** R3, R4, R5, A6–A8, T1 · **Status:** Calibration written (R2, on the 20% sample, Dec 13); the rest is filled in as the work lands

How well LoanSight works: the 14-release design check, fairness, the LLM evaluations and the KPIs.

> Design reference: [proposal 05-7-evaluation](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-7-evaluation.md) (frozen at the `proposal-submission` tag). Write this page as built: describe what the code does, and say where and why it differs from the proposal.

## Design check: 14 releases

_TODO (R4, #23): The confirmation, [`model.md` decision rule 0](model.md#8-evaluation-and-decision-rules-planned): on loans outside the 20% sample, defaults in each tier's first 50 under the order the order check picked, against the r2 rule order; one row per release, then the decision in one sentence. Replace the example row with real rows. Format: [Writing a docs section](README.md#writing-a-docs-section)._

| Release | Order per tier (1–4) | Defaults in the first 50 per tier, chosen order | Defaults in the first 50 per tier, r2 order | Chosen − r2 |
|---|---|---|---|---|
| _[2022-03]_ | _[rule, model, model, model]_ | _[45, 20, 15, 12]_ | _[46, 15, 11, 9]_ | _[+11]_ |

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

