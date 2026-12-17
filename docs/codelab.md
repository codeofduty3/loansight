summary: LoanSight walkthrough: an agentic big-data platform that flags active Fannie Mae loans likely to default, as one payment-trouble list in four tiers, each tier ordered by a payment rule or a model.
id: loansight-proposal
categories: data-engineering,duckdb,spark,airflow,langgraph,mcp,fastapi,streamlit
environments: Web
status: Published
authors: Julio Sepulveda, Kahan, Dany
feedback link: https://github.com/codeofduty3/loansight/issues

# LoanSight: Design and Architecture

## Overview
Duration: 2:00

LoanSight takes in each Fannie Mae Single-Family Loan Performance release and **flags active loans likely to default in the next 12 months**. Analysts review the flags, see why each loan was flagged, and ask questions in plain English through an agent-driven app.

**DAMG 7245 Big Data and Intelligent Analytics, Fall 2026 · Final Project**

| | |
|---|---|
| Team | Julio Sepulveda (data engineering), Kahan (LLM and agents), Dany (cloud, application and ML) |
| Proposal submitted | December 7, 2026 (revised); frozen at the [`proposal-submission`](https://github.com/codeofduty3/loansight/tree/proposal-submission) tag |
| Design changed | December 11, 2026: one list instead of two (this Codelab) |
| Final delivery | December 18, 2026 |

**Default** means 90 or more days behind on payments (outside an approved forbearance, a temporary pause in payments), or a loan that ends in foreclosure, a short sale or a similar loss.

Each release produces **one list, the payment-trouble list**:

| Step | What it does |
|---|---|
| **Which loans** | Every loan with payment trouble: 30+ days late now, late in any of the last 12 months, or in forbearance now or in the last 6 months (about 3.7% of active loans, roughly 400,000 a release) |
| **Tiers** | Each loan gets a severity tier, from 1 (60+ days late) to 4 (current now, late in the last 12 months). The list is always in tier order |
| **Order inside a tier** | Either a fixed payment-rule order or a logistic regression model's probability of default, chosen for each tier at each release by whichever caught more defaults in the tier's first 50 loans on recent releases |
| **Review queues** | Analysts review the 50 highest-ranked loans with no review yet, in each tier |

Loans with a clean payment record are not listed. The proposal also had a second, **hidden-risk list** of clean-record loans ranked by a model; the wider check on 14 releases dropped it (see **What changed the design**).

The platform has four parts:

- **Data engineering:** Airflow and Spark on AWS EC2 load every loan from 2019 Q1 onward from the Fannie Mae API, plus HMDA, into S3 bronze, silver and gold Parquet layers, with data-quality checks that stop the run on failure.
- **Data science:** a rules engine with severity tiers and an order for each tier, and a model retrained each release on payment-trouble loans.
- **Agents:** a LangGraph router, a Risk Explainer and a Portfolio Analyst that reads the data through an MCP server.
- **Application:** a FastAPI backend on an AWS EC2 instance ([API spec](https://loansight-api-docs-staging.vercel.app)) and a Streamlit front end on the same instance, with no password.

**Status:** the rules, tiers and rule order are built; the model, the order check and the review queues are being built. The current design is in the repository's [`docs/`](https://github.com/codeofduty3/loansight/tree/staging/docs) folder, starting with [`model.md`](https://github.com/codeofduty3/loansight/blob/staging/docs/model.md).

## The problem
Duration: 2:00

Fannie Mae publishes loan-level origination details and month-by-month payment history. The data is valuable but hard to use:

- **Volume:** one row per loan per month. The 2020 Q1 file alone is 8.46 GiB uncompressed and 28.3 million loan-month rows.
- **Structure:** pipe-delimited files with no header row and a layout that changes between releases (118 positions in the November 2026 glossary, 114 fields per row in the files). The values are clean; the work is turning monthly rows into something an analyst can use.
- **Too many flags, no order:** loans with payment trouble are about 3.7% of active loans each release, roughly 400,000 loans a release across loans acquired since 2019. No team can review that many one by one, so the order inside each tier decides which loans an analyst sees first.
- **Risk without a payment signal is too thin to act on:** in our 2024 test releases, about a third of next year's defaults came from loans with clean payment records. But even the model's top 0.5% of those loans defaulted at only 0.78–3.57% across 14 releases, so at least 96 in 100 loans an analyst reviewed there would not default.
- **Access:** analysts who are not data engineers cannot easily query the data or see why a loan was flagged.

Stakeholders: credit risk analysts, loss mitigation and servicing teams, housing finance agencies, regulators and researchers.

**Where LoanSight fits.** Fannie Mae and commercial vendors (ICE, CoreLogic, Moody's Analytics and others) already run credit models on fuller data. LoanSight is an open, reproducible reference pipeline on public data: scoring that uses only data available at each release, a published comparison of rules and model, plain-English explanations and a fairness check.

## Data sources and scope
Duration: 3:00

| Source | Why we need it |
|---|---|
| Fannie Mae Single-Family Loan Performance Data: every loan acquired from 2019 Q1 onward (about 14.6 million loans), with each new acquisition quarter added as it is published, and monthly performance through the latest release (June 2026 today) | Everything the list and the model use |
| HMDA, aggregated to metro × year | The fairness check: Fannie Mae's files have no demographics, so HMDA is the only way to see whether the list falls more heavily on some communities |
| Fannie Mae Selling Guide, Servicing Guide and data glossary | Guidance passages for the Risk Explainer |
| FHFA house prices, BLS unemployment, FRED mortgage rates | Stretch goal: candidate model inputs, kept only if they pass a decision rule |

**All loans, no sampling.** The pipeline loads every loan. The prototype notebooks and the design checks of December 10–11 used a 20% sample (3,130,847 loans, counted from the 24 sample files on 2026-12-14); the confirmation before the live release uses the loans outside it.

**Access pattern:** the Fannie Mae API uses OAuth client credentials and returns signed S3 links that expire in about an hour, so each download requests its link right before fetching. Each release re-delivers every acquisition quarter with its full history; the pipeline writes only the new months.

## Architecture
Duration: 3:00

Everything runs on AWS (us-east-1) and is created with Terraform.

1. **Airflow** (Docker on a processing EC2 instance, r6i.2xlarge, started daily by EventBridge Scheduler and stopped when the run ends) checks for a new release, requests each quarter's signed link and lands the zip in **S3 bronze**.
2. **Spark** on the same instance detects the file layout (`layouts.yaml`), types the fields and writes **silver**. Checks for corrections, row counts and value ranges stop the run on failure.
3. Spark builds, for each quarterly release, one row per active loan described with only data available at that release (`loan_snapshots`), and the 12-month outcome in its own table (`loan_outcomes`). This is **gold**.
4. The **rules engine** flags loans with payment trouble, assigns tiers and orders each tier by its rule. The **model** is retrained on payment-trouble loans, calibrated, checked against the current model, and scores the payment-trouble loans. The **order check** picks the rule or the model for each tier. The list and each tier's order go to **watchlist**.
5. `export_serving` writes a DuckDB file (the list, listed loans, summaries, `loan_index`) to S3. The API instance downloads it each release.
6. **FastAPI** on an always-on API EC2 instance (t3.medium, Caddy for HTTPS) serves the app and runs the **LangGraph agents**, which read data only through an **MCP server**. LLM calls go through **LiteLLM** (OpenAI `gpt-6-luna` by default, then Groq and OpenRouter as fallbacks).
7. **Streamlit** is the user interface: one container per environment on the API instance, next to the API, behind Caddy, with no password.

Review decisions, LLM call logs and the response cache live in SQLite on the API instance, which is copied to S3 after every review and nightly.

![LoanSight cloud architecture](images/architecture/loansight_architecture.png)

The data flow, the Airflow DAGs and the Terraform resources are in [`docs/architecture.md`](https://github.com/codeofduty3/loansight/blob/staging/docs/architecture.md).

## Bronze, silver and gold layers
Duration: 3:00

| Layer | Contents | Tables |
|---|---|---|
| Bronze | Zips as downloaded, kept only for the latest release (lifecycle rule, about 100 days) | `bronze/fannie_mae/zip/{release}/{yyyyQq}.zip`, `bronze/hmda/{year}.csv` |
| Silver | Typed Parquet, all loans, category codes kept as published; partitioned by acquisition quarter, sorted by loan ID; grows by the new months each release | `fannie_origination` (1 row per loan), `fannie_performance` (1 row per loan-month), `hmda_clean` |
| Gold | Partitioned by release, sorted by loan ID; each release written once (outcomes updated as they become known) | `loan_snapshots`, `loan_outcomes`, `loan_flags`, `loan_scores`, `watchlist`, `list_movement`, `model_registry`, `hmda_context`, `fairness_report` |

Every column of every table is listed in [`docs/data.md`](https://github.com/codeofduty3/loansight/blob/staging/docs/data.md).

**Data engineering challenges** the pipeline handles:

- **Layout changes:** no header row. Each file's field count picks a known layout from `layouts.yaml`; an unknown count stops the load, and a daily task warns when Fannie Mae's glossary changes.
- **Corrections:** each release re-sends past months. Row counts and a fingerprint per month catch changes; small corrections rewrite that quarter, large ones stop the run.
- **Monthly rows to release snapshots:** hundreds of millions of loan-month rows become one row per active loan per release (about 11 million rows a release).
- **Point in time:** no feature may use a month after the release. The check (blank later months, features must not change) runs on a sample of loans every release.
- **Forbearance:** delinquency during approved forbearance is not a default, and the forbearance field is blank throughout 2019.

Each release has a manifest with every file's size, checksum, row count and check results.

## Default label and the list
Duration: 3:00

- **Default:** 90+ days delinquent (field 40 ≥ 3) outside forbearance (field 102 ≠ F), or a default zero-balance code (02, 03, 09, 15).
- **Label:** at each release, for each active loan not already in default, did it default in the **next 12 months**? A loan that prepays inside the window counts as 0.
- **Point in time:** every input must have been known at the release. Fields filled only at or after a default (foreclosure dates, losses) are never inputs.

**The payment-trouble list (rule R9) and its tiers** (each loan gets the first tier it meets):

| Tier | Condition | Share of the list | Default in next 12 months (2024 test) |
|---|---|---|---|
| 1 | 60+ days late now | 8% | 66% |
| 2 | 30 days late now | 22% | 21% |
| 3 | In forbearance now or in the last 6 months | 2% | 14% |
| 4 | Current now, late in the last 12 months | 68% | 6% |

**Rule order inside each tier** (`r2`, chosen on 18 releases from March 2021 to June 2025 by a rule fixed before the run):

| Tier | Sorted by, in order |
|---|---|
| 1 | Most months behind now, then lowest credit score |
| 2 | In forbearance now first, then most late months in the last 12, then lowest credit score |
| 3 | Most recent late payment, then lowest credit score |
| 4 | Most late months in the last 12, then most recent late payment, then lowest credit score |

**Model order.** A logistic regression (`L43`) trained only on payment-trouble loans, on 43 inputs from origination details, payment history, loan age, rate change and servicer, gives each payment-trouble loan a calibrated probability of default. The 43 are the inputs a lasso check kept out of `L_trouble_v2`'s; on the loans outside the development sample they caught as many defaults as the full set. A tier ordered by the model lists its loans by that probability, highest first.

**Retraining each release:** train on every payment-trouble loan in the 8 most recent releases with complete 12-month outcomes, hold out the most recent complete release to calibrate and compare, and replace the current model only if the refit's top 10% of tiers 1, 2 and 4 holds at least as many defaults. Every score is stored with its model version.

**Order check, each release:** for each tier, compare the model's first 50 loans with the rule's first 50 on the held-out release. A tier uses the model only if, summed over the latest 4 held-out releases, the model's first 50 held more defaults; otherwise, or on a tie, it uses the rule. The list, the API and the app show which order each tier uses.

The full specification is [`docs/model.md`](https://github.com/codeofduty3/loansight/blob/staging/docs/model.md).

## Proof of concept
Duration: 4:00

The prototyping work is in the repository as executed notebooks:

| Notebook | What it shows |
|---|---|
| [01 Ingestion and sampling](https://github.com/codeofduty3/loansight/blob/staging/research/notebooks/01_ingestion_and_sampling.ipynb) | API flow, layout and sample-share gates, manifest with checksums |
| [02 Schema and data quality](https://github.com/codeofduty3/loansight/blob/staging/research/notebooks/02_schema_and_data_quality.ipynb) | Field counts, duplicates, missing and out-of-range values, forbearance coding |
| [03 Default label](https://github.com/codeofduty3/loansight/blob/staging/research/notebooks/03_default_label.ipynb) | Label rebuilt from monthly records and checked against the modeling table |
| [04 Context sources](https://github.com/codeofduty3/loansight/blob/staging/research/notebooks/04_context_sources.ipynb) | HMDA, FHFA, BLS and FRED coverage |
| [05 Models and decision rule](https://github.com/codeofduty3/loansight/blob/staging/research/notebooks/05_models_and_decision_rule.ipynb) | Earlier origination-only model; economic features fail the decision rule |
| [06 EDA](https://github.com/codeofduty3/loansight/blob/staging/research/notebooks/06_eda.ipynb) | Distributions, forbearance spike, refinance wave |
| [07 Simple rules](https://github.com/codeofduty3/loansight/blob/staging/research/notebooks/07_rules_baseline.ipynb) | Payment and loan-detail rules at every release, 2019–2021 |
| [08 Model vs rules](https://github.com/codeofduty3/loansight/blob/staging/research/notebooks/08_model_vs_rules.ipynb) | Model trained on 2019, tested on 2021 |
| [09 Model vs rules after the pandemic](https://github.com/codeofduty3/loansight/blob/staging/research/notebooks/09_model_vs_rules_2024.ipynb) | Model trained on 2021–2022, tested on 2024; tiers; loans with clean payment records |

The design checks of December 10–11 are scripts with their saved output in [`risk/analysis/`](https://github.com/codeofduty3/loansight/tree/staging/risk/analysis): the tier orders (`tier_order.py`, `tier_order_r2.py`) and the model against the rule order inside each tier ([`queue_v2_r2/`](https://github.com/codeofduty3/loansight/blob/staging/risk/analysis/queue_v2_r2/README.md)).

Key audit results on the 2020 Q1 full file: 114 fields in every row, 0 duplicate loan-month pairs, 0.05% null credit score, peak forbearance 5.5% of loan-months (May 2020).

**AI service prototype** (Kahan, branch [`kahan/ai-service`](https://github.com/codeofduty3/loansight/tree/kahan/ai-service)). A Streamlit app that runs the whole agent stack on real Fannie Mae data (20% sample, 2019 Q1 and 2020 Q1 loans) in one process:

- **MCP server** with read-only tools over a DuckDB serving file, the model and the guidance index, with every call audited.
- **SQL safety:** a `sqlglot` validator and a DuckDB connection with no file or network access; 28 attack queries in the tests, all rejected.
- **Guidance search:** 92 passages from 11 Selling Guide sections, fastembed embeddings, exact cosine search.
- **Agents:** Portfolio Analyst (question → validated SQL → grounded answer) and Risk Explainer (score, drivers, cited passages). The routing shortcut, one-rewrite rule, template fallback and decision-language check in the final design come from here.
- **OpenAI** `gpt-6-luna`, with Groq and then OpenRouter as fallbacks, a response cache and every call logged; 54 tests; about 570 MB of memory.

It predates the list design, so for the final version its model is dropped: the agents read the stored tiers, orders, probabilities and drivers from the serving file and never score a loan themselves. Its what-if scorer (`score_loan`, `/score`) is dropped, the Risk Explainer gains Servicing Guide passages on payment trouble, LLM calls move to LiteLLM, and responses take the shape in the API spec.

## What the prototype found
Duration: 3:00

These findings from notebooks 07–09 shaped the proposal. The next section shows how the wider check changed it.

**1. Simple payment rules were strong in 2019–2021.** Flagging every loan with payment trouble picked out about 4% of loans and caught 69% of next year's defaults. Thresholds on credit score, DTI or LTV alone were weak.

**2. A model trained on the pandemic year failed on 2021.** Trained on 2019 releases (outcomes in 2020) and tested on 2021, it lost to the rules: 69% of defaults caught against the rule's 77% at the same list size. In 2020, defaults came from borrowers with clean records, so the model learned the wrong lessons. **So the model is retrained every release on a rolling window of recent data.**

**3. In 2024, on loans with payment trouble, the model only tied the rules** at the same list size, and "60+ days late" still beat it. The tiers also beat that model at the top of the list (67% vs 59% default in the first 5%). That model was trained on every loan; the list now uses one trained only on payment-trouble loans (next section).

**4. In 2024, on loans with clean payment records, the model beat every simple ranking we tried.** Same list size inside this group (base rate 0.24%):

| List | Model | Origination features only | Lowest credit score first | Risk points |
|---|---|---|---|---|
| Top 0.5% | **2.74%** default | 2.24% | 1.22% | 1.28% |
| Top 1% | **2.26%** | 1.87% | 1.13% | 1.02% |
| Top 5% | **1.32%** | 1.18% | 0.91% | 0.94% |

Risk points: one point each for credit score under 660, DTI over 45% and LTV over 95%. This was the case for the proposal's hidden-risk list. It did not hold up across 14 releases (next section).

**5. Calibrated probabilities were close in 2024:** 0.67% predicted against 0.74% actual. In the 2021 test they were off by more than double.

**Earlier work, origination-only model:** logistic regression, out-of-time AUC 0.795 (train on loans acquired in 2019, test on 2020–2021). Economic features failed a decision rule set before testing.

## What changed the design
Duration: 4:00

The proposal rested on one test year, so it planned a wider check on every quarterly release from March 2022 to June 2025 (14 releases), each with the model the retraining rule would have produced at the time. The dry run on the 20% sample (December 10–11, 2026) changed the design.

**1. The hidden-risk list did not hold up.** On clean-record loans, the model's top 0.5% defaulted at 0.78–3.57% and beat the risk-points ranking in only 9 of 14 releases. At least 96 in 100 loans an analyst reviewed there would not default. **The hidden-risk list is dropped.**

**2. Inside the tiers, a model trained on payment-trouble loans beat the rule order in tiers 2, 3 and 4.** Defaults per 100 loans in each tier's first 50, rule / model, with the releases where the model was ahead (`L_trouble_v2`, walk-forward retraining, 14 releases):

| Tier | Random pick | All 14 releases | 2020 in training (8) | No 2020 in training (6) |
|---|---|---|---|---|
| 1 | 61 | **91** / 67 (2 of 14) | **95** / 55 (0 of 8) | **85** / 83 (2 of 6) |
| 2 | 21 | 35 / **51** (8 of 14) | 34 / **38** (3 of 8) | 37 / **68** (5 of 6) |
| 3 | 11 | 27 / **38** (9 of 14) | 29 / **36** (4 of 8) | 25 / **40** (5 of 6) |
| 4 | 4 | 25 / **40** (9 of 14) | 19 / **23** (4 of 8) | 33 / **63** (5 of 6) |

Releases up to December 2023 were scored by models whose training window includes 2020; from March 2024 the windows start in 2021, as every later release's will. **So any tier can be ordered by the rule or the model, and the order check picks one each release.** Today it would pick the rule for tier 1 and the model for tiers 2–4.

**3. A better rule order.** Sorting tier 1 by months behind first, and tier 2 by late months in the last 12 after forbearance, put 19% more defaults in tier 1's top 10% and 8% more in tier 2's, summed over 18 releases (r2, adopted by a rule fixed before the run).

**4. A model trained on every loan did worse inside the tiers.** Its top 10% held fewer defaults than the r2 order in every tier (tier 4: 6,867 against 11,488), so the model now trains on payment-trouble loans only.

**Limits.** The rule order and the model were both chosen on the same 20% sample and releases, and the split by 2020 was made after the results were seen. A test fixed before the run (a 250-loan queue from tiers 2 and 4 together) caught more defaults with the model, 342 against 287, but the model was ahead in 8 of 14 releases, short of the 10 it needed. So the design is **confirmed on the loans outside the sample** before the live release (rule 0, next section).

## Evaluation and decision rules
Duration: 2:00

- **Same list size:** every comparison gives the model and the rule the same number of loans from the same tier, and reports defaults among them per 100 loans alongside the tier's own default rate.
- **Out of time:** train on earlier releases, calibrate on a later one, test on releases whose outcomes come after both.

**Decision rules (fixed on December 11, 2026, before the confirmation runs):**

0. **Confirmation on loans outside the sample.** Replay the 14 releases from March 2022 to June 2025 on every loan not in the 20% development sample, with walk-forward retraining and the order check. The design is confirmed if the per-tier choice's review queues (the first 50 of each tier, summed over tiers 1–4 and the 14 releases) hold more defaults than the rule order's, with a 95% bootstrap interval above zero. If it fails, every tier uses the rule, and the final report says so.
1. **Champion check:** a refit replaces the current model only if it does at least as well on the held-out release.
2. **Order check:** a tier uses the model only while its first 50 beat the rule's over the latest 4 held-out releases. Otherwise the tier uses the rule, and the app says so.
3. **Stretch goals,** each kept only under its rule: XGBoost (must beat logistic regression by 0.005 AUC on every seed) and economic features (0.005 AUC on every seed, bootstrap interval above zero).

**Each release:** the order check per tier; calibration (mean predicted against actual, Brier score) on payment-trouble loans; and the **fairness check**, the flag rate of the list and of each review queue, and the precision of each queue, by state and by HMDA metro group (minority applicant share, and share of applicants 62 or older). Metro-level data cannot show how any individual borrower was treated; the report says so.

## Agents
Duration: 3:00

The rules and the model produce the flags and their order. The agents explain them and answer questions about the data; they never score or flag a loan.

- **Router** (`llm-small`): sends each request to the Risk Explainer, the Portfolio Analyst or a polite refusal.
- **Risk Explainer** (`llm-large`): explains why a loan is on the list: the rule that fired and its tier, its place in the tier and whether the rule or the model orders that tier, and its payment history, with Servicing Guide passages on delinquency, forbearance and workouts. When a model scored the loan, it adds the probability and the model's main drivers.
- **Portfolio Analyst** (`llm-large`): writes SQL from the schema, a validator checks it (SELECT only, approved tables, mandatory LIMIT), and up to two retries fix rejected queries. The answer may use only numbers returned by the query.

**Data access through MCP.** The agents never touch the data directly. A read-only MCP server (`loansight-data`) offers six tools over the serving file: `get_loan`, `search_guidance`, `list_tables`, `describe_table`, `schema_overview` and `run_sql`. HMDA data is not reachable from it.

**Guidance search.** No vector database: the guide passages and their fastembed embeddings are two files in S3, searched by exact cosine similarity.

**Shortcuts, rewrites and fallbacks.**

- A question that contains a loan ID goes straight to the Risk Explainer, without calling the router model.
- If an explanation fails the grounding check (a number not from a tool, a citation not retrieved, or credit-decision language), it is sent back to the LLM once with the problems listed.
- If the LLM is unavailable or both attempts fail, the Risk Explainer returns a **template explanation** built only from the loan's facts (its tier and rule, its place in the tier and the tier's order, and the probability and top 3 drivers when it has them, each with its value, the typical range of the list and the change its weight makes to the odds of default, in percent), labeled as such.
- The Portfolio Analyst's narrative sees at most 50 rows; the app shows every returned row.

**LLM access.** LiteLLM maps the aliases `llm-small` and `llm-large` to a provider in `llm_config.yaml`: OpenAI `gpt-6-luna` by default, Groq's gpt-oss and then OpenRouter as fallbacks, and Anthropic models as a one-line change. Replies are cached per release, and each request has a time limit. All outputs are Pydantic models, for example `FlagExplanation{tier, reason, order_source, pd_calibrated, top_drivers[], narrative, driver_explanations[], caveats, template}`.

**What the API returns.** `/ask` and `/explain` share one response shape: a `trace_id`, a `status` (`answered`, `fallback`, `needs_confirmation`, `needs_clarification`, `refused` or `error`), the release, the answer, whether it is grounded, whether a fallback was used, warnings, token usage and cost, and latency. `/ask` adds the route, SQL and rows; `/explain` adds the explanation and its citations. A fallback is still a normal response, so the app always has something to show.

## Guardrails and human review
Duration: 2:00

| Layer | Mechanism |
|---|---|
| Input | Length limits, prompt-injection detection, topic filter, refusal of protected-attribute requests |
| SQL | `sqlglot` validation, table allowlist, mandatory LIMIT, read-only DuckDB connection |
| Output | Pydantic schemas, a grounding check that every number came from a tool, required citations |
| Fair lending | No protected attributes or area-level proxies as model inputs; HMDA demographics used only in the fairness check |
| No credit-decision language | A check rejects wording such as "approve the loan" or "not creditworthy"; the text is rewritten once, then falls back. Flags and scores are described as signals for review |
| Fallbacks | Retry with backoff, then the same model on OpenRouter, then a template explanation from the loan's facts (for chat, the query results without a narrative); a failed retrain keeps the previous model; a tier whose order check doesn't pick the model uses the rule |

**Human review.** Each release, analysts work a **review queue in each tier**: the 50 highest-ranked loans in that tier with no review yet, in the tier's order. They confirm or dismiss each flag, with a reason required to dismiss. A reviewed loan leaves the queue and the next one takes its place; confirmed loans are tracked on their own page with their tier, rank and probability at the time and what happened to them since. A review records the analyst's judgment; it does not change the loan, its score or the list. Queries above a cost threshold need confirmation, and low-confidence answers are labeled.

## API and application
Duration: 3:00

**API.** The full contract is an OpenAPI 3.1 (Swagger) spec: browse it at [loansight-api-docs-staging.vercel.app](https://loansight-api-docs-staging.vercel.app) or read [`docs/api/openapi.yaml`](https://github.com/codeofduty3/loansight/blob/staging/docs/api/openapi.yaml). It has 14 endpoints: loan lookup; the list with its summary and movement; each tier's review queue, reviews and confirmed loans; the agents (`/explain`, `/ask`); portfolio and fairness summaries; releases; the model registry; and health. The list and each release say which order each tier uses.

**Application.** A private Streamlit app. Every page has a release selector (replay March 2022 – June 2025, outcomes so far through March 2026, live June 2026) and a **Find a loan** box that opens any loan, on the list or not.

1. **Payment-trouble list:** counts by tier and which order each tier uses (rule or model), a movement table since the previous release (newly late, worse, recovered, defaulted, paid off), counts by state or other group; clicking a number lists those loans, with a CSV download.
2. **Review queues:** each tier's 50-loan queue with its rank, reason, probability and top drivers when the model scored it, and confirm or dismiss for each flag.
3. **Confirmed loans:** every confirmed loan, with when and by whom, its probability then, where it is at the live release and whether it has defaulted since.
4. **Loan detail:** why it was flagged (or where it stands if it isn't on the list), details, 36 months of payments, history across releases and the Risk Explainer.
5. **Portfolio dashboard**, 6. **Fairness view**, 7. **Ask LoanSight** (chat that shows the SQL behind each answer), 8. **Releases and model**.

![Payment-trouble list wireframe](images/wireframes/payment-trouble.png)

The review-queue wireframe below was drawn for the proposal's hidden-risk list; the app uses its layout for each tier's queue.

![Review queue wireframe](images/wireframes/hidden-risk.png)

![Loan detail wireframe](images/wireframes/loan-detail.png)

Wireframes for every page are in [`docs/images/wireframes/`](https://github.com/codeofduty3/loansight/tree/staging/docs/images/wireframes).

## Testing, evaluation and cost
Duration: 2:00

- **Unit tests:** layout detection and parsing, type casting, label logic, rule flags, tiers and their order, point-in-time checks, HMDA aggregation, SQL validator, Pydantic models, LLM wrappers with mocked responses.
- **Integration tests:** the pipeline on a small committed sample, including a corrupted file the data-quality checks must stop; every API endpoint; agent flows with recorded LLM responses.
- **CI (GitHub Actions):** lint, unit tests, integration tests and Docker build on every pull request.
- **LLM evaluation:** a golden question set for the Portfolio Analyst, rubric grading for the Risk Explainer, and a red-team set for the guardrails.
- **Cost:** every LLM call is logged with tokens, latency and cost. Prompt caching, response caching and the smaller model for routing keep the cost per request low.

## Plan and team
Duration: 2:00

| Milestone | Focus | Owner |
|---|---|---|
| M1–M2 | Ingestion, the big-data pipeline, data-quality checks, the backfill of past releases and the serving file | Julio |
| M3 | Rules engine, tiers and their rule order; the model trained on payment-trouble loans, with retraining and calibration; the order check; the confirmation on loans outside the sample (rule 0); scores for every replay release; review queues; fairness check | Dany |
| M4 | Agents starting from Kahan's prototype (LiteLLM, the shared response shape, Servicing Guide passages, no what-if scorer), RAG, MCP server, prompts, guardrails and LLM evaluation | Kahan |
| M5 | FastAPI read endpoints and `/ask` and `/explain`, as in the API spec | Dany / Kahan |
| M6 | Streamlit app, following the wireframes | Dany |
| M7 | Cloud deployment: Terraform for EC2, S3, IAM, ECR and EventBridge; the Streamlit app on the API instance | Dany / Julio |
| M8 | Tests, CI and evaluation | All |
| M9 | Update and redeploy the Codelab, video, README and cost report | All |

The dry run of the wider check on the 20% sample is done (December 10–11) and set the design above. **Next is the confirmation (rule 0)** on the loans outside the sample, once the backfill has loaded the past releases. **If time runs short,** the minimum version is the rules, tiers and rule order for every release, with a review queue of 50 per tier, and the live June 2026 release; then the model and the order check, with rule 0's confirmation.

Work is tracked on the [build board](https://github.com/orgs/codeofduty3/projects/1) and in [`docs/project-plan.md`](https://github.com/codeofduty3/loansight/blob/staging/docs/project-plan.md).

Final delivery: December 18, 2026.
