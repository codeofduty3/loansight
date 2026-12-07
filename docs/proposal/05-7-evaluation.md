[LoanSight proposal](../../README.md) › [Contents](README.md) › 5.7 Evaluation and testing

# 5.7 Evaluation and testing

**Model evaluation** (the first two items were done in the prototype; the rest are planned)
- **Same list size:** every comparison gives the model a list of the same length as the rule or ranking it is compared with, so the comparison is fair. Results are reported as the share of the list that defaults (precision) and the share of all defaults caught (recall), with the base rate.
- **Out of time:** train on earlier releases, calibrate on a later one, test on releases whose outcomes come after both. Main test: train on 2021–2022 releases, calibrate on March 2023, test on the four 2024 releases. A second test (train 2019, test 2021) shows what happens when the training period is unusual.
- **Wider out-of-time check (M3, run as soon as the M2 backfill is ready; Section 6.2):** the same comparisons, rerun on each quarterly release from March 2022 to June 2025 (14 releases), each with the model the retraining rule would have produced at the time. Results are reported per release, not only pooled, so a design that works in some periods and fails in others is visible. The comparisons and decision rules are fixed now, before these results are seen.
- **Payment-trouble list:** rule R9 and the tier order compared with the model at the same list size and review capacity.
- **Hidden-risk list:** the model compared with loan-detail rules (credit score under 660, DTI over 45%, LTV over 95%, and their combination) and with two simple rankings that work at any list size: **lowest credit score first**, and **risk points** (one point each for those three thresholds, most points first).
- **Calibration:** mean predicted against actual default rate, and Brier score, before and after calibration.

**Decision rules**

0. **Design check:** the two-list design is kept if, across the 14 releases, the model's top 0.5% of loans with clean payment records defaults more often than the risk-points ranking's in at least 10 of the 14 releases, and the tier order's first 5% of the payment-trouble list defaults at least as often as the model's in at least 10 of the 14. If not, we change the design (for example, rules only, or a model for both lists) and say so in the final report.
1. A refit replaces the current model only if it does at least as well on the held-out release (default rate in the top 0.5% of loans with clean payment records).
2. If the model ever fails to beat the risk-points ranking on the held-out release, the hidden-risk list uses the risk-points ranking instead, and the app says so.
3. **Stretch goals,** each kept only under its rule: XGBoost replaces logistic regression only if it is better by at least 0.005 AUC on every one of three seeds; economic features (estimated current LTV, change in local unemployment) are kept only if they improve AUC by at least 0.005 on every seed with a bootstrap 95% interval above zero, resampling loans rather than rows. These are the same rules used, and failed, at origination (Section 5.8).

**Fairness check.** For each release, flag rates and precision of both lists compared across states and across metro groups by HMDA demographic composition (for example, quintiles of minority applicant share) and denial rate. If one group is flagged much more often without a matching difference in actual defaults, the report shows it. This is metro-level data and cannot show how any individual borrower was treated; the report and the app say so.

**LLM evaluation framework**
- **Golden set for the Portfolio Analyst:** about 50 questions with answers computed directly in SQL; measure execution accuracy and answer correctness.
- **Rubric grading for the Risk Explainer:** faithfulness to the flag reason and drivers, correct citation use, clarity, and no prohibited content; scored 1–5 by an LLM judge, with about 20% human spot-checks to calibrate the judge.
- **Guardrail red-team set:** prompt-injection attempts, requests for demographic inference, and attempts to run non-SELECT SQL. The blocked count is reported with the set size.
- **Provider comparison:** the golden set, rubric grading and red-team set are run on each candidate setup through LiteLLM: Groq gpt-oss (default), plus one direct Anthropic model and one direct OpenAI model. The comparison covers answer correctness, the share of outputs that pass schema and grounding checks, the red-team blocked count, p95 latency and cost per request. The best setup goes in `llm_config.yaml` and the runner-up becomes the fallback. The results table is in the final report.
- The golden set runs in CI on any prompt or agent change.

**Testing**
- **Unit tests (pytest):** layout detection and parsing, type casting, label logic (including forbearance, prepayment and cured-loan edge cases), rule flags and tiers, point-in-time checks (no feature uses months after the release), HMDA aggregation, SQL validator, Pydantic models, and LLM wrappers with mocked responses.
- **Integration tests:** end-to-end pipeline on a small committed sample in the Fannie layout, including a deliberately corrupted file that the data-quality checks must stop; API tests for every endpoint; agent flows with recorded LLM responses.
- **Data quality tests:** row-count reconciliation, uniqueness, null thresholds and value ranges at each layer.

**CI pipeline (GitHub Actions).** On every pull request: lint (ruff), unit tests, integration tests on sample data, Docker build. On merge to main: build and push images, deploy.

**Metrics tracked:** list metrics per release; agent answer accuracy; API latency (p50 and p95); pipeline throughput (rows per minute per quarter); tokens and cost per request.

---

← [5.6 Guardrails and fallbacks](05-6-guardrails.md) · [Contents](README.md) · [5.8 Proof of concept (data prototyping)](05-8-proof-of-concept.md) →
