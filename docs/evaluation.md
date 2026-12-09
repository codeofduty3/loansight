# Evaluation

**Owner:** Dany (lists, fairness), Kahan (LLM) · **Written in issues:** R3, R4, R5, A6–A8, T1 · **Status:** stub, filled in as the work lands

How well LoanSight works: the 14-release design check, fairness, the LLM evaluations and the KPIs.

> Design reference: [proposal 05-7-evaluation](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-7-evaluation.md) (frozen at the `proposal-submission` tag). Write this page as built: describe what the code does, and say where and why it differs from the proposal.

## Design check: 14 releases

_TODO_

## Calibration

_TODO_

## Fairness

**Planned (R5, not built yet).** Each release, `fairness_report` compares both lists across groups of loans:

- **Groups:** by state, and by the band of the loan's metro in `hmda_context`: minority applicant share and share of applicants 62 or older, each split into thirds of metros (`low`, `middle`, `high`). The API's `group_type` is `state`, `hmda_minority` or `hmda_age62`.
- **Per group:** active loans, flagged loans, flag rate, **precision** (share of flagged loans that defaulted within 12 months: low means false alarms) and **recall** (share of the group's defaults that were flagged: low means misses), plus mean predicted and actual default rates for the hidden-risk list.
- **What to look for:** a group flagged more often without a matching difference in actual defaults, or with lower precision or recall than the others. The hidden-risk list matters most, because its flags are model predictions rather than payment facts.

**Limits.** These are metro-level groups. Fannie Mae publishes no borrower race, ethnicity or age, so the report shows how the lists behave across types of areas, not how any individual was treated.

**Differs from proposal 5.7:** adds the 62+ grouping and recall; the groups are thirds, as in proposal 5.4, not quintiles.

## Portfolio Analyst: golden set

_TODO_

## Risk Explainer: rubric grading

_TODO_

## Guardrails: red-team set

_TODO_

## Provider comparison

_TODO_

## KPIs

_TODO_

