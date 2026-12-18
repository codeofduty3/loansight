[LoanSight report](../../README.md) › [Contents](README.md) › 5.8 Proof of concept (data prototyping)

# 5.8 Proof of concept (data prototyping)

This page records the proof of concept as it stood when the proposal was submitted; its numbers are the results of that work, most of them on a 20% sample. The as-built evaluation is in [5.7](05-7-evaluation.md).

Notebooks: [`research/notebooks/`](../../research/notebooks/README.md). AI service and app prototype: branch [`kahan/ai-service`](https://github.com/codeofduty3/loansight/tree/kahan/ai-service), live at [loansight-poc.streamlit.app](https://loansight-poc.streamlit.app). Notebooks 01–06 cover ingestion and sampling, schema and data quality, the default label, context sources, an earlier origination-only model and EDA. Notebooks 07–09 settle the design of the lists. Original scripts and saved outputs: [`research/data-prototyping/`](../../research/data-prototyping/README.md).

**Completed**

1. **API access.** Registered a Fannie Mae Developer Portal application, obtained OAuth client credentials, and confirmed the token flow. Requests carry the `x-public-access-token` header.
2. **Downloads.** The API returns signed S3 links that expire after about an hour, so each download requests its link immediately before fetching. Files come from the 2026 Q3 release.
3. **Schema mapping.** Mapped positions 1–110 of the November 2026 glossary (118 positions) to typed snake_case columns. Positions 111 to 114 are not used: position 111 is populated in about 6% of 2020 Q1 rows and 112–114 are empty.
4. **Sample (prototype only; the pipeline uses every loan).** Drew a 20% sample of loans per quarter for 2019 through 2024 (24 quarters, 3,130,847 loans) using `hash(loan_id) % 5 = 0` in DuckDB. For 2019–2021, measured sample share is 19.92% to 20.03% per quarter, and no loan appears in two quarters.
5. **Label verification.** Built the default label and checked it against the file layout.
6. **Rules, model and comparison.** Built the per-release loan table for every quarter-end release (one row per active loan, using only data available at that release), tested simple rules (notebook 07), and compared a model with them out of time in two periods (notebooks 08 and 09).
7. **AI service and app prototype** (Kahan, branch [`kahan/ai-service`](https://github.com/codeofduty3/loansight/tree/kahan/ai-service), `code/ai` and `code/app`). A working end-to-end slice of the agent layer on real Fannie Mae data, described below.

**AI service prototype**

A Streamlit app that runs the whole agent stack in one process: the MCP server (`loansight-data`, as a stdio subprocess), the LangGraph agents, the guidance index and a model. It runs locally with `streamlit run code/app/streamlit_app.py` and works without an LLM key (scoring and the dashboard need none, and the agents return their fallbacks).

| Part | What the prototype shows |
|---|---|
| Data | Fannie Mae 20% sample, loans acquired in 2019 Q1 and 2020 Q1, performance through June 2026, loaded with Julio's ingestion code into a DuckDB serving file |
| Model | Logistic regression on origination features, trained on 2019 Q1 and tested on 2020 Q1 (31,404 loans, 1,366 defaults): ROC-AUC 0.758, PR-AUC 0.140, top 10% of loans catches 35% of defaults; calibrated mean probability 4.31% against 4.35% actual |
| MCP server | Read-only tools over the serving file, the model and the guidance index; every call written to an audit log |
| SQL safety | `sqlglot` validator plus a DuckDB connection with no file or network access; 28 attack queries in the tests, all rejected |
| Guidance search | 92 passages from 11 Selling Guide sections, `bge-small-en-v1.5` through fastembed, exact cosine search with topic filters |
| Agents | Portfolio Analyst (question → validated SQL → grounded answer, with the SQL and table shown) and Risk Explainer (score, drivers, cited Selling Guide passages); the routing shortcuts, one-rewrite rule, template fallback and decision-language check now in Sections 5.5 and 5.6 come from here |
| LLM access | Groq `gpt-oss-120b` and `gpt-oss-20b`, OpenRouter as fallback, with a response cache and every call logged to `llm_calls` |
| Tests | 54 test functions: label edge cases, model math, SQL red team, guardrails, agents, API and the MCP server over stdio |
| Footprint | About 570 MB of memory for the API and MCP server together |

**What changes for the final version.** The prototype predates the two-list design. Its model predicts default within 36 months of origination and ranks loans in risk deciles; the final model predicts the next 12 months at each release and adds payment history (Section 5.4). Its what-if scorer (`score_loan`, `/score`) is dropped, its Risk Explainer gains a payment-trouble path with Servicing Guide passages, its LLM calls move to LiteLLM, and its responses take the shape in the API spec (Section 5.3).

**Audit checks: 2020 Q1 full file**

| Check | Result |
|---|---|
| Compressed / uncompressed size | 658 MB / 8.46 GiB |
| Loan-month rows | 28,284,929 |
| Unique loans | 683,742 |
| Duplicate loan-month pairs | 0 |
| Fields per row | 114 in every row |
| Null credit score | 0.05% of loans |
| Null LTV, DTI, MSA | 0% |
| Loan-months in forbearance | 1.48% |
| Loans with any forbearance month | 8.1% (55,481) |
| Peak forbearance share | 5.5% of loan-months (May 2020) |

Out-of-range values (credit score 300–850, LTV 1–200, DTI 0–65): none in the 2019–2021 sample ([notebook 02](../../research/notebooks/02_schema_and_data_quality.ipynb)). These checks passing is the expected result for a published dataset; they stay in the pipeline because a layout change or a bad download would show up here first.

**Discrepancy found.** The glossary says field 102 (borrower assistance plan) is populated from April 2020, but the 2020 Q1 file has values in January through March 2020. The label excludes forbearance from field 102 in all months, so this affects only the early months of 2020.

**Sample by acquisition year**

| Year | Sampled loans |
|---|---|
| 2019 | 422,380 |
| 2020 | 963,891 |
| 2021 | 954,624 |
| 2022 | 402,515 |
| 2023 | 193,646 |
| 2024 | 193,791 |
| **Total** | **3,130,847** |

The 20% sample reproduces the full-file 2020 Q1 default rate (2.00% versus 2.01%). Volume more than doubled from 2019 to 2020 with the refinance wave, then fell as rates rose.

**How we compared rules and the model.** At each quarter-end release, we split active loans into **loans with payment trouble** (30+ days late now, late in any of the last 12 months, or in forbearance now or in the last 6 months) and **loans with clean payment records** (everything else). We compared **payment rules**, which are yes/no checks on recent payments, with a logistic regression model that combines the loan's details from when it was made with its payment history. Both were given the same number of loans to flag, and we counted how many of those loans defaulted in the following 12 months.

## Finding 1: simple payment rules were strong in 2019–2021 ([notebook 07](../../research/notebooks/07_rules_baseline.ipynb))

Across the 2019–2021 releases:

| Rule | Share of loans flagged | Flagged loans that default within a year | Share of all defaults caught |
|---|---|---|---|
| R1: 30+ days late now | 1.4% | 27% | 60% |
| R2: 60+ days late now | 0.9% | 35% | 51% |
| R4: forbearance now or in the last 6 months | 1.8% | 19% | 56% |
| R9: any payment trouble (late now, late in the last 12 months, or forbearance) | 4.0% | 11% | 69% |
| Credit score under 660 | 3.2% | 2.7% | 14% |
| DTI over 45% | 12.4% | 1.2% | 23% |
| LTV over 95% | 5.0% | 1.6% | 12% |

Thresholds on loan details alone are weak: they flag loans that default only 1.5 to 4 times as often as average. In the 2019 releases, whose outcomes fall in 2020, 84% of defaults came from loans with clean payment records beforehand (the pandemic shock), so payment rules caught only 16%.

## Finding 2: a model trained on the pandemic year failed on 2021 ([notebook 08](../../research/notebooks/08_model_vs_rules.ipynb))

Trained on the 2019 releases (outcomes in 2020) and tested on 2021, the model lost to the rules. At the size of the R9 list, the rule caught 77% of defaults and the model 69%. On loans that were current (not late at the release), the rule's list defaulted at 1.9% and the model's at 1.0%. Calibration was off by more than double (1.23% predicted, 0.51% actual). The model learned from a year when defaults came from borrowers with clean records, and it could not learn forbearance at all, because that field is blank in 2019. **This suggests the training period matters and the model should be retrained on recent data.** It is one example of a shock in the training window; how much it matters in calmer periods is part of the 14-release check.

## Finding 3: in 2024, the model only tied the rules on loans with payment trouble ([notebook 09](../../research/notebooks/09_model_vs_rules_2024.ipynb))

Train on the eight 2021–2022 releases, calibrate on March 2023, test on the four 2024 releases: 8,964,520 loan-releases (one row per active loan per release), 66,327 defaults, a 0.74% base rate. A point-in-time check rebuilt the March 2024 features with every later month blanked; they were identical.

| At the same list size as… | Rule: share of defaults caught | Model: share caught |
|---|---|---|
| R2: 60+ days late now (0.3% of loans) | 25.0% | 20.9% |
| R1: 30+ days late now (1.1%) | 48.3% | 51.3% |
| R9: any payment trouble (3.7%) | 68.8% | 70.0% |

The model gains 1–3 points over most rules, and the 60+ days late rule still beats it. For ordering the R9 list, the simple tiers beat the model at the top: in the first 5% of the list, 67% of the tiers' loans default against 59% of the model's. The model does slightly better past the first quarter of the list. **On this evidence, the payment-trouble list uses the rule and the tiers,** pending the 14-release check.

## Finding 4: in 2024, on loans with clean payment records, the model beat every simple ranking we tried (notebook 09)

In the 2024 test releases, these loans are 96.3% of the book and hold 31.2% of defaults, at a base rate of 0.24% (about 1 in 420). Payment rules cannot flag them. At the same list size inside this group:

| List (share of loans with clean payment records) | Model | Origination features only | Lowest credit score first | Risk points |
|---|---|---|---|---|
| Top 0.5% | **2.74%** default (1 in 37) | 2.24% | 1.22% | 1.28% |
| Top 1% | **2.26%** | 1.87% | 1.13% | 1.02% |
| Top 5% | **1.32%** | 1.18% | 0.91% | 0.94% |
| Share of the group's defaults in the top 5% | **28%** | 25% | 19% | 20% |

The yes/no combination rule (credit score under 660 and DTI over 45%) also loses: at its list size (0.37%), its loans default at 1.25% and the model's at 2.94%. Two caveats:
- **Most of the gain comes from combining loan details.** The origination-only version gets most of the way; payment history adds a little on top.
- **It is a thin list.** About 1 in 37 loans on it defaults, against about 1 in 7 on the payment-trouble list, and the top 0.5% catches about 6% of this group's defaults. That is why the full list is a watch list, and only a queue of 50 loans per release is reviewed one by one.

## Finding 5: calibrated probabilities were close in 2024 (notebook 09)

Trained on a normal period and calibrated on March 2023, the model's mean prediction on 2024 is 0.67% against an actual 0.74% (0.49% before calibration). Calibration is a required pipeline step. In the 2021 test it was off by more than double (Finding 2), so how well it holds will be reported for every release.

## Earlier work: origination-only model and economic features ([notebook 05](../../research/notebooks/05_models_and_decision_rule.ipynb))

Trained on loans acquired in 2019 and tested on loans acquired in 2020–2021 (default within 36 months of first payment): logistic regression AUC 0.795 on all loans and 0.777 on loans that did not prepay or exit early (55% of 2020 Q1 loans prepaid within 36 months). XGBoost did not beat it meaningfully (tied on the second measure, behind on the first). Economic features at origination (FHFA house prices, BLS unemployment, FRED mortgage rates, HMDA denial rates) failed a decision rule set before testing: they lowered AUC on one label and changed nothing on the other.

**Fields checked and not available.** Credit scores at issuance and current (fields 69–72), delinquent accrued interest (85), classic FICO, Vantage and Fannie scores (glossary positions beyond the 114 in the files) and borrower income are empty or not published. The high-LTV refinance indicator (103) is `N` on every row.

**Lessons learned so far**
- The API returns signed S3 links, not records, so ingestion is a two-step request-then-download pattern. Links expire quickly.
- The files have no header row, and the layout has changed between releases, so layout versioning is required.
- In our 2024 test, once a loan had payment trouble, its payment history dominated. If that holds more widely, a model is worth adding only where that history is empty, and it has to beat simple rankings there, not just a random list.
- In our 2021 test, a model trained on an unusual period carried its lessons into a more normal year. That is why retraining on recent releases is part of the design, not an extra.
- Fannie Mae's acquisition quarter is not the origination date: 44% of 2019 Q1 acquisitions were originated in 2018, so joins must use the origination date (field 14).

**Limits**
- **The main results come from one post-pandemic test year (2024), using a 20% sample.** The 14-release check and the final evaluation are rerun on all loans. The earlier test (2021) gave the opposite answer. We do not yet know how the design does across a wider range of periods; the 14-release check (March 2022 – June 2025) is the first step, and it still covers only about three years and one rate cycle.
- Loans that started before 2019 are not in our data; by 2024 they are a small, older part of Fannie Mae's book.
- Only logistic regression has been tested for the lists, with no economic data.
- The 2024 test was designed after the 2021 test failed (Finding 2), so it is a second experiment, not a pre-registered one. The 14-release check uses the design fixed now, before we see its results.

---

← [5.7 Evaluation and testing](05-7-evaluation.md) · [Contents](README.md) · [6. Project plan and timeline](06-plan-and-timeline.md) →
