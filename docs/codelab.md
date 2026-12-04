summary: LoanSight proposal walkthrough: an agentic big-data platform for Fannie Mae mortgage default risk, from ingestion to agents.
id: loansight-proposal
categories: data-engineering,duckdb,spark,airflow,langgraph,mcp,fastapi,streamlit
environments: Web
status: Published
authors: Julio Sepulveda, Kahan, Dany
feedback link: https://github.com/codeofduty3/loansight/issues

# LoanSight: Proposal and Architecture

## Overview
Duration: 2:00

LoanSight turns Fannie Mae Single-Family Loan Performance Data into origination-time default risk scores, and gives analysts an agent-driven app to score loans, review a watchlist and ask questions in plain English.

**DAMG 7245 Big Data and Intelligent Analytics, Fall 2026 · Final Project Proposal**

| | |
|---|---|
| Team | Julio Sepulveda (data engineering), Kahan (ML and LLM/agents), Dany (cloud, app and QA) |
| Proposal due | December 4, 2026 |
| Final delivery | December 18, 2026 |

The platform has four parts:

- **Data engineering:** Airflow ingestion from the Fannie Mae API and HMDA into S3 bronze, silver and gold Parquet layers, with audit checks at every layer.
- **Machine learning:** logistic regression (primary) and XGBoost (comparison), tested out of time.
- **Agents:** a LangGraph router, a Risk Explainer and a Portfolio Analyst that queries the gold tables through an MCP server.
- **Application:** a FastAPI backend on Render and a Streamlit front end on Streamlit Community Cloud.

