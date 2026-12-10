summary: LoanSight proposal walkthrough: an agentic big-data platform that flags active Fannie Mae loans likely to default, using rules where payment history exists and a model where it doesn't.
id: loansight-proposal
categories: data-engineering,duckdb,spark,airflow,langgraph,mcp,fastapi,streamlit
environments: Web
status: Published
authors: Julio Sepulveda, Kahan, Dany
feedback link: https://github.com/codeofduty3/loansight/issues

# LoanSight: Proposal and Architecture

## Overview
Duration: 2:00

LoanSight takes in each Fannie Mae Single-Family Loan Performance release and **flags active loans likely to default in the next 12 months**. Analysts review the flags, see why each loan was flagged, and ask questions in plain English through an agent-driven app.

**DAMG 7245 Big Data and Intelligent Analytics, Fall 2026 · Final Project Proposal**

| | |
|---|---|
| Team | Julio Sepulveda (data engineering), Kahan (LLM and agents), Dany (cloud, application and ML) |
| Proposal due | December 7, 2026 (revised) |
| Final delivery | December 18, 2026 |

**Default** means 90 or more days behind on payments (outside an approved forbearance, a temporary pause in payments), or a loan that ends in foreclosure, a short sale or a similar loss.

The prototype split active loans into two groups:

- **Loans with payment trouble:** 30+ days late now, late in any of the last 12 months, or in forbearance now or in the last 6 months.
- **Loans with clean payment records:** everything else.

For each group it compared **payment rules** (yes/no checks on recent payments, such as "60+ days late now") with a **logistic regression model** that combines the loan's details from when it was made with its payment history, giving both the same number of loans to flag. In the 2024 test releases (20% sample), payment rules matched or beat the model for loans with payment trouble. Loans with clean payment records held about a third of defaults; no payment rule can flag them, and there the model did about twice as well as simple rankings on credit score, DTI and LTV. So the proposed design produces **two lists** each release:

| List | Which loans | Chosen by | Flagged loans that defaulted (2024 test) | Use |
|---|---|---|---|---|
| Payment-trouble | All loans with payment trouble (about 3.7% of loans, roughly 400,000 a release) | Severity tiers | About 1 in 7 | Totals by tier, movement since the last release and groups; loans on request |
| Hidden-risk | Loans with clean payment records (about 96% of loans, 31% of defaults) | The model's top 0.5% (about 55,000 loans) | About 1 in 37 | Watch list; analysts review a queue of the 50 highest-ranked new loans each release |

This rests on one test year, and an earlier test on 2021 gave the opposite answer, so the design is **provisional**: as soon as the full data is loaded, we check it on every quarterly release from March 2022 to June 2025.

The platform has four parts:

