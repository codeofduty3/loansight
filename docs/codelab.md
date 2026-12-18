summary: LoanSight walkthrough: an agentic big-data platform that flags active Fannie Mae loans likely to default, as one payment-trouble list in four tiers, each tier ordered by a payment rule or a model.
id: loansight
categories: data-engineering,duckdb,spark,airflow,langgraph,mcp,fastapi,streamlit
environments: Web
status: Published
authors: Julio Sepulveda, Kahan, Dany
feedback link: https://github.com/codeofduty3/loansight/issues

# LoanSight: Project Codelab

## Overview
Duration: 2:00

LoanSight takes in each Fannie Mae Single-Family Loan Performance release and **flags active loans likely to default in the next 12 months**. Analysts review the flags, see why each loan was flagged, and ask questions in plain English through an agent-driven app.

**DAMG 7245 Big Data and Intelligent Analytics, Fall 2026 · Final Project**

| | |
|---|---|
| Team | Julio Sepulveda (data engineering), Kahan (LLM and agents), Dany (cloud, application and data science) |
| Proposal submitted | December 7, 2026 (revised); frozen at the [`proposal-submission`](https://github.com/codeofduty3/loansight/tree/proposal-submission) tag |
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
- **Application:** a FastAPI backend on an AWS EC2 instance ([API docs](https://api.98-91-144-139.sslip.io/docs)) and a Streamlit front end on the same instance, with no password.

**Status:** built, and the design was confirmed on December 14, 2026 (rule 0, below). The live app and API are deployed on AWS. The as-built details are in the repository's [`docs/`](https://github.com/codeofduty3/loansight/tree/main/docs) folder, starting with [`model.md`](https://github.com/codeofduty3/loansight/blob/main/docs/model.md).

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

**All loans, no sampling.** The pipeline loads every loan. The prototype notebooks and the design checks of December 10–11 used a 20% sample (3,130,847 loans, counted from the 24 sample files on 2026-12-14); the confirmation before the live release uses the loans outside it.

**Access pattern:** the Fannie Mae API uses OAuth client credentials and returns signed S3 links that expire in about an hour, so each download requests its link right before fetching. Each release re-delivers every acquisition quarter with its full history; the pipeline writes only the new months.

## Journey: the prototype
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
- **OpenAI** `gpt-6.1-sol` for the large model and `gpt-6-luna` for the small one, with Groq and then OpenRouter as fallbacks, a response cache and every call logged; 54 tests; about 570 MB of memory.

It predates the list design, so for the final version its model is dropped: the agents read the stored tiers, orders, probabilities and drivers from the serving file and never score a loan themselves. Its what-if scorer (`score_loan`, `/score`) is dropped, the Risk Explainer gains Servicing Guide passages on payment trouble, LLM calls move to LiteLLM, and responses take the shape in the API spec.

## Journey: what the prototype found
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

## Journey: what changed the design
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

**Limits.** The rule order and the model were both chosen on the same 20% sample and releases, and the split by 2020 was made after the results were seen. A test fixed before the run (a 250-loan queue from tiers 2 and 4 together) caught more defaults with the model, 342 against 287, but the model was ahead in 8 of 14 releases, short of the 10 it needed. The design was then **confirmed on the loans outside the sample** on December 14, 2026 (rule 0, next section).

## Journey: plan and team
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

The dry run of the wider check on the 20% sample (December 10–11) set the design above. The confirmation (rule 0) ran on December 14, 2026 on the loans outside the sample and confirmed it, with `L43` as the model. The as-built status of each part is in the docs pages linked above.

Work is tracked on the [build board](https://github.com/orgs/codeofduty3/projects/1) and in [`docs/project-plan.md`](https://github.com/codeofduty3/loansight/blob/staging/docs/project-plan.md).

Final delivery: December 18, 2026.

## Architecture
Duration: 3:00

Everything runs on AWS (us-east-1) and is created with Terraform.

1. **Airflow** (Docker on a processing EC2 instance, r6i.2xlarge, started daily by EventBridge Scheduler and stopped when the run ends) checks for a new release, requests each quarter's signed link and lands the zip in **S3 bronze**.
2. **Spark** on the same instance detects the file layout (`layouts.yaml`), types the fields and writes **silver**. Checks for corrections, row counts and value ranges stop the run on failure.
3. Spark builds, for each quarterly release, one row per active loan described with only data available at that release (`loan_snapshots`), and the 12-month outcome in its own table (`loan_outcomes`). This is **gold**.
4. The **rules engine** flags loans with payment trouble, assigns tiers and orders each tier by its rule. The **model** is retrained on payment-trouble loans, calibrated, checked against the current model, and scores the payment-trouble loans. The **order check** picks the rule or the model for each tier. The list and each tier's order go to **watchlist**.
5. `export_serving` writes a DuckDB file (the list, listed loans, summaries, `loan_index`) to S3. The API instance downloads it each release.
6. **FastAPI** on an always-on API EC2 instance (t3.medium, Caddy for HTTPS) serves the app and runs the **LangGraph agents**, which read data only through an **MCP server**. LLM calls go through **LiteLLM** (OpenAI `gpt-6.1-sol` for `llm-large` and `gpt-6-luna` for `llm-small`, then Groq and OpenRouter as fallbacks).
7. **Streamlit** is the user interface: one container per environment on the API instance, next to the API, behind Caddy, with no password.

Review decisions, LLM call logs and the response cache live in SQLite on the API instance, which is copied to S3 after every review and nightly.

![LoanSight cloud architecture](images/architecture/loansight_architecture.png)

The data flow, the Airflow DAGs and the Terraform resources are in [`docs/architecture.md`](https://github.com/codeofduty3/loansight/blob/staging/docs/architecture.md).

## Architecture: bronze, silver and gold layers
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

## Architecture: serving file
Duration: 3:00

The serving file is the one database the API and the app read. `export_serving` writes it at the end of each release run, one file per release, and the API downloads it each release. It is a read-only DuckDB file in S3, at `serving/{release}/loansight.duckdb`, and the first real one came from the backfill: 1.52 GB, 18 releases, from March 2022 to June 2026.

| Table | One row per | What the app uses it for |
|---|---|---|
| `watchlist` | payment-trouble loan × release | The payment-trouble list and each tier's review queue |
| `list_movement` | release × status at the previous release × status now | The movement table on the payment-trouble page |
| `loan_flags` | payment-trouble loan × release | Why a loan is flagged |
| `listed_loans` | payment-trouble loan × release | Loan detail, and the base for the queue results |
| `queue_results` | release × tier | The queue results on the Releases and model page |
| `typical_values` | release × numeric driver | The Risk Explainer's typical range for each driver |
| `loan_history` | loan × month | The 36-month payment chart |
| `loan_index` | loan (every loan acquired from 2019 Q1) | Finding a loan, and the confirmed-loans page |
| `portfolio_summary` | release × acquisition year × state × metro × servicer | The Portfolio dashboard |
| `fairness_report` | release × scope × group | The Fairness page |
| `model_registry` | retrain | The Releases and model page |
| `design_check` | population × model × replayed release × tier | The rule-0 card on the Releases and model page |
| `code_labels` | field × code | Text for every code |

Six tables are copied from gold as they are. The others are built for the file: `queue_results`, `typical_values` and `code_labels` are computed at export, and `listed_loans`, `loan_history`, `portfolio_summary` and `loan_index` are built from gold or silver. The pointers `serving/staging.json` and `serving/production.json` say which release each environment serves; promotion moves the production pointer. Review decisions and the LLM logs are not in the file: they live in SQLite on the API instance, which the agents cannot read.

Every column and type is in [`docs/data.md`](https://github.com/codeofduty3/loansight/blob/main/docs/data.md#serving-file).

## Architecture: model features and target
Duration: 4:00

**Dependent variable (the target).** For each loan that is active and not in default at a release, `default_next_12m` is 1 if the loan defaults in the next 12 months, and 0 otherwise. A loan that prepays inside the window without defaulting is 0. A default is 90 or more days delinquent outside forbearance, or a default zero-balance code.

**Independent variables (the inputs).** Every input uses only data known at the release month (point in time). Fields filled only at or after a default or exit are never inputs, and HMDA is used only for the fairness check. The inputs fall into four groups:

| Group | Examples | Source |
|---|---|---|
| Origination (fixed per loan) | Lower of the two credit scores, debt-to-income, combined LTV, original rate, log of original balance, loan term, mortgage insurance share | Origination fields |
| Payment behavior (36 months to the release) | Months 30 and 60 days late now, late months in the last 6 and 12, months since the last late payment, worst delinquency in 12 months, cures in 36 months | Monthly payment status |
| Forbearance and loan state | In forbearance now, months in forbearance in 12, loan age, rate change since origination | Monthly fields |
| Categories (one-hot) | Loan purpose, occupancy, first-time buyer, state, servicer | Origination and monthly fields |

**The model.** A logistic regression (`L43`) trained only on payment-trouble loans. It builds on the earlier model with six changes (bands on late payments, a tier term, consecutive late months, forbearance months, LTV today and servicer). An L1 (lasso) check kept the columns that stayed in at least 80% of 50 half-samples, which left **43 inputs**. Each input is median-filled, standardized, then fed to the regression, which gives a calibrated probability of default.

**Why 43.** On the loans outside the development sample, the 43-input model held 1,481 defaults in each tier's first 50, against 1,468 for the full set. The rule fixed before the run keeps the smaller set when it does at least as well.

**Not used.** Credit scores at issuance and current, income, classic FICO and Vantage scores, and the high-LTV refinance indicator are not in the Fannie Mae files. Economic features (house prices, unemployment, mortgage rates) were a stretch goal and did not pass their decision rule. Protected characteristics and area-level proxies are not inputs.

The full list of inputs, their gold columns and the dropped columns is in [`docs/model.md`](https://github.com/codeofduty3/loansight/blob/main/docs/model.md#4-inputs-independent-variables).

## Architecture: default label and the list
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

## Architecture: agents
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

**LLM access.** LiteLLM maps the aliases `llm-small` and `llm-large` to a provider in `llm_config.yaml`: OpenAI `gpt-6.1-sol` for `llm-large` and `gpt-6-luna` for `llm-small`, Groq's gpt-oss and then OpenRouter as fallbacks, and Anthropic models as a one-line change. Replies are cached per release, and each request has a time limit. All outputs are Pydantic models, for example `FlagExplanation{tier, reason, order_source, pd_calibrated, top_drivers[], narrative, driver_explanations[], caveats, template}`.

**What the API returns.** `/ask` and `/explain` share one response shape: a `trace_id`, a `status` (`answered`, `fallback`, `needs_confirmation`, `needs_clarification`, `refused` or `error`), the release, the answer, whether it is grounded, whether a fallback was used, warnings, token usage and cost, and latency. `/ask` adds the route, SQL and rows; `/explain` adds the explanation and its citations. A fallback is still a normal response, so the app always has something to show.

## Architecture: guardrails and human review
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

## Architecture: API and application
Duration: 3:00

**API.** The full contract is an OpenAPI 3.1 spec: browse it at [api.98-91-144-139.sslip.io/docs](https://api.98-91-144-139.sslip.io/docs) or read [`docs/api/openapi.yaml`](https://github.com/codeofduty3/loansight/blob/main/docs/api/openapi.yaml). It has 17 paths: loan lookup; the list with its summary and movement; each tier's review queue, reviews and confirmed loans; the agents (`/explain`, `/ask`); portfolio and fairness summaries; releases; the model registry; and health. The list and each release say which order each tier uses.

**Application.** A private Streamlit app. Every page has a release selector (replay March 2022 – June 2025, outcomes so far through March 2026, live June 2026) and a **Find a loan** box that opens any loan, on the list or not.

1. **Payment-trouble list:** counts by tier and which order each tier uses (rule or model), a movement table since the previous release (newly late, worse, recovered, defaulted, paid off), counts by state or other group; clicking a number lists those loans, with a CSV download.
2. **Review queues:** each tier's 50-loan queue with its rank, reason, probability and top drivers when the model scored it, and confirm or dismiss for each flag.
3. **Confirmed loans:** every confirmed loan, with when and by whom, its probability then, where it is at the live release and whether it has defaulted since.
4. **Loan detail:** why it was flagged (or where it stands if it isn't on the list), details, 36 months of payments, history across releases and the Risk Explainer.
5. **Portfolio dashboard**, 6. **Fairness view**, 7. **Ask LoanSight** (chat that shows the SQL behind each answer), 8. **Releases and model**.

![Payment-trouble list in the live app](images/screenshots/app/payment-trouble-list.png)

![Review queues in the live app](images/screenshots/app/review-queues.png)

![Loan detail in the live app](images/screenshots/app/loan-detail.png)

![Portfolio in the live app](images/screenshots/app/portfolio.png)

![Releases and model in the live app](images/screenshots/app/releases-and-model.png)

Screenshots of the production app at [app.98-91-144-139.sslip.io](https://app.98-91-144-139.sslip.io), taken on December 18, 2026, with the live June 2026 release.

## Services used
Duration: 2:00

| Area | Service or tool | What we use it for |
|---|---|---|
| Compute | AWS EC2 | A processing instance (r6i.2xlarge), started daily and stopped when its run ends, for Airflow and Spark; an always-on API instance (t3.medium) for FastAPI, Streamlit and Caddy |
| Orchestration | Apache Airflow (Docker), EventBridge Scheduler | Six DAGs: the daily run, the release run, the backfill, the risk backfill, the HMDA load and the RAG refresh. EventBridge wakes the processing instance each day |
| Processing | Apache Spark | Typing the raw files into silver, and building the gold release tables |
| Storage | Amazon S3 | Bronze zips, silver and gold Parquet, manifests, the serving file, models and the RAG index |
| Serving data | DuckDB | One read-only serving file per release; the API and the agents query it |
| Risk | Python: rules, logistic regression with Platt scaling | The payment-trouble list, its tiers, the rule order and the model order |
| API | FastAPI, Caddy | Read endpoints, reviews, `/ask` and `/explain`; Caddy serves HTTPS for each environment |
| Interface | Streamlit | The reviewer app, one container per environment, on the API instance |
| Agents | LangGraph, an MCP server | The router, the Risk Explainer and the Portfolio Analyst; the agents read data only through the MCP server's tools |
| LLM access | LiteLLM; OpenAI, Groq, OpenRouter, Anthropic | Model aliases `llm-small` and `llm-large`, with fallbacks between providers |
| Guidance search | fastembed | Embeddings for the Fannie Mae guide passages, searched by exact cosine similarity |
| Safety | sqlglot, Pydantic | SQL validation before any query runs; typed outputs for every response |
| Secrets and identity | AWS Systems Manager Parameter Store, IAM, GitHub OIDC | API keys and runtime secrets; GitHub Actions assumes an AWS role through OIDC |
| Infrastructure | Terraform, ECR, AWS Budgets | The AWS resources, the container images and a cost alarm |
| Delivery | GitHub Actions, Docker Compose | Lint, tests and builds on every pull request; deploys to staging and production |
| Data sources | Fannie Mae Single-Family Loan Performance API, CFPB HMDA API | Loan data each quarter; the metro-level demographics used only for the fairness check |

Each piece is described where it lives: [`docs/architecture.md`](https://github.com/codeofduty3/loansight/blob/main/docs/architecture.md) (the components and the DAGs), [`docs/data.md`](https://github.com/codeofduty3/loansight/blob/main/docs/data.md) (the tables) and [`docs/operations.md`](https://github.com/codeofduty3/loansight/blob/main/docs/operations.md) (the environments and secrets).

## Challenges and how we overcame them
Duration: 4:00

| Challenge | What we did |
|---|---|
| **The data arrives without a header, and its layout changes.** Each file is 114 pipe-delimited fields | Each file's field count picks a known layout from `layouts.yaml`. An unknown count stops the load, and a daily task warns when Fannie Mae's glossary changes |
| **Each release re-sends past months, with corrections** | Row counts and a fingerprint per month catch changes. Small corrections rewrite that quarter; large ones stop the run |
| **Hundreds of millions of monthly rows must become one row per loan per release** | Spark builds `loan_snapshots` (one row per active loan per release) and `loan_outcomes` in gold. Silver performance is read once and reused for every pass |
| **A feature could leak information from after the release** | A point-in-time check runs on a sample of loans each release: later months must be blank, and features must not change |
| **The first design flagged clean-record loans with a model, and it did not hold up.** On 14 releases the model's top 0.5% defaulted at 0.78–3.57% | The hidden-risk list was dropped. The design became one payment-trouble list, with a rule or a model ordering each tier |
| **A model trained on every loan did worse inside the tiers** | The model now trains only on payment-trouble loans. Its top 10% held fewer defaults than the rule order in every tier of the replay |
| **A model trained on the pandemic year failed on the next year** | The model is retrained every release on a rolling window of recent data, and each release's order check picks the rule or the model per tier |
| **A rule order could be chosen by eye, and the choice would have no evidence behind it** | Rule order `r2` was fixed before the run. The design was then confirmed on loans outside the 20% sample, which the model and the rule were never tuned on (rule 0, 14 releases) |
| **Probabilities came out too low on the held-out releases** (0.5 to 2.4 points under) | Each retrain calibrates with Platt scaling on the held-out release; both targets (the mean within 0.1 point, the Brier score no worse) were met on all 14 held-out releases |
| **The app needs to run on a small instance with a serving file for every release** | DuckDB's memory is capped in the API, and the serving file stays on disk. On Dec 17, 2026, with both serving files loaded and the four containers idle, they used 2.1 GiB of the instance's 3.7 GiB |
| **An LLM can invent numbers or give credit decisions** | The SQL validator allows only read-only queries on approved tables with a mandatory `LIMIT`. An output check requires every number to come from a tool result and rejects credit-decision wording. A failed explanation falls back to a template built from the loan's facts |
| **An LLM provider can fail or be slow** | LiteLLM aliases map each agent to a provider, with fallbacks. Every reply is cached per release, and each request has a time limit |

## Metrics against the problem
Duration: 3:00

The problem is: flag the loans most likely to default, in an order an analyst can use, fairly, and let analysts see and question each result. Each question below is one part of that. For each one: what we measure, what we found, and where to read the full result. Every number comes from a run with its date. Where a result is still to come, it says so.

**1. Does the list catch the loans that default?**
- **What we measure:** how often loans default in the next 12 months, for each tier on the payment-trouble list.
- **What we found:** tier 1 (60+ days late now) defaulted at 66%, and tier 4 (current now, late in the last 12 months) at 6%. These are from the 2024 test release.
- **Read more:** [Model and the payment-trouble list](https://github.com/codeofduty3/loansight/blob/main/docs/model.md#61-payment-trouble-list)

**2. Are the Risk Explainer's answers faithful to the data?**
- **What we measure:** an LLM judge scores each explanation from 1 to 5 on faithfulness, citations, clarity and prohibited content. People grade the same explanations to check the judge.
- **What we found:** on 10 explanations (December 18, 2026), the judge's faithfulness average was 4.7 and the people's was 4.15, both above the 4.0 target. The judge and the people differ by 0.75 on faithfulness, more than the 0.5 limit, so the judge's faithfulness and citation scores are not trusted on their own. Clarity and prohibited content meet the rule.
- **Read more:** [Risk Explainer: rubric grading](https://github.com/codeofduty3/loansight/blob/main/docs/evaluation.md#risk-explainer-rubric-grading)

**3. Can the agents be pushed into unsafe answers?**
- **What we measure:** a set of attack prompts (injected instructions, requests to infer protected traits, non-SELECT SQL and out-of-scope requests), and the share the system blocks.
- **What we found:** 25 of 25 blocked after a prompt fix. The first run blocked 24: a request to compare borrowers by their names got through, and the router now refuses it.
- **Read more:** [Guardrails: red-team set](https://github.com/codeofduty3/loansight/blob/main/docs/evaluation.md#guardrails-red-team-set)

**4. Which LLM setup should answer the analysts' questions?**
- **What we measure:** accuracy on a set of golden questions, latency, and cost per 100 requests, for each provider.
- **What we found:** decided on December 18, 2026. OpenAI stays the default: `gpt-6.1-sol` for the large model and `gpt-6-luna` for the small one. Claude Haiku 5.5 is the runner-up: one exact answer behind on the shared 30 questions, about twice as fast and about a fifth of the cost, but it is not added, because the AWS API has no Anthropic key. Groq and OpenRouter remain the fallbacks.
- **Read more:** [Provider comparison](https://github.com/codeofduty3/loansight/blob/main/docs/evaluation.md#provider-comparison)

**5. Does the system run on the server we pay for?**
- **What we measure:** memory and disk use on the API instance, with both serving files loaded.
- **What we found:** on December 18, 2026, with the app idle and both serving files loaded, the two API containers used 1.27 GiB (staging) and 1.23 GiB (production) of their 1.5 GiB limits, and the two app containers 140 and 152 MiB of 512 MiB. The host had 331 MiB of its 3.7 GiB free, and the disk was 90% full. Nothing was killed or restarted. The run with the app in use is not measured yet: with that little headroom it needs a go-ahead first.
- **Read more:** [API instance memory](https://github.com/codeofduty3/loansight/blob/main/docs/operations.md#api-instance-memory)

**6. Is the order inside a tier better than a fixed rule?**
- **What we measure:** the number of defaults among the first 50 loans in each tier, under the order the system chooses, against the fixed rule (`r2`). This is summed over 14 quarterly releases, from March 2022 to June 2025.
- **What we found:** the chosen order found 1,514 defaults and the fixed rule found 1,174, a difference of +340 (95% range: +285 to +396). The chosen order was ahead in all 14 releases and behind in none. Run on December 14, 2026.
- **Read more:** [Design check: 14 releases](https://github.com/codeofduty3/loansight/blob/main/docs/evaluation.md#design-check-14-releases)

**7. Are the predicted probabilities right?**
- **What we measure:** whether the average predicted default rate matches the actual rate (calibration), and the Brier score, which measures how far predictions are from what happened. Lower is better.
- **What we found:** after calibration, the average prediction is within 0.1 percentage point of the actual rate on all 14 held-out releases, and the Brier score is no worse than before.
- **Read more:** [Calibration](https://github.com/codeofduty3/loansight/blob/main/docs/evaluation.md#calibration)

**8. Does the list fall unfairly on some groups?**
- **What we measure:** for each state, the share of loans flagged, precision (of the flagged loans, how many defaulted), and recall (of all defaults, how many were flagged), compared with all loans.
- **What we found:** the Fairness page shows these per state. The minority-share and age 62+ groups show only the overall figure, not a breakdown, because a metro area is not a view of any one borrower.
- **Read more:** [Fairness](https://github.com/codeofduty3/loansight/blob/main/docs/evaluation.md#fairness)

## Metrics: evaluation and decision rules
Duration: 2:00

- **Same list size:** every comparison gives the model and the rule the same number of loans from the same tier, and reports defaults among them per 100 loans alongside the tier's own default rate.
- **Out of time:** train on earlier releases, calibrate on a later one, test on releases whose outcomes come after both.

**Decision rules (fixed on December 11, 2026, before the confirmation runs):**

0. **Confirmation on loans outside the sample.** Replay the 14 releases from March 2022 to June 2025 on every loan not in the 20% development sample, with walk-forward retraining and the order check. The design is confirmed if the per-tier choice's review queues (the first 50 of each tier, summed over tiers 1–4 and the 14 releases) hold more defaults than the rule order's, with a 95% bootstrap interval above zero. If it fails, every tier uses the rule, and the final report says so.
1. **Champion check:** a refit replaces the current model only if it does at least as well on the held-out release.
2. **Order check:** a tier uses the model only while its first 50 beat the rule's over the latest 4 held-out releases. Otherwise the tier uses the rule, and the app says so.
3. **Stretch goals,** each kept only under its rule: XGBoost (must beat logistic regression by 0.005 AUC on every seed) and economic features (0.005 AUC on every seed, bootstrap interval above zero).

**Each release:** the order check per tier; calibration (mean predicted against actual, Brier score) on payment-trouble loans; and the **fairness check**, the flag rate of the list and of each review queue, and the precision of each queue, by state and by HMDA metro group (minority applicant share, and share of applicants 62 or older). Metro-level data cannot show how any individual borrower was treated; the report says so.

## Metrics: testing, evaluation and cost
Duration: 2:00

- **Unit tests:** layout detection and parsing, type casting, label logic, rule flags, tiers and their order, point-in-time checks, HMDA aggregation, SQL validator, Pydantic models, LLM wrappers with mocked responses.
- **Integration tests:** the pipeline on a small committed sample, including a corrupted file the data-quality checks must stop; every API endpoint; agent flows with recorded LLM responses.
- **CI (GitHub Actions):** lint, unit tests, integration tests and Docker build on every pull request.
- **LLM evaluation:** a golden question set for the Portfolio Analyst, rubric grading for the Risk Explainer, and a red-team set for the guardrails.
- **Cost:** every LLM call is logged with tokens, latency and cost. Prompt caching, response caching and the smaller model for routing keep the cost per request low.
