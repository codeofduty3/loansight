# Evaluation

**Owner:** Dany (lists, fairness), Kahan (LLM) · **Written in issues:** R3, R4, R5, A6–A8, T1 · **Status:** stub, filled in as the work lands

How well LoanSight works: the 14-release design check, fairness, the LLM evaluations and the KPIs.

> Design reference: [proposal 05-7-evaluation](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-7-evaluation.md) (frozen at the `proposal-submission` tag). Write this page as built: describe what the code does, and say where and why it differs from the proposal.

## Design check: 14 releases

_TODO (R4, #23): The confirmation, [`model.md` decision rule 0](model.md#8-evaluation-and-decision-rules-planned): on loans outside the 20% sample, defaults in each tier's first 50 under the order the order check picked, against the r2 rule order; one row per release, then the decision in one sentence. Replace the example row with real rows. Format: [Writing a docs section](README.md#writing-a-docs-section)._

| Release | Order per tier (1–4) | Defaults in the first 50 per tier, chosen order | Defaults in the first 50 per tier, r2 order | Chosen − r2 |
|---|---|---|---|---|
| _[2022-03]_ | _[rule, model, model, model]_ | _[45, 20, 15, 12]_ | _[46, 15, 11, 9]_ | _[+11]_ |

## Calibration

_TODO (R2, #21): Calibration on each held-out release. Replace the example row with real rows. Format: [Writing a docs section](README.md#writing-a-docs-section)._

| Release | Mean predicted (raw) | Mean predicted (calibrated) | Actual default rate | Brier before | Brier after |
|---|---|---|---|---|---|
| _[2025-06]_ | _[1.2%]_ | _[0.7%]_ | _[0.7%]_ | _[0.0081]_ | _[0.0069]_ |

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

