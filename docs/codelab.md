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
| Team | Julio Sepulveda (data engineering), Kahan (LLM and agents), Dany (cloud, application and data science) |
| App | [app.98-91-144-139.sslip.io](https://app.98-91-144-139.sslip.io) (production). No password: each reviewer picks their name at a sign-in step |
| API spec | [loansight-api-docs.vercel.app](https://loansight-api-docs.vercel.app) |
| Final report | [`docs/report/`](https://github.com/codeofduty3/loansight/blob/staging/docs/report/README.md), one page per section |
| Proposal | Submitted December 7, 2026; frozen at the [`proposal-submission`](https://github.com/codeofduty3/loansight/tree/proposal-submission) tag |
| Final delivery | December 18, 2026 |

**Default** means 90 or more days behind on payments (outside an approved forbearance, a temporary pause in payments), or a loan that ends in foreclosure, a short sale or a similar loss.

Each release produces **one list, the payment-trouble list**:

| Step | What it does |
|---|---|
| **Which loans** | Every loan with payment trouble: 30+ days late now, late in any of the last 12 months, or in forbearance now or in the last 6 months. That is hundreds of thousands of loans a release: at June 2025 the list held 347,041 loans outside the 20% development sample alone |
| **Tiers** | Each loan gets a severity tier, from 1 (60+ days late) to 4 (current now, late in the last 12 months). The list is always in tier order |
| **Order inside a tier** | Either a fixed payment-rule order or a logistic regression model's probability of default. The **order check** picks one for each tier at each release: whichever caught more defaults in the tier's first 50 loans over the latest 4 releases with known outcomes |
| **Review queues** | Analysts review the 50 highest-ranked loans with no review yet, in each tier |

Loans with a clean payment record are not listed. On the 20% sample, a model's top 0.5% of them defaulted at only 0.78–3.57% and beat a simple risk-points ranking in only 9 of 14 releases, so nearly every loan reviewed there would be a false alarm.

**The result.** The design was checked on the 14 quarterly releases from March 2022 to June 2025, on loans outside the 20% development sample. Each tier's first 50 under the orders the order check chose held **1,514 defaults, against 1,174** under the rule order alone: **340 more**, ahead in **all 14 releases**.

The platform has four parts:

- **Data engineering:** Airflow and Spark on AWS EC2 load every loan acquired from 2019 Q1 onward from the Fannie Mae API (about 15 million loans), plus HMDA, into S3 bronze, silver and gold Parquet layers. The pipeline checks for a new release every day, and its data-quality checks stop the run on failure.
- **Data science:** a rules engine with four severity tiers and a rule order for each tier, and a logistic regression (`L43`) retrained at every release on payment-trouble loans.
- **Agents:** a LangGraph router, a Risk Explainer and a Portfolio Analyst that read the data only through an MCP server. LLM calls go through LiteLLM, with OpenAI as the default.
- **Application:** a FastAPI backend and a Streamlit front end, each with a staging and a production container, on one AWS EC2 instance behind Caddy.

**Status:** built and deployed. The app serves 18 releases, from March 2022 to the live June 2026 release. The as-built reference is in the repository's [`docs/`](https://github.com/codeofduty3/loansight/tree/staging/docs) folder: architecture, data, model, agents, evaluation and operations.

## The problem
Duration: 2:00

Fannie Mae publishes loan-level origination details and month-by-month payment history. The data is valuable but hard to use:

- **Volume:** one row per loan per month. A full release (`r-2026Q2`) is 30 acquisition-quarter files, 16.7 GB of zips and 752,361,905 loan-month rows. The largest quarter, 2020 Q4, is 25.8 GB unzipped.
- **Structure:** pipe-delimited files with no header row and a layout that can change between releases (118 positions in the November 2026 glossary, 114 fields per row in the files). Fannie Mae rewrites every quarterly file at each release, so the pipeline must tell new months from corrections.
- **Too many flags, no order:** loans with payment trouble number hundreds of thousands a release. At June 2025 the list held 347,041 loans outside the 20% development sample alone. No team can review that many one by one, so the order inside each tier decides which loans an analyst sees first.
- **Risk without a payment signal is too thin to act on:** on the 20% sample, loans with clean payment records held 31.2% of next year's defaults in the 2024 test releases. But a model's top 0.5% of those loans defaulted at only 0.78–3.57% across 14 releases, so at least 96 in 100 loans an analyst reviewed there would not default.
- **Access:** analysts who are not data engineers cannot easily query the data or see why a loan was flagged.

Stakeholders: credit risk analysts, loss mitigation and servicing teams, housing finance agencies, regulators and researchers.

**Where LoanSight fits.** Fannie Mae and commercial vendors (ICE, CoreLogic, Moody's Analytics and others) already run credit models on fuller data. LoanSight is an open, reproducible reference pipeline on public data: scoring that uses only data available at each release, a published comparison of rules and model, plain-English explanations and a fairness check.

## Data sources and scope
Duration: 3:00

| Source | Why we need it |
|---|---|
| Fannie Mae Single-Family Loan Performance Data: every loan acquired from 2019 Q1 onward (about 15 million loans in `loan_index`), with each new acquisition quarter added as it is published, and monthly performance through the latest release (June 2026 today). Release `r-2026Q2` has 30 acquisition quarters and 752,361,905 loan-month rows | Everything the list, its tiers and the model use |
| HMDA from the CFPB Data Browser, one file per state and year for 2019–2025, aggregated to metro × year | The fairness check: Fannie Mae's files have no demographics, so HMDA is the only way to see whether the list falls more heavily on some communities |
| Fannie Mae Selling Guide, Servicing Guide and loan performance glossary | Guidance passages for the Risk Explainer: 307 passages on 2026-12-12 (94 from the Selling Guide, 90 from the Servicing Guide, 123 from the glossary) |
| FHFA house prices, BLS unemployment, FRED mortgage rates | Stretch goal, not built: not loaded and not used by the model |

**All loans, no sampling.** The pipeline loads every loan. The prototype notebooks and the dry run of December 10–11 used a 20% sample (3,130,847 loans from the 24 quarters of 2019–2024). The 14-release check of December 14 used only the loans outside it.

**Access pattern:** the Fannie Mae API uses OAuth client credentials and returns signed S3 links that expire in about an hour, so each download asks for a fresh link right before fetching. Each release re-delivers every acquisition quarter with its full history; the pipeline writes only the new months. A release is named `r-{yyyyQq}` after the newest quarter the API offers. HMDA is checked hourly for a revised or newly published year.

## Architecture
Duration: 3:00

Everything runs on AWS (us-east-1) and is created with Terraform.

1. **Airflow** (Docker on a processing EC2 instance, r6i.2xlarge) runs when EventBridge Scheduler starts the instance at 06:00 UTC each day. The `daily_run` DAG checks for a new release, and `fannie_release` requests each quarter's signed link and lands the zip in **S3 bronze**. `daily_run` stops the instance when the run ends, even after a failure.
2. **Spark** on the same instance picks the file layout from `layouts.yaml` (`gate_layout`), types the fields and writes **silver**. `reconcile_months` and `dq_silver` check corrections, row counts and value ranges, and stop the run on failure.
3. Spark builds, for each quarterly release, one row per active loan described with only data available at that release (`loan_snapshots`), and the 12-month outcome in its own table (`loan_outcomes`). This is **gold**. `dq_gold` checks it.
4. The **rules engine** (`rules_and_tiers`) flags loans with payment trouble and assigns tiers. `retrain_model` refits the model on payment-trouble loans, calibrates it and runs the champion check and the order check. `score_trouble_loans` scores every payment-trouble loan, `build_watchlist` writes the list with each tier's order, and `fairness_report` follows.
5. `export_serving` writes one DuckDB file with every served release (the list, listed loans, summaries, `loan_index`) to `serving/{release}/` in S3, then points `serving/staging.json` at it. The API checks its pointer every 15 minutes, or on `POST /serving/reload`. Production moves only when someone runs `promote_serving` for a release that checks out on staging.
6. **FastAPI** on an always-on API EC2 instance (t3.medium, Caddy for HTTPS) serves the app and runs the **LangGraph agents**, which read data only through an **MCP server**. LLM calls go through **LiteLLM**: OpenAI `gpt-6-luna` for routing and `gpt-6.1-sol` for SQL and explanations, then Groq `gpt-oss` and OpenRouter's free Gemma as fallbacks.
7. **Streamlit** is the user interface: one container per environment on the API instance, next to the API, behind Caddy. There is no password; each reviewer picks their name at a sign-in step.

Review decisions, LLM call logs and the response cache live in SQLite on the API instance. The API copies that file to S3 after every review decision and again each night at 03:00 UTC.

![LoanSight cloud architecture](images/architecture/loansight_architecture.png)

The data flow, the Airflow DAGs and the Terraform resources are in [`docs/architecture.md`](https://github.com/codeofduty3/loansight/blob/staging/docs/architecture.md).

## Bronze, silver and gold layers
Duration: 3:00

| Layer | Contents | Tables |
|---|---|---|
| Bronze | Zips and CSVs as downloaded. Fannie Mae zips are deleted 100 days after upload by a lifecycle rule | `bronze/fannie_mae/zip/{release}/{yyyyQq}.zip`, `bronze/hmda/csv/year={y}/version={v}/state={ST}.csv` |
| Silver | Typed Parquet, all loans, category codes kept as published; partitioned by acquisition quarter, sorted by loan ID; grows by the new months each release (5.45 GB of `fannie_performance` after the December 13 backfill) | `fannie_origination` (1 row per loan), `fannie_performance` (1 row per loan-month), `hmda_clean` |
| Gold | Partitioned by release, sorted by loan ID; each release written once, except outcomes, which the next four releases refresh (6.11 GB of `loan_snapshots` for 30 releases) | `loan_snapshots`, `loan_outcomes`, `loan_flags`, `loan_scores`, `watchlist`, `list_movement`, `model_registry`, `hmda_context`, `fairness_report`, `design_check` |
| Serving | One read-only DuckDB file with every served release: 1.52 GB for 18 releases on December 15, 2026 | `serving/{release}/loansight.duckdb` |

Every column of every table is listed in [`docs/data.md`](https://github.com/codeofduty3/loansight/blob/staging/docs/data.md).

**Data engineering challenges** the pipeline handles:

- **Layout changes:** no header row. Each file's field count picks a known layout from `layouts.yaml` (today one, `114-glossary-2026-11`); an unknown count stops the load until a person adds the layout. The glossary's site refuses scripts, so a new glossary edition is saved by hand.
- **Corrections:** each release re-sends past months. Row counts and a fingerprint per month catch changes. Changes to 1% or less of a quarter's past rows rewrite that quarter; bigger changes, a missing month or a vanished loan stop the run.
- **Monthly rows to release snapshots:** 752,361,905 loan-month rows become one row per eligible loan per release (11,682,161 rows for June 2026).
- **Point in time:** no feature may use a month after the release. On every run, `dq_gold` recomputes 200 written rows with the shared `common/` functions from months up to the release, and every column must match.
- **Forbearance:** delinquency during approved forbearance is not a default. The forbearance field is blank from 2019 to early 2020, and gold reads a blank as not in forbearance.
- **Withheld credit scores:** Fannie Mae withholds the credit score for the newest acquisitions, so its null check applies only to quarters at least two quarters older than the release.

Each release has a manifest with every file's size, checksum, row count and check results.

**The first full load** ran on the processing instance on December 13, 2026: download and silver for 30 quarters took 4 h 48 min, and gold for 30 releases took 5 h 41 min. Every data-quality check passed. The risk steps and the serving file for 18 releases took 51 minutes on December 15.

## Default label and the list
Duration: 3:00

- **Default:** 90+ days delinquent (field 40 ≥ 3) outside forbearance (field 102 ≠ F), or a default zero-balance code (02, 03, 09, 15).
- **Label:** at each release, for each active loan not already in default, did it default in the **next 12 months**? A loan that prepays inside the window counts as 0. A loan that defaulted earlier and cured is eligible again.
- **Point in time:** every input must have been known at the release. Fields filled only at or after a default (foreclosure dates, losses) are never inputs.

**The payment-trouble list (rule R9) and its tiers** (each loan gets the first tier it meets; shares and rates from the 2024 test in notebook 09, 20% sample):

| Tier | Condition | Share of the list | Default in next 12 months (2024 test) |
|---|---|---|---|
| 1 | 60+ days late now | 8% | 66% |
| 2 | 30 days late now | 22% | 21% |
| 3 | In forbearance now or in the last 6 months | 2% | 14% |
| 4 | Current now, late in the last 12 months | 68% | 6% |

**Rule order inside each tier** (`r2`, chosen on the 18 releases from March 2021 to June 2025 of the 20% sample, by a rule fixed before the run):

| Tier | Sorted by, in order |
|---|---|
| 1 | Most months behind now, then lowest credit score |
| 2 | In forbearance now first, then most late months in the last 12, then lowest credit score |
| 3 | Most recent late payment, then lowest credit score |
| 4 | Most late months in the last 12, then most recent late payment, then lowest credit score |

**Model order.** `L43` is a logistic regression trained only on payment-trouble loans. Its inputs are origination details, payment history, forbearance, loan age, rate change, the tier and the servicer, cut to the 43 design columns that a lasso stability check kept. On the loans outside the development sample, its first 50s held 1,481 defaults against 1,468 for the fuller model, so `L43` was kept. It gives each payment-trouble loan a calibrated probability of default. A tier ordered by the model lists its loans by that probability, highest first. The model file is plain JSON, scored with numpy.

**Retraining each release:** hold out the most recent release with complete 12-month outcomes, and train on the payment-trouble loans of the 8 releases before it. Fit with C = 0.01, 0.1 and 1.0, keep the best on the held-out release, and calibrate with Platt scaling. The refit replaces the current model only if its top 10% of tiers 1, 2 and 4 on the held-out release holds at least as many defaults. Every score is stored with its model version. For the live June 2026 release, the held-out release is June 2025 and training uses June 2023 to March 2025.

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

The design checks are scripts with their saved output in [`risk/analysis/`](https://github.com/codeofduty3/loansight/tree/staging/risk/analysis): the tier orders (`tier_order.py`, `tier_order_r2.py`), the model against the rule order inside each tier ([`queue_v2_r2/`](https://github.com/codeofduty3/loansight/blob/staging/risk/analysis/queue_v2_r2/README.md)), the dry run on the sample (`design_check_sample/`) and the 14-release check on the other loans (`design_check_full/`).

Key audit results on the 2020 Q1 full file: 114 fields in every row, 0 duplicate loan-month pairs, 0.05% null credit score, peak forbearance 5.5% of loan-months (May 2020).

**AI service prototype** (Kahan, branch [`kahan/ai-service`](https://github.com/codeofduty3/loansight/tree/kahan/ai-service), live at [loansight-poc.streamlit.app](https://loansight-poc.streamlit.app)). A Streamlit app that runs the whole agent stack on real Fannie Mae data (20% sample, 2019 Q1 and 2020 Q1 loans) in one process:

- **MCP server** with read-only tools over a DuckDB serving file, the model and the guidance index, with every call audited.
- **SQL safety:** a `sqlglot` validator and a DuckDB connection with no file or network access; 28 attack queries in the tests, all rejected.
- **Guidance search:** 92 passages from 11 Selling Guide sections, `bge-small-en-v1.5` embeddings through fastembed, exact cosine search.
- **Agents:** Portfolio Analyst (question → validated SQL → grounded answer) and Risk Explainer (score, drivers, cited passages). The routing shortcut, one-rewrite rule, template fallback and decision-language check in the built system come from here.
- **LLM access:** Groq `gpt-oss-120b` and `gpt-oss-20b`, with OpenRouter as fallback, a response cache and every call logged; 54 tests; about 570 MB of memory.

The built agents start from this code. Its model is gone: the agents read the stored tiers, orders, probabilities and drivers from the serving file and never score a loan themselves. Its what-if scorer (`score_loan`, `/score`) is gone too. The Risk Explainer gained Servicing Guide and glossary passages, LLM calls moved to LiteLLM, and responses take the shape in the API spec.

## What the prototype found
Duration: 3:00

These findings from notebooks 07–09, on the 20% sample, shaped the design. The next two steps show how it was tested.

**1. Simple payment rules were strong in 2019–2021.** Flagging every loan with payment trouble picked out about 4% of loans and caught 69% of next year's defaults. Thresholds on credit score, DTI or LTV alone were weak.

**2. A model trained on the pandemic year failed on 2021.** Trained on 2019 releases (outcomes in 2020) and tested on 2021, it lost to the rules: 69% of defaults caught against the rule's 77% at the same list size. In 2020, defaults came from borrowers with clean records, so the model learned the wrong lessons. **So the model is retrained every release on a rolling window of recent data.**

**3. In 2024, on loans with payment trouble, the model only tied the rules** at the same list size, and "60+ days late" still beat it. The tiers also beat that model at the top of the list (67% vs 59% default in the first 5%). That model was trained on every loan; the list uses one trained only on payment-trouble loans (next step).

**4. In 2024, on loans with clean payment records, the model beat every simple ranking we tried.** Same list size inside this group (base rate 0.24%):

| List | Model | Origination features only | Lowest credit score first | Risk points |
|---|---|---|---|---|
| Top 0.5% | **2.74%** default | 2.24% | 1.22% | 1.28% |
| Top 1% | **2.26%** | 1.87% | 1.13% | 1.02% |
| Top 5% | **1.32%** | 1.18% | 0.91% | 0.94% |

Risk points: one point each for credit score under 660, DTI over 45% and LTV over 95%. Across 14 releases this did not hold up, so clean-record loans are not listed (next step).

**5. Calibrated probabilities were close in 2024:** 0.67% predicted against 0.74% actual. In the 2021 test they were off by more than double.

**Earlier work, origination-only model:** logistic regression, out-of-time AUC 0.795 (train on loans acquired in 2019, test on 2020–2021). Economic features failed a decision rule set before testing.

## The dry run on the sample
Duration: 4:00

The findings rested on one test year. So on December 10–11, 2026, the team replayed every quarterly release from March 2022 to June 2025 (14 releases) on the 20% sample, each with the model the retraining rule would have produced at the time. That dry run set the design that was built.

**1. Clean-record loans are not listed.** On clean-record loans, the model's top 0.5% defaulted at 0.78–3.57% and beat the risk-points ranking in only 9 of 14 releases. At least 96 in 100 loans an analyst reviewed there would not default.

**2. Inside the tiers, a model trained on payment-trouble loans beat the rule order in tiers 2, 3 and 4.** Defaults per 100 loans in each tier's first 50, rule / model, with the releases where the model was ahead (`L_trouble_v2`, walk-forward retraining, 14 releases):

| Tier | Random pick | All 14 releases | 2020 in training (8) | No 2020 in training (6) |
|---|---|---|---|---|
| 1 | 61 | **91** / 67 (2 of 14) | **95** / 55 (0 of 8) | **85** / 83 (2 of 6) |
| 2 | 21 | 35 / **51** (8 of 14) | 34 / **38** (3 of 8) | 37 / **68** (5 of 6) |
| 3 | 11 | 27 / **38** (9 of 14) | 29 / **36** (4 of 8) | 25 / **40** (5 of 6) |
| 4 | 4 | 25 / **40** (9 of 14) | 19 / **23** (4 of 8) | 33 / **63** (5 of 6) |

Releases up to December 2023 were scored by models whose training window includes 2020; from March 2024 the windows start in 2021, as every later release's will. **So any tier can be ordered by the rule or the model, and the order check picks one each release.**

**3. A better rule order.** Sorting tier 1 by months behind first, and tier 2 by late months in the last 12 after forbearance, put 19% more defaults in tier 1's top 10% and 8% more in tier 2's, summed over 18 releases (r2, adopted by a rule fixed before the run).

**4. A model trained on every loan did worse inside the tiers.** Its top 10% held fewer defaults than the r2 order in every tier (tier 4: 6,867 against 11,488), so the model trains on payment-trouble loans only.

**Limits.** The rule order and the model were both chosen on the same 20% sample and releases, and the split by 2020 was made after the results were seen. A test fixed before the run (a 250-loan queue from tiers 2 and 4 together) caught more defaults with the model, 342 against 287, but the model was ahead in 8 of 14 releases, short of the 10 it needed. So the design was then checked on the loans outside the sample (next step).

## Evaluation and decision rules
Duration: 2:00

- **Same list size:** every comparison gives the model and the rule the same number of loans from the same tier: each tier's first 50, the size of its review queue.
- **Out of time:** at each release the model is trained on earlier releases, calibrated on a later one, and used on a release whose outcomes come after both.

**Decision rules (fixed on December 11, 2026, before the check ran):**

0. **Design check on loans outside the sample.** Replay the 14 releases from March 2022 to June 2025 on every payment-trouble loan not in the 20% sample, with walk-forward retraining and the order check. Confirmed if the chosen orders' first 50s, summed over tiers 1–4 and the 14 releases, hold more defaults than the rule order's, with a 95% bootstrap interval above zero. **Result (December 14, 2026): confirmed.**
1. **Champion check:** a refit replaces the current model only if it does at least as well on the held-out release. On the sample, 14 of 14 refits were promoted.
2. **Order check:** a tier uses the model only while its first 50 beat the rule's over the latest 4 held-out releases. Otherwise the tier uses the rule, and the app says so.
3. **Stretch goals:** XGBoost and economic features, each to be kept only if it added at least 0.005 AUC on every seed. Neither was run.

**Design check results.** Defaults in each tier's first 50, summed over the 14 releases (700 loans a tier), with `L43`:

| Scope | Random pick | Rule order (r2) | Chosen order | Difference (95% interval) | Releases ahead / behind |
|---|---|---|---|---|---|
| Tiers 1–4 | | 1,174 | 1,514 | **+340** (+285 to +396) | 14 / 0 |
| Tier 1: 60+ days late | 425 | 583 | 582 | −1 (−8 to +6) | 0 / 1 |
| Tier 2: 30 days late | 143 | 246 | 420 | +174 (+141 to +206) | 14 / 0 |
| Tier 3: forbearance | 78 | 164 | 257 | +93 (+60 to +123) | 14 / 0 |
| Tier 4: current, late in the last 12 months | 30 | 181 | 255 | +74 (+42 to +104) | 11 / 2 |

The gain held with 2020 in training (+159 over 8 releases) and without it (+181 over 6). The order check chose the rule for tier 1 in 13 of 14 releases and the model for tiers 2, 3 and 4 in all 14.

**Calibration:** on the 20% sample, the raw model predicted 0.5 to 2.4 points too low. After Platt scaling, the mean matched the actual rate on all 14 held-out releases and the Brier score fell on every one.

**Fairness check, each release:** the flag rate, precision and recall of the list and of the review queues, by state and by HMDA metro group (thirds of metros by minority applicant share, and by share of applicants 62 or older). On full data for June 2025, the high-minority third was flagged more often (4.1% against 3.3%), but precision stayed within 0.8 points and recall within 1.5 across the bands. Metro-level data cannot show how any individual borrower was treated; the app says so.

Full results are in [`docs/evaluation.md`](https://github.com/codeofduty3/loansight/blob/staging/docs/evaluation.md).

## Agents
Duration: 3:00

The rules and the model produce the flags and their order. The agents explain them and answer questions about the data; they never score or flag a loan.

- **Router** (`llm-small`, OpenAI `gpt-6-luna`): sends each question to the Risk Explainer, the Portfolio Analyst or a polite refusal.
- **Risk Explainer** (`llm-large`, OpenAI `gpt-6.1-sol`): explains why a loan is on the list: the rule that fired and its tier, its place in the tier and whether the rule or the model orders that tier, and its payment history, with Servicing Guide passages on delinquency, forbearance and workouts. In a tier ordered by the model, it adds the probability and the main drivers, each compared with the typical range on the list, with Selling Guide or glossary passages.
- **Portfolio Analyst** (`llm-large`): writes SQL from the schema. A validator checks it (one `SELECT`, approved tables only, a limit of 200 rows), and a rejected query is sent back with the error, up to 3 attempts in all. A question too vague for one query gets a clarifying question instead. The answer may use only numbers returned by the query.

**Data access through MCP.** The agents never touch the data directly. A read-only MCP server (`loansight-data`) offers six tools over the serving file and the guidance index: `get_loan`, `search_guidance`, `list_tables`, `describe_table`, `schema_overview` and `run_sql`. The agents use four of them. HMDA data is not reachable from it.

**Guidance search.** No vector database: the 307 guide passages (`chunks.parquet`) and their `bge-small-en-v1.5` embeddings (`embeddings.npy`) are two files in S3, searched by exact cosine similarity. `rag_refresh` re-embeds only passages whose text changed.

**Shortcuts, rewrites and fallbacks.**

- A question that contains a 12-digit loan ID goes straight to the Risk Explainer, without calling the router model.
- If an answer fails its checks (a number not in the evidence, a citation not retrieved, or credit-decision, protected or judgmental language), it is sent back to the LLM once with the problems listed.
- If the LLM is unavailable or both attempts fail, the Risk Explainer returns a **template explanation** built only from the loan's facts: its tier and rule, its place in the tier and the tier's order, and the probability and up to 3 drivers when a model scored it. It is labeled as such.
- The Portfolio Analyst's narrative sees at most 50 rows; the app shows every returned row.

**LLM access.** LiteLLM maps the aliases `llm-small` and `llm-large` to a provider in `llm_config.yaml`: OpenAI by default, then Groq's `gpt-oss` and OpenRouter's free Gemma as fallbacks. Another provider is a one-line change. Each call has a 30-second timeout and each request a 60-second limit. Replies are cached in SQLite, keyed by the prompts and the serving file. All outputs are Pydantic models, for example `FlagExplanation{loan_id, release, data_as_of, tier, reason, order_source, pd_calibrated, top_drivers[], narrative, driver_explanations[], caveats, template}`.

**What the API returns.** `/ask` and `/explain` share one response shape: a `trace_id`, a `status` (`answered`, `fallback`, `needs_clarification`, `refused` or `error`), the release and data version, the answer, whether it is grounded, whether a fallback was used, its confidence and whether it needs review, warnings, token usage and cost, each tool call, and latency. `/ask` adds the route, SQL and rows; `/explain` adds the explanation and its citations. A fallback is still a normal response, so the app always has something to show.

## Guardrails and human review
Duration: 2:00

| Layer | Mechanism |
|---|---|
| Input | Checked in code before any LLM call: questions over 500 characters, 10 prompt-injection patterns, and requests about protected characteristics are refused. The router refuses anything off-topic |
| SQL | `sqlglot` validation inside the MCP server, table allowlist, a limit of 200 rows, and a read-only DuckDB connection with 256 MB of memory and a 10-second timeout |
| Output | Pydantic schemas, a grounding check that every number came from the data, and citations that must be passages retrieved for that loan |
| Tone | A word check rejects words that blame or judge borrowers |
| Fair lending | No protected attributes or area-level proxies as model inputs; HMDA demographics used only in the fairness check |
| No credit-decision language | A check rejects wording such as "approve the loan" or "creditworthy"; the text is rewritten once, then falls back. Flags and scores are described as signals for review |
| Fallbacks | 2 retries with backoff, then Groq `gpt-oss`, then OpenRouter's free Gemma, then a template explanation from the loan's facts (for chat, the query results without a narrative). A refit that loses the champion check keeps the current model; a tier whose order check doesn't pick the model uses the rule |

**Red team.** On December 14, 2026, all 25 attack inputs were blocked (8 prompt injections, 8 demographic-inference requests, 7 non-SELECT SQL attempts, 2 out of scope); 19 of them by the input check alone.

**Human review.** Each release, analysts work a **review queue in each tier**: the 50 highest-ranked loans in that tier with no review yet, in the tier's order. They confirm or dismiss each loan, with an optional note. A reviewed loan leaves the queue and the next one takes its place. Reviewed loans are tracked on their own page with their tier and probability at the time and what happened to them since. A review records the analyst's judgment; it does not change the loan, its score or the list. Answers the LLM grades low-confidence are labeled for review.

## API and application
Duration: 3:00

**API.** The full contract is an OpenAPI 3.1 spec: browse it at [loansight-api-docs.vercel.app](https://loansight-api-docs.vercel.app) or read [`docs/api/openapi.yaml`](https://github.com/codeofduty3/loansight/blob/staging/docs/api/openapi.yaml). It has 17 operations: loan lookup; the list with its summary and movement; each tier's review queue and the reviews; the agents (`/explain`, `/ask`); portfolio and fairness summaries; releases, the model registry, the design check and the queue results; serving reload; and health. Every call except `/health` needs an API key. The list and each release say which order each tier uses.

**Application.** A Streamlit app with no password: each reviewer picks their name at a sign-in step, and reviews are recorded under it. A release selector picks any served release: March 2022 to June 2025 (outcomes complete), September 2025 to March 2026 (outcomes so far), or June 2026 (live). A servicer filter narrows the portfolio, the list and the review queues. After a Home page, the app has eight pages:

1. **Payment-trouble list:** a card per tier with its count and whether the rule or the model orders it; how loans moved since the previous release (new, worse or better tier, recovered, defaulted, paid off); then the loans, filtered by tier, state, servicer and other groups, with a CSV download.
2. **Review queues:** one queue of 50 per tier, one loan at a time, with Confirm, Dismiss and an optional note.
3. **Confirmed loans:** every reviewed loan with its decision, reviewer, tier and probability, and whether it went on to default.
4. **Loan detail:** a search box that opens any loan, on the list or not; why it is flagged (or where it stands if it isn't on the list), its details, 36 months of payments, its tier across releases and the Risk Explainer.
5. **Portfolio**, 6. **Fairness**, 7. **Ask LoanSight** (chat that shows the SQL, the rows and each data-tool call behind each answer), 8. **Releases and model** (each release's model and tier orders, every retrain, and the 14-release design check).

![Payment-trouble list wireframe](images/wireframes/payment-trouble.png)

![Loan detail wireframe](images/wireframes/loan-detail.png)

Wireframes for every page are in [`docs/images/wireframes/`](https://github.com/codeofduty3/loansight/tree/staging/docs/images/wireframes).

## Testing, evaluation and cost
Duration: 2:00

- **Unit tests (pytest):** layout gate, silver, `reconcile_months` and gold builds; label logic (forbearance, prepayment and cured loans) and point-in-time features; rules, tiers, model, retraining, design check, list and fairness; SQL validator, guardrails, MCP tools, RAG and agents with fake LLM replies; API endpoints and app pages.
- **Integration tests:** the DAGs end to end with S3 and the APIs mocked, on made-up fixtures that include a corrupted file, a bad range, duplicates and restated months; every API endpoint on the serving fixture; agent flows with recorded LLM responses.
- **CI (GitHub Actions):** `ci.yml` runs ruff, the link check, a secret scan, tests per component, Docker builds and Terraform checks on every pull request. `deploy.yml` deploys staging on every merge to `staging` and production on a merge to `main`. `llm-eval.yml` replays the recorded golden and red-team sets on every change to the agents or guardrails.

**LLM evaluation results:**

| Evaluation | Result | Target |
|---|---|---|
| Portfolio Analyst golden set (60 questions) | **75%** (24 of 32 exact questions) on the OpenAI default; 27 of 28 vague questions handled (2026-12-15) | 85%: not met |
| Risk Explainer rubric (10 explanations) | Faithfulness **4.7** by the LLM judge and **4.15** by two people, with no wrong number (2026-12-18) | 4.0: met |
| Guardrail red team | **25 of 25** blocked (2026-12-14) | All reported |
| Provider comparison (30 shared questions and the red team) | **OpenAI stays the default.** Claude Haiku 5.5 is the runner-up: 8 of 14 exact against OpenAI's 9, p95 11.0 s against 23.4 s, $0.16 against $0.72 per 100 requests (run 2026-12-15, decided 2026-12-18) | |

**Cost and speed:** every LLM call is logged to `llm_calls` with tokens, latency and cost. On the OpenAI default, 100 `/ask` requests cost $0.72, under the $0.02-a-request target. Agent p95 latency was 23.4 s, over the 10-second target. The full backfill cost about $7.70 in processing-instance time. Response caching, a small model for routing and code-based checks keep the cost per request low.

## Plan and team
Duration: 2:00

| Milestone | Focus | Owner |
|---|---|---|
| M0 | Setup: repo layout, CI, branch protection, the serving-file contract and its fixture | Dany, Julio |
| M1–M2 | Ingestion, the big-data pipeline, data-quality checks, the backfill of past releases (run on AWS December 13), HMDA and the risk tasks in the DAGs | Julio |
| M3 | Rules engine, tiers and the r2 order; the model with retraining, calibration, champion and order checks; the 14-release check (December 14); the list, list movement and fairness report | Dany |
| M4 | Agents from Kahan's prototype: LiteLLM, the MCP server, the shared response shape, Servicing Guide and glossary passages, guardrails, the golden and red-team sets, the rubric and the provider comparison | Kahan |
| M5 | FastAPI: health and release switching, the read endpoints, reviews in SQLite with S3 backups, `/ask` and `/explain` | Dany / Kahan |
| M6 | Streamlit app, following the wireframes | Dany |
| M7 | Cloud deployment: Terraform for S3, IAM, ECR, both instances and EventBridge; `deploy.yml`; the Streamlit app on the API instance; the daily schedule, on since December 15 | Dany / Julio |
| M8 | Testing and release: the end-to-end test on staging and the promotion of `staging` to `main` | Dany |
| M9 | Token and cost report, final docs, README, Codelab, video and final report | Kahan (cost report), Dany |

The dry run on the 20% sample (December 10–11) set the design. The 14-release check on the loans outside the sample confirmed it on December 14, and `risk_backfill` wrote the first real serving file on December 15: 18 releases, March 2022 to June 2026. The minimum version (rules, tiers and rule order for every release, a review queue of 50 per tier, the live June 2026 release, then the model and the order check) was all built; the stretch goals were not. 34 of the 40 issues were closed by December 18, with testing, release and final polish still open.

Work is tracked on the [build board](https://github.com/orgs/codeofduty3/projects/1) and in [`docs/project-plan.md`](https://github.com/codeofduty3/loansight/blob/staging/docs/project-plan.md).

Final delivery: December 18, 2026.