- **Data engineering:** Airflow and Spark on AWS EC2 load every loan from 2019 Q1 onward from the Fannie Mae API, plus HMDA, into S3 bronze, silver and gold Parquet layers, with data-quality checks that stop the run on failure.
- **Data science:** a rules engine with severity tiers, and a model retrained each quarter for loans with clean payment records.
- **Agents:** a LangGraph router, a Risk Explainer and a Portfolio Analyst that queries the gold tables through an MCP server.
- **Application:** a FastAPI backend on an AWS EC2 instance ([API spec](https://loansight-api-docs.vercel.app)) and a Streamlit front end on Streamlit Community Cloud.

The full proposal is the [repository README](https://github.com/codeofduty3/loansight#readme).

## The problem
Duration: 2:00

Fannie Mae publishes loan-level origination details and month-by-month payment history. The data is valuable but hard to use:

- **Volume:** one row per loan per month. The 2020 Q1 file alone is 8.46 GiB uncompressed and 28.3 million loan-month rows.
- **Structure:** pipe-delimited files with no header row and a layout that changes between releases (118 positions in the November 2026 glossary, 114 fields per row in the files). The values are clean; the work is turning monthly rows into something an analyst can use.
- **Too many flags, no order:** loans with payment trouble are about 3.7% of active loans each release, roughly 400,000 loans a release across loans acquired since 2019. No team can review that many one by one.
- **Hidden risk:** in our 2024 test releases, about a third of next year's defaults came from loans with clean payment records (far more in 2020), which payment rules cannot see.
- **Access:** analysts who are not data engineers cannot easily query the data or see why a loan was flagged.

Stakeholders: credit risk analysts, loss mitigation and servicing teams, housing finance agencies, regulators and researchers.

**Where LoanSight fits.** Fannie Mae and commercial vendors (ICE, CoreLogic, Moody's Analytics and others) already run credit models on fuller data. LoanSight is an open, reproducible reference pipeline on public data: scoring that uses only data available at each release, a published comparison of rules and model, plain-English explanations and a fairness check.

## Data sources and scope
Duration: 3:00

| Source | Why we need it |
|---|---|
| Fannie Mae Single-Family Loan Performance Data: every loan acquired from 2019 Q1 onward (about 14.6 million loans), with each new acquisition quarter added as it is published, and monthly performance through the latest release (June 2026 today) | Everything the lists and models use |
| HMDA, aggregated to metro × year | The fairness check: Fannie Mae's files have no demographics, so HMDA is the only way to see whether the lists fall more heavily on some communities |
| Fannie Mae Selling Guide, Servicing Guide and data glossary | Guidance passages for the Risk Explainer |
| FHFA house prices, BLS unemployment, FRED mortgage rates | Stretch goal: candidate model inputs, kept only if they pass a decision rule |

**All loans, no sampling.** The pipeline loads every loan. The prototype notebooks used a 20% sample (2,930,847 loans); those results are rerun on all loans.

**Access pattern:** the Fannie Mae API uses OAuth client credentials and returns signed S3 links that expire in about an hour, so each download requests its link right before fetching. Each release re-delivers every acquisition quarter with its full history; the pipeline writes only the new months.

## Architecture
Duration: 3:00

Everything runs on AWS (us-east-1) and is created with Terraform.

1. **Airflow** (Docker on a processing EC2 instance, r6i.2xlarge, started weekly by EventBridge Scheduler and stopped when the run ends) checks for a new release, requests each quarter's signed link and lands the zip in **S3 bronze**.
2. **Spark** on the same instance detects the file layout (`layouts.yaml`), types the fields and writes **silver**. Checks for corrections, row counts and value ranges stop the run on failure.
3. Spark builds, for each quarterly release, one row per active loan described with only data available at that release (`loan_snapshots`), and the 12-month outcome in its own table (`loan_outcomes`). This is **gold**.
4. The **rules engine** flags loans with payment trouble and assigns tiers; the **model** is retrained, calibrated, checked against the current model and a simple ranking, and scores loans with clean payment records. Both lists and the review queue go to **watchlist**.
5. `export_serving` writes a DuckDB file (lists, listed loans, summaries, `loan_index`) to S3. The API instance downloads it each release.
6. **FastAPI** on an always-on API EC2 instance (t3.medium, Caddy for HTTPS) serves the app and runs the **LangGraph agents**, which read data only through an **MCP server**. LLM calls go through **LiteLLM** (Groq by default, OpenRouter as fallback).
7. **Streamlit** on Streamlit Community Cloud is the user interface, private to invited analysts.

Review decisions, LLM call logs and the response cache live in SQLite on the API instance, which is copied to S3 after every review and nightly.

![LoanSight cloud architecture](images/architecture/loansight_architecture.png)

The data flow, the Airflow DAGs and the Terraform resources are in Section 5.3 of the README.

## Bronze, silver and gold layers
Duration: 3:00

| Layer | Contents | Tables |
|---|---|---|
| Bronze | Zips as downloaded, kept only for the latest release (lifecycle rule, about 100 days) | `bronze/fannie_mae/zip/{release}/{yyyyQq}.zip`, `bronze/hmda/{year}.csv` |
| Silver | Typed Parquet, all loans, category codes kept as published; partitioned by acquisition quarter, sorted by loan ID; grows by the new months each release | `fannie_origination` (1 row per loan), `fannie_performance` (1 row per loan-month), `hmda_clean` |
| Gold | Partitioned by release, sorted by loan ID; each release written once (outcomes updated as they become known) | `loan_snapshots`, `loan_outcomes`, `loan_flags`, `loan_scores`, `watchlist`, `list_movement`, `model_registry`, `hmda_context`, `fairness_report` |

Every column of every gold table is listed in the README (Section 5.4, Gold table design).

**Data engineering challenges** the pipeline handles:

- **Layout changes:** no header row. Each file's field count picks a known layout from `layouts.yaml`; an unknown count stops the load, and a weekly task warns when Fannie Mae's glossary changes.
- **Corrections:** each release re-sends past months. Row counts and a fingerprint per month catch changes; small corrections rewrite that quarter, large ones stop the run.
- **Monthly rows to release snapshots:** hundreds of millions of loan-month rows become one row per active loan per release (about 11 million rows a release).
- **Point in time:** no feature may use a month after the release. The check (blank later months, features must not change) runs on a sample of loans every release.
- **Forbearance:** delinquency during approved forbearance is not a default, and the forbearance field is blank throughout 2019.

Each release has a manifest with every file's size, checksum, row count and check results.

## Default label and the two lists
Duration: 3:00

- **Default:** 90+ days delinquent (field 40 ≥ 3) outside forbearance (field 102 ≠ F), or a default zero-balance code (02, 03, 09, 15).
- **Label:** at each release, for each active loan not already in default, did it default in the **next 12 months**? A loan that prepays inside the window counts as 0.
- **Point in time:** every input must have been known at the release. Fields filled only at or after a default (foreclosure dates, losses) are never inputs.

**Payment-trouble list (rule R9) and its tiers** (each loan gets the first tier it meets):

| Tier | Condition | Share of the list | Default in next 12 months (2024 test) |
|---|---|---|---|
| 1 | 60+ days late now | 8% | 66% |
| 2 | 30 days late now | 22% | 21% |
| 3 | In forbearance now or in the last 6 months | 2% | 14% |
| 4 | Current now, late in the last 12 months | 68% | 6% |

**Hidden-risk list:** a logistic regression on origination features, payment history, loan age and rate change ranks loans with clean payment records; the top 0.5% are listed, each with a calibrated probability.

**Retraining each release:** train on the 8 most recent releases with complete 12-month outcomes (a 1-in-8 sample of loans, chosen by a hash of the loan ID), hold out the most recent complete release to calibrate and compare, and replace the current model only if the refit does at least as well and beats the risk-points ranking. If no model beats risk points, the list is ranked by risk points and the app says so. Every score is stored with its model version.

## Proof of concept
Duration: 4:00

The prototyping work is in the repository as executed notebooks:

| Notebook | What it shows |
|---|---|
| [01 Ingestion and sampling](https://github.com/codeofduty3/loansight/blob/main/notebooks/01_ingestion_and_sampling.ipynb) | API flow, layout and sample-share gates, manifest with checksums |
| [02 Schema and data quality](https://github.com/codeofduty3/loansight/blob/main/notebooks/02_schema_and_data_quality.ipynb) | Field counts, duplicates, missing and out-of-range values, forbearance coding |
| [03 Default label](https://github.com/codeofduty3/loansight/blob/main/notebooks/03_default_label.ipynb) | Label rebuilt from monthly records and checked against the modeling table |
| [04 Context sources](https://github.com/codeofduty3/loansight/blob/main/notebooks/04_context_sources.ipynb) | HMDA, FHFA, BLS and FRED coverage |
| [05 Models and decision rule](https://github.com/codeofduty3/loansight/blob/main/notebooks/05_models_and_decision_rule.ipynb) | Earlier origination-only model; economic features fail the decision rule |
| [06 EDA](https://github.com/codeofduty3/loansight/blob/main/notebooks/06_eda.ipynb) | Distributions, forbearance spike, refinance wave |
| [07 Simple rules](https://github.com/codeofduty3/loansight/blob/main/notebooks/07_rules_baseline.ipynb) | Payment and loan-detail rules at every release, 2019–2021 |
| [08 Model vs rules](https://github.com/codeofduty3/loansight/blob/main/notebooks/08_model_vs_rules.ipynb) | Model trained on 2019, tested on 2021 |
| [09 Model vs rules after the pandemic](https://github.com/codeofduty3/loansight/blob/main/notebooks/09_model_vs_rules_2024.ipynb) | Model trained on 2021–2022, tested on 2024; tiers; loans with clean payment records |

Key audit results on the 2020 Q1 full file: 114 fields in every row, 0 duplicate loan-month pairs, 0.05% null credit score, peak forbearance 5.5% of loan-months (May 2020).

**AI service prototype** (Kahan, branch [`kahan/ai-service`](https://github.com/codeofduty3/loansight/tree/kahan/ai-service)). A Streamlit app that runs the whole agent stack on real Fannie Mae data (20% sample, 2019 Q1 and 2020 Q1 loans) in one process:

- **MCP server** with read-only tools over a DuckDB serving file, the model and the guidance index, with every call audited.
- **SQL safety:** a `sqlglot` validator and a DuckDB connection with no file or network access; 28 attack queries in the tests, all rejected.
- **Guidance search:** 92 passages from 11 Selling Guide sections, fastembed embeddings, exact cosine search.
- **Agents:** Portfolio Analyst (question → validated SQL → grounded answer) and Risk Explainer (score, drivers, cited passages). The routing shortcut, one-rewrite rule, template fallback and decision-language check in the final design come from here.
- **Groq** with OpenRouter as fallback, a response cache and every call logged; 54 tests; about 570 MB of memory.

It predates the two-list design, so for the final version its model is replaced by the 12-month release model, its what-if scorer (`score_loan`, `/score`) is dropped, the Risk Explainer gains the payment-trouble path with Servicing Guide passages, LLM calls move to LiteLLM, and responses take the shape in the API spec.

## What the prototype found
Duration: 4:00

**1. Simple payment rules were strong in 2019–2021.** Flagging every loan with payment trouble picked out about 4% of loans and caught 69% of next year's defaults. Thresholds on credit score, DTI or LTV alone were weak.

**2. A model trained on the pandemic year failed on 2021.** Trained on 2019 releases (outcomes in 2020) and tested on 2021, it lost to the rules: 69% of defaults caught against the rule's 77% at the same list size. In 2020, defaults came from borrowers with clean records, so the model learned the wrong lessons. **This suggests the model should be retrained on recent data;** how much that matters in calmer periods is still to be tested.

**3. In 2024, on loans with payment trouble, the model only tied the rules.** Trained on 2021–2022 and tested on 2024 (8.96 million loan-releases, 66,327 defaults), it catches 1–3 points more defaults than most rules at the same list size, and "60+ days late" still beats it. For ordering the list, the tiers beat the model at the top (67% vs 59% default in the first 5%). **On this evidence, this list uses the rule and the tiers,** pending the wider check.

**4. In 2024, on loans with clean payment records, the model beat every simple ranking we tried.** Same list size inside this group (base rate 0.24%):

| List | Model | Origination features only | Lowest credit score first | Risk points |
|---|---|---|---|---|
| Top 0.5% | **2.74%** default | 2.24% | 1.22% | 1.28% |
| Top 1% | **2.26%** | 1.87% | 1.13% | 1.02% |
| Top 5% | **1.32%** | 1.18% | 0.91% | 0.94% |

Risk points: one point each for credit score under 660, DTI over 45% and LTV over 95%. Most of the gain comes from combining loan details, and the list is thin (about 1 in 37 default), so it is a watch list; only a queue of 50 loans per release is reviewed one by one.

**5. Calibrated probabilities were close in 2024:** 0.67% predicted against 0.74% actual. In the 2021 test they were off by more than double.

**Earlier work, origination-only model:** logistic regression, out-of-time AUC 0.795 (train on loans acquired in 2019, test on 2020–2021). Economic features failed a decision rule set before testing.

**Limits:** the main results come from one post-pandemic test year, and the 2021 test gave the opposite answer. Also: a 20% sample (rerun on all loans as a first task), no loans that started before 2019, only logistic regression tested, and the 2024 test was designed after the 2021 test failed. The wider check (next step) covers 14 releases but still only about three years.

## Evaluation and decision rules
Duration: 2:00

- **Same list size:** every comparison gives the model a list as long as the rule's, and reports the share that defaults and the share of defaults caught, with the base rate.
- **Out of time:** train on earlier releases, calibrate on a later one, test on releases whose outcomes come after both.
- **Wider check (as soon as the full data is loaded):** rerun every comparison on each quarterly release from March 2022 to June 2025 (14 releases), each with the model the retraining rule would have produced at the time, reported per release. The two-list design is kept only if the model beats the risk-points ranking on clean loans, and the tiers stay at least as good as the model on the payment-trouble list, in at least 10 of the 14 releases. Otherwise we change the design and say so.
- **At every retrain:** a refit replaces the current model only if it does at least as well on the held-out release. If the model ever fails to beat the risk-points ranking there, the hidden-risk list uses the ranking instead, and the app says so.
- **Stretch goals,** each kept only under its rule: XGBoost (must beat logistic regression by 0.005 AUC on every seed) and economic features (0.005 AUC on every seed, bootstrap interval above zero).
- **Fairness check:** for each release, flag rates and precision of both lists across states and HMDA metro groups (for example, by minority applicant share). Metro-level data cannot show how any individual borrower was treated; the report says so.

## Agents
Duration: 3:00

The rules and the model produce the flags. The agents explain them and answer questions about the data.

- **Router** (`llm-small`): sends each request to the Risk Explainer, the Portfolio Analyst or a polite refusal.
- **Risk Explainer** (`llm-large`): for the payment-trouble list, explains the rule that fired, the tier and the payment history, with Servicing Guide passages on delinquency, forbearance and workouts. For the hidden-risk list, explains the model's main drivers, with Selling Guide passages on the relevant underwriting limits.
- **Portfolio Analyst** (`llm-large`): writes SQL from the schema, a validator checks it (SELECT only, approved tables, mandatory LIMIT), and up to two retries fix rejected queries. The answer may use only numbers returned by the query.

**Data access through MCP.** The agents never touch the data directly. A read-only MCP server (`loansight-data`) offers six tools: `get_loan`, `search_guidance`, `list_tables`, `describe_table`, `schema_overview` and `run_sql`. HMDA data is not reachable from it.

**Guidance search.** No vector database: the guide passages (92 today) and their fastembed embeddings are two files in S3, searched by exact cosine similarity.

**Shortcuts, rewrites and fallbacks.**

- A question that contains a loan ID goes straight to the Risk Explainer, without calling the router model.
- If an explanation fails the grounding check (a number not from a tool, a citation not retrieved, or credit-decision language), it is sent back to the LLM once with the problems listed.
- If the LLM is unavailable or both attempts fail, the Risk Explainer returns a **template explanation** built only from the loan's facts (the rule and tier, or the probability and top 3 drivers), labeled as such.
- The Portfolio Analyst's narrative sees at most 50 rows; the app shows every returned row.

**LLM access.** LiteLLM maps the aliases `llm-small` and `llm-large` to a provider in `llm_config.yaml`: Groq by default, the same models on OpenRouter as fallback, and Anthropic or OpenAI models as a one-line change. Replies are cached per release, and each request has a time limit. All outputs are Pydantic models, for example `FlagExplanation{list, reason, narrative, driver_explanations[], caveats, template}`.

**What the API returns.** `/ask` and `/explain` share one response shape: a `trace_id`, a `status` (`answered`, `fallback`, `needs_confirmation`, `refused` or `error`), the release, the answer, whether it is grounded, whether a fallback was used, warnings, token usage and cost, and latency. `/ask` adds the route, SQL and rows; `/explain` adds the explanation and its citations. A fallback is still a normal response, so the app always has something to show.

## Guardrails and human review
Duration: 2:00

| Layer | Mechanism |
|---|---|
| Input | Length limits, prompt-injection detection, topic filter, refusal of protected-attribute requests |
| SQL | `sqlglot` validation, table allowlist, mandatory LIMIT, read-only DuckDB connection |
| Output | Pydantic schemas, a grounding check that every number came from a tool, required citations |
| Fair lending | No protected attributes or area-level proxies as model inputs; HMDA demographics used only in the fairness check |
| No credit-decision language | A check rejects wording such as "approve the loan" or "not creditworthy"; the text is rewritten once, then falls back. Flags and scores are described as signals for review |
| Fallbacks | Retry with backoff, then the same model on OpenRouter, then a template explanation from the loan's facts (for chat, the query results without a narrative); a failed retrain keeps the previous model |

**Human review.** Each release, analysts confirm or dismiss the flags in a queue of the 50 highest-ranked hidden-risk loans new to the list, with a reason required to dismiss. A reviewed loan leaves the queue and the next new loan takes its place; confirmed loans are tracked on their own page with what happened to them since. A review records the analyst's judgment; it does not change the loan, its score or the list. The payment-trouble list needs no review: the rule decides membership. Queries above a cost threshold need confirmation, and low-confidence answers are labeled.

## API and application
Duration: 3:00

**API.** The full contract is an OpenAPI 3.1 (Swagger) spec: browse it at [loansight-api-docs.vercel.app](https://loansight-api-docs.vercel.app) or read [`docs/api/openapi.yaml`](https://github.com/codeofduty3/loansight/blob/main/docs/api/openapi.yaml). It has 13 endpoints: loan lookup, the two lists with summaries and movement, the review queue and reviews, the agents (`/explain`, `/ask`), portfolio and fairness summaries, releases, the model registry and health.

**Application.** A private Streamlit app. Every page has a release selector (replay March 2022 – June 2025, outcomes so far through March 2026, live June 2026) and a **Find a loan** box that opens any loan, on a list or not.

1. **Payment-trouble list:** counts by tier, a movement table since the previous release (newly late, worse, recovered, defaulted, paid off), counts by state or other group; clicking a number lists those loans, with a CSV download.
2. **Hidden-risk list:** the 50-loan review queue with probabilities, top drivers and confirm or dismiss for each flag; the full watch list by group.
3. **Loan detail:** why it was flagged (or where it stands if on neither list), details, 36 months of payments, history across releases and the Risk Explainer.
4. **Portfolio dashboard**, 5. **Fairness view**, 6. **Ask LoanSight** (chat that shows the SQL behind each answer), 7. **Releases and model**.

![Payment-trouble list wireframe](images/wireframes/payment-trouble.png)

![Hidden-risk list wireframe](images/wireframes/hidden-risk.png)

![Loan detail wireframe](images/wireframes/loan-detail.png)

Wireframes for every page are in the README (Section 5.3, Components).

## Testing, evaluation and cost
Duration: 2:00

- **Unit tests:** layout detection and parsing, type casting, label logic, rule flags and tiers, point-in-time checks, HMDA aggregation, SQL validator, Pydantic models, LLM wrappers with mocked responses.
- **Integration tests:** the pipeline on a small committed sample, including a corrupted file the data-quality checks must stop; every API endpoint; agent flows with recorded LLM responses.
- **CI (GitHub Actions):** lint, unit tests, integration tests and Docker build on every pull request.
- **LLM evaluation:** a 50-question golden set for the Portfolio Analyst, rubric grading for the Risk Explainer, and a red-team set for the guardrails.
- **Cost:** every LLM call is logged with tokens, latency and cost. Prompt caching, response caching and the smaller model for routing keep the cost per request low.

## Plan and team
Duration: 2:00

| Milestone | Focus | Owner |
|---|---|---|
| M1–M2 | Ingestion, the big-data pipeline, data-quality checks, the backfill of past releases and the serving file | Julio |
| M3 | Rules engine and tiers, hidden-risk model with retraining and calibration, the 14-release check, scores for every replay release, review queue, fairness check | Dany |
| M4 | Agents starting from Kahan's prototype (LiteLLM, the shared response shape, Servicing Guide passages, no what-if scorer), RAG, MCP server, prompts, guardrails and LLM evaluation | Kahan |
| M5 | FastAPI read endpoints and `/ask` and `/explain`, as in the API spec | Dany / Kahan |
| M6 | Streamlit app, following the wireframes | Dany |
| M7 | Cloud deployment: Terraform for EC2, S3, IAM, ECR and EventBridge; Streamlit Community Cloud | Dany / Julio |
| M8 | Tests, CI and evaluation | All |
| M9 | Update and redeploy the Codelab, video, README and cost report | All |

**The wider check comes as early as the data allows,** because the rest of the design depends on it: a dry run on the 20% sample on Dec 8–10, then the full-data run on Dec 11–13, once the backfill has loaded the past releases. **If time runs short,** the minimum version is the rules and tiers for every release, the wider check with its per-release results, and the live June 2026 release.

Final delivery: December 18, 2026.