The full proposal is the [repository README](https://github.com/codeofduty3/loansight#readme).

## The problem
Duration: 2:00

Fannie Mae publishes loan-level origination details and month-by-month payment history. The data is valuable but hard to use:

- **Volume:** one row per loan per month. The 2020 Q1 file alone is 8.46 GiB uncompressed and 28.3 million loan-month rows.
- **Format:** pipe-delimited files with no header row and a layout that changes between releases (118 positions in the November 2026 glossary, 114 fields per row in the 2020 Q1 file).
- **Outcomes:** default is only known after the payment history plays out, and 55% of 2020 Q1 loans prepaid within 36 months.
- **Access:** analysts who are not data engineers cannot easily query the data or see why a model scored a loan as risky.

Stakeholders: credit risk analysts, housing finance agencies, loss mitigation and servicing teams, regulators and researchers.

## Data sources and scope
Duration: 3:00

| Source | Use |
|---|---|
| Fannie Mae Single-Family Loan Performance Data, 2019–2021 vintages (12 quarters) | Model data |
| HMDA 2018–2020, aggregated to metro × year | Context shown in the app, not a model input |
| Fannie Mae Selling Guide and data glossary | RAG corpus for the Risk Explainer |

**Sampling:** 20% of loans per quarter, selected with `hash(loan_id) % 5 = 0` in DuckDB, so every month of a sampled loan is kept. The sample has 2,340,895 loans out of 11,712,673.

**Tested and dropped:** FHFA house prices, BLS unemployment and FRED mortgage rates. They were joined and tested under a decision rule set before testing, and none passed it.

**Access pattern:** the Fannie Mae API uses OAuth client credentials and returns signed S3 links that expire in about an hour, so each download requests its link right before fetching.

## Architecture
Duration: 3:00

The data flows in this order:

1. **Airflow** (Docker, local) requests each quarter's signed link and lands the file in **S3 bronze**.
2. **Spark on EMR Serverless or DuckDB** (decision pending the instructor's guidance) parses, types and samples the data into **silver**, then builds the default label and features into **gold**.
3. A training job fits the models and writes **model artifacts** and **loan scores**.
4. An embedding job loads the Selling Guide into **Chroma**.
5. **FastAPI** on Render serves scores and runs the **LangGraph agents**.
6. **Streamlit** on Streamlit Community Cloud is the user interface.

Secrets are host environment variables and GitHub Actions secrets. LLM traces go to LangSmith. The full system and data flow diagrams are in Section 5.3 of the README.

## Bronze, silver and gold layers
Duration: 3:00

| Layer | Contents | Tables |
|---|---|---|
| Bronze | Files exactly as downloaded, never edited | `fannie/raw/{year}{quarter}.zip`, `hmda/raw/{year}.csv` |
| Silver | Typed, decoded, sampled Parquet, partitioned by acquisition year and quarter | `fannie_origination` (1 row per loan), `fannie_performance` (1 row per loan-month), `hmda_clean` |
| Gold | Analysis-ready tables | `loan_features`, `hmda_context`, `loan_scores`, `watchlist` |

Each quarter has a manifest with file name, size, checksum, row count and the DuckDB version used for the sampling hash. Loads are batch and quarterly: a rerun rebuilds only that quarter's partitions.

## Default label
Duration: 3:00

- **Loan age** = months since first payment (field 15) + 1.
- **Default:** within 36 months, 90+ days delinquent (field 40 ≥ 3) outside forbearance (field 102 ≠ F), or a default zero-balance code (02, 03, 09, 15).
- **Non-default exits:** codes 06 and 16. Code 96 is censoring.
- **Primary population (conditional):** loans that reach 36 months without prepaying, plus defaults.
- **Sensitivity (unconditional):** all loans, with prepaid loans counted as non-defaults.

2020 Q1 full file: 683,742 loans, unconditional default rate 2.01%, conditional 4.39%.

## Proof of concept
Duration: 4:00

The prototyping work is in the repository as executed notebooks:

| Notebook | What it shows |
|---|---|
| [01 Ingestion and sampling](https://github.com/codeofduty3/loansight/blob/main/notebooks/01_ingestion_and_sampling.ipynb) | API flow, layout and sample-share gates, manifest with checksums |
| [02 Schema and data quality](https://github.com/codeofduty3/loansight/blob/main/notebooks/02_schema_and_data_quality.ipynb) | Field counts, duplicates, missing and out-of-range values, forbearance coding |
| [03 Default label](https://github.com/codeofduty3/loansight/blob/main/notebooks/03_default_label.ipynb) | Label rebuilt from monthly records and checked against the modeling table |
| [04 Context sources](https://github.com/codeofduty3/loansight/blob/main/notebooks/04_context_sources.ipynb) | HMDA, FHFA, BLS and FRED coverage |
| [05 Models and decision rule](https://github.com/codeofduty3/loansight/blob/main/notebooks/05_models_and_decision_rule.ipynb) | Out-of-time test and the decision rule |
| [06 EDA](https://github.com/codeofduty3/loansight/blob/main/notebooks/06_eda.ipynb) | Distributions, forbearance spike, refinance wave |

Key audit results on the 2020 Q1 full file: 114 fields in every row, 0 duplicate loan-month pairs, 0.05% null credit score, peak forbearance 5.5% of loan-months (May 2020).

## Models and the decision rule
Duration: 3:00

Out-of-time test: train on 2019 vintages, test on 2020–2021.

| Model | Conditional AUC (primary) | Unconditional AUC |
|---|---|---|
| Logistic regression | 0.7769 | 0.7950 |
| XGBoost, origination features | 0.7750 | 0.7770 |
| XGBoost, with economic features | 0.7671 | 0.7766 |

**Decision rule (set before testing):** keep economic features only if they add at least 0.005 AUC on every seed, with a bootstrap interval above zero. They did not, so they are not kept.

Logistic regression is the primary model and XGBoost is the comparison. The 0.78 AUC target is met under the unconditional label and narrowly missed under the conditional label.

## Agents
Duration: 3:00

The model produces the score. The agents explain it and answer questions about the data.

- **Router** (smaller Claude model): sends each request to the Risk Explainer, the Portfolio Analyst or a polite refusal.
- **Risk Explainer:** gets the score and its drivers (coefficients or SHAP), retrieves Selling Guide passages from Chroma, and writes a structured explanation with citations.
- **Portfolio Analyst:** writes SQL from the gold schema, a validator checks it (SELECT only, approved tables, mandatory LIMIT), and up to two retries fix rejected queries. The query runs read-only through the MCP server, and the answer may use only numbers returned by the query.

All outputs are Pydantic models, for example `RiskExplanation{summary, top_drivers[], cited_sources[], confidence}`.

## Guardrails and human review
Duration: 2:00

| Layer | Mechanism |
|---|---|
| Input | Length limits, prompt-injection detection, topic filter, refusal of protected-attribute requests |
| SQL | `sqlglot` validation, table allowlist, mandatory LIMIT, read-only DuckDB connection |
| Output | Pydantic schemas, a grounding check that every number came from a tool, required citations |
| Fallbacks | Retry with backoff, then the smaller model, then the score and drivers without narrative |

**Human approval is required** to add loans to the watchlist, to run queries above a cost threshold, and for answers marked low-confidence.

## API and application
Duration: 2:00

| Method | Endpoint | Purpose |
|---|---|---|
| POST | `/score` | Score an origination profile |
| POST | `/explain` | Risk Explainer explanation with citations |
| POST | `/ask` | Portfolio Analyst answer, with SQL and data |
| GET | `/portfolio/summary` | Default rates by vintage, state and metro |
| GET | `/watchlist` | Pending and confirmed loans |
| POST | `/watchlist/{loan_id}/review` | Approve or reject with a reason |
| GET | `/health` | Service health |

The Streamlit app has a what-if scorer, a portfolio dashboard, a watchlist with approve and reject actions, and an agent chat that shows the SQL behind each answer.

## Testing, evaluation and cost
Duration: 2:00

- **Unit tests:** parsing, type casting, label logic, HMDA aggregation, SQL validator, Pydantic models, LLM wrappers with mocked responses.
- **Integration tests:** the pipeline on a small committed sample, every API endpoint, agent flows with recorded LLM responses.
- **CI (GitHub Actions):** lint, unit tests, integration tests and Docker build on every pull request.
- **LLM evaluation:** a 50-question golden set for the Portfolio Analyst, rubric grading for the Risk Explainer, and a red-team set for the guardrails.
- **Cost:** every LLM call is logged with tokens, latency and cost. Prompt caching, response caching and the smaller model for routing keep the cost per request low.

## Plan and team
Duration: 2:00

| Milestone | Focus | Owner |
|---|---|---|
| M1–M2 | Ingestion and the big-data pipeline | Julio |
| M3 | Models, agents, RAG and guardrails | Kahan |
| M4 | FastAPI, MCP server, model serving | Kahan / Dany |
| M5–M6 | Streamlit app and cloud deployment | Dany / Julio |
| M7 | Tests, CI and evaluation | All |
| M8 | Codelab, video, README and cost report | All |

Final delivery: December 18, 2026.

**Open questions for the instructor:** whether Spark is required or DuckDB meets the big-data requirement, and whether a separately deployed API is required.
