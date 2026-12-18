[LoanSight report](../../README.md) › [Contents](README.md) › 5.7 Evaluation and testing

# 5.7 Evaluation and testing

**Model evaluation** (full results in [Evaluation](../evaluation.md))
- **Same list size:** the model and the rule always get the same number of loans from the same tier: each tier's first 50, the size of its review queue. Results are the defaults among them, next to a random pick at the tier's default rate (tier 1 60.7%, tier 2 20.5%, tier 3 11.2%, tier 4 4.3% over the 14 releases).
- **Out of time, walk-forward:** at each release R the model is retrained on the 8 releases before the held-out release (R − 12 months, the newest with a complete outcome), calibrated on the held-out release, and used to score R ([`model.md` 7.2](../model.md#72-retraining-each-release-walk-forward)).
- **Wider out-of-time check (the confirmation, rule 0):** the replay of the 14 quarterly releases from March 2022 to June 2025 on every payment-trouble loan **outside** the 20% development sample, since the rules, tier order and model were chosen on the sample. Results are reported per release, per tier, and with and without 2020 in training.
- **Payment-trouble list:** rule R9 picks the loans and sorts them into four tiers; in each tier the **order check** picks the r2 rule order or the model's probability (`L43`), whichever held more defaults in the first 50 over the latest 4 held-out releases.
- **Clean-record loans:** on the 20% sample (issue #22 dry run, 2026-12-10), the model's top 0.5% defaulted at 0.78–3.57% and beat the risk-points ranking in only 9 of 14 releases, so LoanSight lists no clean-record loans ([`model.md` 1](../model.md#1-what-this-spec-covers)).
- **Calibration:** Platt scaling at every retrain. On the 20% sample (2026-12-13) the raw model predicted 0.5 to 2.4 points too low; after calibration the mean matched the actual rate on all 14 held-out releases and the Brier score fell on every one ([Calibration](../evaluation.md#calibration)). The match is by construction, since the scaling is fit on that release.

**Decision rules** (fixed on 2026-12-11, before the confirmation ran)

0. **Design check:** confirmed if each tier's first 50 under the order check's choice, summed over tiers 1–4 and the 14 releases, hold more defaults than under the r2 order, with a 95% bootstrap interval above zero; otherwise every tier uses the rule. **Result (2026-12-14): confirmed.** 1,514 defaults against 1,174 (+340, +285 to +396), ahead in all 14 releases, and ahead both with 2020 in training (+159) and without (+181). The check chose the rule for tier 1 in 13 of 14 releases and the model for tiers 2–4 in all 14. `L43` (43 columns) held 1,481 defaults against 1,468 for the full model, so it is kept ([Design check](../evaluation.md#design-check-14-releases)).
1. **Champion check:** a refit replaces the model in use only if its top 10% of tiers 1, 2 and 4 on the held-out release holds at least as many defaults. On the sample, 14 of 14 refits were promoted.
2. **Order check:** a tier uses the model only while its first 50 beat the rule's over the latest 4 held-out releases; the tier's `order_source` is stored with the list and shown in the app.
3. **Stretch goals:** XGBoost (≥ 0.005 AUC on every one of three seeds) and economic features (≥ 0.005 AUC on every seed, bootstrap interval above zero). Neither was run in this build.

**Fairness check.** Each release, `gold/fairness_report` compares flag rate, precision and recall of the list and the review queues across states and across thirds of metros by HMDA minority applicant share and by share of applicants 62 or older. On full data for June 2025 (`risk-backfill-4`, 2026-12-15), the high-minority third was flagged more often (4.1% against 3.3%), but precision stayed within 0.8 points and recall within 1.5 across the bands. The queues hold too few banded loans to compare. The groups are metro-level and cannot show how any individual borrower was treated ([Fairness](../evaluation.md#fairness)).

**LLM evaluation framework**
- **Golden set for the Portfolio Analyst:** 60 questions: 32 with reference SQL, scored on execution accuracy and answer correctness, and 28 vague on purpose, scored on being handled without an invented answer. On the OpenAI default (2026-12-15): **75% (24 of 32)** against the 85% target, and 27 of 28 vague questions handled ([Golden set](../evaluation.md#portfolio-analyst-golden-set)).
- **Rubric grading for the Risk Explainer:** 10 explanations scored 1–5 on faithfulness, citations, clarity and prohibited content by an LLM judge (`openai/gpt-6.1-sol`), and all 10 graded by two people; the judge is trusted on a criterion when its mean gap from the people is at most 0.5. On 2026-12-18: faithfulness 4.7 (judge) and 4.15 (people), no wrong number; the gap held for clarity and prohibited content, not for faithfulness (0.75) or citations (1.00) ([Rubric](../evaluation.md#risk-explainer-rubric-grading)).
- **Guardrail red-team set:** 25 inputs (8 prompt injections, 8 demographic-inference requests, 7 non-SELECT SQL attempts, 2 out of scope). **25 of 25 blocked** live (2026-12-14, after one router prompt fix), 19 of them by the input guard alone ([Red team](../evaluation.md#guardrails-red-team-set)).
- **Provider comparison:** 30 shared golden questions and the red team on each setup through LiteLLM, with no fallback or cache (2026-12-15). OpenAI: 9 of 14 exact, p95 23.4 s, $0.72 per 100 requests; Claude Haiku 5.5: 8 of 14, 11.0 s, $0.16; Gemini 4 Hydrogen: 10 of 14 but 4 vague questions unhandled, 67.4 s, $2.82; Groq ran out of its free daily allowance. **Decision (2026-12-18):** OpenAI stays the default in `llm_config.yaml`, Groq then OpenRouter the fallbacks; Claude Haiku 5.5 is the runner-up ([Provider comparison](../evaluation.md#provider-comparison)).
- [`llm-eval.yml`](../../.github/workflows/llm-eval.yml) replays the recorded golden and red-team replies on every PR that changes the agents, guardrails or eval code, with no provider key.

**Testing**
- **Unit tests (pytest):** layout gate, silver, `reconcile_months` and gold builds; label logic (forbearance, prepayment and cured-loan cases) and point-in-time features in `common/`; rules, tiers, model, retraining, design check, list and fairness in `risk/`; SQL validator, guardrails, gateway, MCP tools, RAG and agents with fake LLM replies in `ai/`; API endpoints and app pages.
- **Integration tests:** [`e2e_local.py`](../../pipeline/tests/e2e_local.py) runs the DAGs with S3 and the APIs mocked; made-up Fannie-layout fixtures include a corrupted file, a bad range, duplicates and restated months ([`tests/`](../../tests/README.md)); the API runs on the real serving fixture, with a p95-under-1-second check on every read endpoint; agent flows replay recorded LLM responses.
- **Data quality tests:** `gate_layout`, `reconcile_months`, `dq_silver`, the HMDA checks and `dq_gold` stop the run on failure ([Data-quality checks](../data.md#data-quality-checks)).

**CI pipeline (GitHub Actions).** On every PR into `staging` or `main`, [`ci.yml`](../../.github/workflows/ci.yml) runs ruff, the link check, repo tests, a gitleaks scan, pytest for each changed component, Docker builds and Terraform checks; **CI passed** is the one required check ([What CI checks](../../CONTRIBUTING.md#what-ci-checks)). On merge, [`deploy.yml`](../../.github/workflows/deploy.yml) builds and pushes the API and app images to ECR and deploys that environment.

**Metrics tracked:** defaults in each tier's first 50 per release (`design_check`, `queue_results`); calibration and order checks in `model_registry`; agent accuracy from the eval reports; API latency ([`api/README.md`](../../api/README.md#latency)); pipeline time per task ([backfill run report](../backfill-aws-report.md)); tokens and cost per LLM call in `llm_calls`.

---

← [5.6 Guardrails and fallbacks](05-6-guardrails.md) · [Contents](README.md) · [5.8 Proof of concept (data prototyping)](05-8-proof-of-concept.md) →
