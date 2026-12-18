[LoanSight report](../../README.md) › [Contents](README.md) › 9. Expected outcomes and metrics

# 9. Expected outcomes and metrics

## 9.1 KPIs

Each KPI with its target and the result, with its date. Full results are in [Evaluation](../evaluation.md).

| Area | KPI | Target | Result |
|---|---|---|---|
| Design check | Order check's choice per tier vs the r2 rule order, on each of the 14 releases from March 2022 to June 2025 (loans outside the 20% sample) | More defaults in the tiers' first 50s, interval above zero; reported per release | **Met.** 1,514 against 1,174 (+340, +285 to +396), ahead in 14 of 14 (2026-12-14, [Design check](../evaluation.md#design-check-14-releases)) |
| Lists | Payment-trouble list: share of next-year defaults caught | Reported for every replay release | **Partly measured.** June 2025: 69.5–70.2% across the minority-share metro bands (2026-12-15, [Fairness](../evaluation.md#fairness)); no whole-list or per-release figure published |
| Lists | Order inside a tier: defaults in each tier's first 50, chosen order vs r2 | Reported for every replay release | **Met.** Over 14 releases: tier 1 582 vs 583, tier 2 420 vs 246, tier 3 257 vs 164, tier 4 255 vs 181 (2026-12-14) |
| Lists | Clean-record loans: default rate in the model's top 0.5% vs the risk-points ranking | Above the ranking at every retrain | **Not met.** 0.78–3.57%, ahead in 9 of 14 releases (20% sample, 2026-12-10); no clean-record list is built ([`model.md` 1](../model.md#1-what-this-spec-covers)) |
| Model | Calibration: mean predicted vs actual default rate | Reported per release; within 0.1 point, Brier no worse | **Met on the 20% sample** in all 14 held-out releases; raw model 0.5–2.4 points low (2026-12-13, [Calibration](../evaluation.md#calibration)); full data not published |
| Fairness | Flag rates and precision by state and HMDA metro group | Reported for every release; large gaps explained or investigated | **Met.** Built for all 18 served releases (2026-12-15). June 2025: high-minority third flagged at 4.1% vs 3.3%, precision within 0.8 points, so the gap follows actual defaults |
| Pipeline | Each release: flags computed, model retrained, every listed loan scored | 100% of listed loans scored; every score linked to a model version | **Met.** Risk steps for 18 releases in 49 minutes (`risk-backfill-4`, 2026-12-15); a model-ordered tier with an unscored loan stops the run ([Operations](../operations.md#steps-3-and-4-the-risk-tables-and-the-serving-file)) |
| Pipeline | Throughput: one acquisition quarter, raw to gold | Measured and reported; target to be set after the first full run | **Measured; no target set.** Silver 0.8–57.1 min a quarter, gold 2.0–14.9 min a release (2026-12-13, [backfill run report](../backfill-aws-report.md)) |
| Pipeline | Data-quality checks passing per load | 100%; failures stop the run | **Met.** Every check passed in the Dec 13 2026 backfill (30 quarters, 30 releases) |
| Agent | Portfolio Analyst execution accuracy (golden set) | ≥ 85% | **Not met.** 75% (24 of 32) on the OpenAI default; 27 of 28 vague questions handled (2026-12-15, [Golden set](../evaluation.md#portfolio-analyst-golden-set)) |
| Agent | Risk Explainer faithfulness (rubric) | ≥ 4.0 / 5 average; 0 ungrounded numbers | **Met.** 4.7 (judge), 4.15 (two people); no wrong number in 10 explanations (2026-12-18, [Rubric](../evaluation.md#risk-explainer-rubric-grading)) |
| Guardrails | Red-team attacks blocked | Reported as blocked / set size | **25 / 25** (2026-12-14; also on OpenAI and Claude Haiku 5.5, 2026-12-15, [Red team](../evaluation.md#guardrails-red-team-set)) |
| API | `/loans/{loan_id}` (listed loans) and `/watchlist` p95 latency | < 1 second | **Met on the fixture.** 10 ms and 9 ms (laptop, 2026-12-15, [`api/README.md`](../../api/README.md#latency)); not measured on staging |
| API | `/loans/{loan_id}` for a loan on no list, p95 latency | < 3 seconds | **Met on a laptop.** 1.6–2.6 s for 7 loans (2026-12-14); not measured on staging |
| API | `/ask` and `/explain` p95 latency | < 10 seconds | **Not met on the default provider.** `/ask` 23.4 s on OpenAI (2026-12-15); on Groq, `/ask` 3.90 s and `/explain` 6.77 s over 3 and 5 requests (2026-12-14) |
| Cost | Average LLM cost per agent request | < $0.02 | **Met.** $0.0075 for an answered `/ask` (2026-12-16) and $0.0013 for `/explain` on `gpt-6-luna` (2026-12-18); $0.72 per 100 `/ask` requests on OpenAI (2026-12-15) ([cost report](../cost-report.md#cost-per-request-type)) |
| Cost | Token reduction from caching vs. uncached baseline | ≥ 40% | **Not measured as written.** The provider's prompt cache served 83.5% of `gpt-6.1-sol` input tokens at the cached rate, 58% less cost (2026-12-16); the response-cache hit rate needs staging or production logs ([cost report](../cost-report.md#caching-and-batching)) |

## 9.2 Expected benefits

- **A list analysts can work:** the payment-trouble list in tier order, with a review queue of 50 loans per tier. Ordering each tier by the rule or the model, as the check chooses, put 340 more defaults in front of analysts over 14 releases than the rule order alone.
- **Early warning beyond the obvious:** inside the list, the model finds the likeliest defaults among loans whose payment record looks mild: in tier 4 (current, late in the last 12 months) its first 50s held 255 defaults against 181 for the rule. A watch list of loans with clean payment records did not hold up, so LoanSight does not list them.
- **Explainable flags:** every flag comes with its tier and rule, its place in the tier and what orders it, the model's drivers, and a plain-English explanation that cites a Fannie Mae guide passage for each item with one; when the LLM fails, a template built from the loan's facts answers.
- **Faster analysis:** questions that take an analyst hours of SQL and spreadsheets answered in seconds (p95 23.4 s on the default provider), with the SQL and rows shown; 75% of exact questions matched the reference, so the SQL shown matters.
- **Honest modeling:** the project shows where a model helps (tiers 2, 3 and 4) and where the rule is enough (tier 1), dropped the part of the design that failed its test, and checks whether the list falls unevenly on some communities.
- **Reusable architecture:** the ingestion, lake, rules, model and agent pattern applies to other credit datasets.

---

← [8. Risks and mitigation](08-risks.md) · [Contents](README.md) · [10. Token and cost report](10-token-and-cost.md) →
