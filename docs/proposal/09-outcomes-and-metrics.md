[LoanSight proposal](../../README.md) › [Contents](README.md) › 9. Expected outcomes and metrics

# 9. Expected outcomes and metrics

## 9.1 KPIs

| Area | KPI | Target |
|---|---|---|
| Design check | Rules vs model and model vs risk points, on each of the 14 releases from March 2022 to June 2025 | Reported per release; the number of releases where the two-list design holds is stated |
| Lists | Payment-trouble list: share of next-year defaults caught | Measured 69% at 3.7% of loans in 2024; reported for every replay release |
| Lists | Tier order: default rate in the first 5% and 10% of the list | Measured 67% / 56%; reported for every replay release |
| Lists | Hidden-risk list: default rate in the top 0.5% vs the risk-points ranking | Measured 2.74% vs 1.28%; must stay above the ranking at every retrain (decision rule 2) |
| Model | Calibration: mean predicted vs actual default rate | Measured 0.67% vs 0.74%; reported per release |
| Fairness | Flag rates and precision by state and HMDA metro group | Reported for every release; large gaps explained or investigated |
| Pipeline | Each release: flags computed, model retrained, every active loan scored | 100% of active loans scored; every score linked to a model version |
| Pipeline | Throughput: one acquisition quarter, raw to gold | Measured and reported; target to be set after the first full run |
| Pipeline | Data-quality checks passing per load | 100%; failures stop the run |
| Agent | Portfolio Analyst execution accuracy (golden set) | ≥ 85% |
| Agent | Risk Explainer faithfulness (rubric) | ≥ 4.0 / 5 average; 0 ungrounded numbers |
| Guardrails | Red-team attacks blocked | Reported as blocked / set size |
| API | `/loans/{loan_id}` (listed loans) and `/watchlist` p95 latency | < 1 second |
| API | `/loans/{loan_id}` for a loan on neither list, p95 latency | < 3 seconds |
| API | `/ask` and `/explain` p95 latency | < 10 seconds |
| Cost | Average LLM cost per agent request | < $0.02 |
| Cost | Token reduction from caching vs. uncached baseline | ≥ 40% |

## 9.2 Expected benefits

- **A list analysts can work:** the payment-trouble list in an order that puts the likeliest defaults first.
- **Early warning beyond the obvious:** a watch list of loans with clean payment records that carry hidden risk, which rules cannot find, with a short queue reviewed each release.
- **Explainable flags:** every flag comes with its reason and a plain-English explanation grounded in Fannie Mae guidance.
- **Faster analysis:** questions that take an analyst hours of SQL and spreadsheets answered in seconds, with the SQL shown.
- **Honest modeling:** the project shows where a model helps and where simple rules are enough, and checks whether the lists fall unevenly on some communities.
- **Reusable architecture:** the ingestion, lake, rules, model and agent pattern applies to other credit datasets.

---

← [8. Risks and mitigation](08-risks.md) · [Contents](README.md) · [10. Token and cost report](10-token-and-cost.md) →
