# LoanSight: An Agentic Big-Data Platform for Mortgage Default Risk Intelligence

**DAMG 7245 – Big Data and Intelligent Analytics, Fall 2026 · Final Project Proposal**

| | |
|---|---|
| **Team** | Julio Sepulveda · Kahan · Dany |
| **Proposal due** | Friday, December 4, 2026, 4:00 p.m. ET |
| **Final delivery** | December 18, 2026 |
| **Codelab** | [Codelab source](codelab.md) · HTML build in [`docs/codelab/`](codelab/loansight-proposal/index.html) |
| **Video (≤ 10 min)** | _[link to video]_ |

---

## Team and attestation

| Member | Role | Contribution |
|---|---|---|
| Julio Sepulveda | Data engineering lead | 33% |
| Kahan | ML & LLM/agent engineer | 33% |
| Dany | Cloud, application & QA lead | 34% |
| **Total** | | **100%** |

**WE ATTEST THAT WE HAVEN'T USED ANY OTHER STUDENTS' WORK IN OUR ASSIGNMENT AND ABIDE BY THE POLICIES LISTED IN THE STUDENT HANDBOOK.**

---

## 1. Title

**LoanSight: An Agentic Big-Data Platform for Mortgage Default Risk Intelligence**

---

## 2. Introduction

### 2.1 Background

Fannie Mae and Freddie Mac (the government-sponsored enterprises, or GSEs) guarantee a large share of U.S. home mortgages, so the credit performance of those loans matters to lenders, investors, housing finance agencies, regulators and, ultimately, homeowners. The 2008 financial crisis showed how quickly mortgage defaults can spread, and the 2020 pandemic showed how a sudden shock can push many borrowers into forbearance and delinquency at once.

Fannie Mae publishes its **Single-Family Loan Performance Data**: loan-level origination details and month-by-month payment history. The data is valuable for credit risk analysis but difficult to use:

- **Volume:** one row per loan per month. A single 2020 quarter is about 8.5 GiB uncompressed and 28 million loan-month rows.
- **Format:** pipe-delimited files with no header row, coded fields, and a layout that has changed between releases. The current glossary (November 2026) defines 118 positions; the 2020 Q1 file contains 114 fields per row.
- **Outcome definitions:** a loan's default outcome is only known after its payment history plays out, and many loans prepay before the outcome is observed. Labels must handle this censoring carefully.
- **Accessibility:** risk analysts who are not data engineers cannot easily ask questions of the data or understand why a model scored a loan as risky.

### 2.2 Objective

LoanSight ingests Fannie Mae single-family loan performance data for 2019 through 2021 vintages, builds origination-time default models, and gives analysts an agent-driven application to score loans, review a watchlist and ask questions in plain English. HMDA lending data is added as context for each metro and year. It is shown to analysts next to scores and is not a model input.

The project also tests whether economic indicators improve prediction. We tested unemployment, FHFA house prices and mortgage rates out of time, under a decision rule set before testing. None passed the rule, so they are not used in the final model.

| Required component | How LoanSight delivers it |
|---|---|
| **Data engineering** | Airflow-orchestrated ingestion from the Fannie Mae API and HMDA; Spark transformation from raw files to bronze, silver and gold Parquet layers on S3; audit checks at every layer |
| **Agentic components** | LangGraph multi-agent system: a router, a **Risk Explainer agent** (explains scores using model drivers and retrieval over the Fannie Mae Selling Guide) and a **Portfolio Analyst agent** (answers questions through read-only SQL over the gold tables via an MCP server) |
| **Deployed cloud-native architecture** | AWS S3 and EMR Serverless for data; FastAPI API in a Docker container on Render; Streamlit front end on Streamlit Community Cloud; CI/CD via GitHub Actions |
| **User-facing application** | Streamlit app with a what-if loan scorer, a portfolio dashboard, a watchlist with human review, and an agent chat |

**Deliverables:** the data pipeline, a trained default model with an evaluation report, the agent system, a FastAPI backend, the Streamlit app, tests and CI, the Codelab, the video, and the token and cost report.

---

## 3. Project overview

### 3.1 Scope

| Area | In scope | Out of scope |
|---|---|---|
| **Data sources** | Fannie Mae Single-Family Loan Performance Data, 2019–2021 vintages (12 acquisition quarters, 20% of loans sampled per quarter); HMDA 2018–2020, aggregated to metro × year, context only; Fannie Mae Selling Guide and data glossary (RAG corpus) | Freddie Mac data (stretch goal); FHA/VA, jumbo and adjustable-rate loans; loan-level matching between HMDA and Fannie Mae (no shared ID); FHFA, BLS and FRED as model inputs (tested, not used) |
| **ETL pipelines** | Batch ingestion via API, Spark parsing and typing, origination/performance split, default-label generation, HMDA aggregation, Parquet storage, audit checks | Real-time streaming (source data is released quarterly) |
| **LLM components** | Risk explanations, natural-language-to-SQL analyst agent, retrieval over the Selling Guide, routing, structured outputs | Fine-tuning LLMs; LLM-made credit decisions |
| **Machine learning** | Origination-time default models: logistic regression (primary) and XGBoost (comparison); out-of-time validation; logistic coefficients and SHAP for explanations | Production underwriting use; economic features as model inputs |
| **Cloud infrastructure** | AWS S3, EMR Serverless (Spark), Render (FastAPI), Streamlit Community Cloud, GitHub Actions | Multi-region deployment, autoscaling beyond a demo load |
| **Guardrails and logging** | Input moderation, SQL restrictions, Pydantic schemas, grounding checks, protected-attribute exclusion, structured logs and token/cost logging | Formal model risk management certification |
| **Evaluation** | Model metrics, LLM golden sets and rubric grading, unit and integration tests, CI | Third-party audits |

### 3.2 Stakeholders and end users

| Stakeholder | How they use LoanSight | Benefit |
|---|---|---|
| **Credit risk analysts** (lenders, servicers, investors) | Explore portfolio risk, investigate high-risk segments, ask ad-hoc questions | Faster analysis without writing SQL; consistent, explainable risk scores |
| **Housing finance agencies** | Compare origination profiles with what-if scoring (e.g., high-LTV first-time buyer products) | Understand the risk trade-offs of affordability programs; scores use origination-time information only |
| **Loss mitigation and servicing teams** | Review a watchlist of origination profiles flagged for elevated risk | A structured way to prioritize human review, not a substitute for borrower-level monitoring |
| **Regulators and researchers** | Explore default trends by vintage, state and metro | Transparent, reproducible analysis on public data |

---

## 4. Problem statement

### 4.1 Current challenges

- **Fragmented data:** loan performance and lending activity come from separate agencies' systems, formats and release schedules.
- **Big-data bottlenecks:** a single acquisition quarter has about 28 million loan-month rows, and the full history needs distributed processing or careful sampling.
- **Manual workflows:** analysts hand-build extracts and reports for each question.
- **Black-box risk scores:** model outputs are rarely explained in terms non-technical stakeholders can act on.
- **Little intelligent automation:** nothing flags elevated-risk loans for review without someone building a report first.

### 4.2 Opportunities

- **Scalable pipelines:** a Spark-based pipeline processes each quarter in parallel and adds new releases as they are published.
- **LLM-assisted analysis:** analysts ask questions in plain English, and the agent writes and runs validated read-only SQL.
- **Explainable risk:** each score comes with its main drivers and a plain-English explanation grounded in underwriting guidance.
- **Automated decision support:** the platform flags elevated-risk origination profiles for human review.
- **On-demand scoring:** data is refreshed in batch each quarter; scores and agent answers are produced on demand.

---

## 5. Methodology

### 5.1 Data sources

| # | Source | Access | Content | Expected volume |
|---|---|---|---|---|
| 1 | **Fannie Mae Single-Family Loan Performance Data** (primary dataset) | Developer Portal API (`/v1/sf-loan-performance-data/years/{year}/quarters/{quarter}`), OAuth client credentials, returns signed S3 links | Loan-level origination attributes and monthly performance, 114 fields per row in the 2020 Q1 file | About 8.5 GiB uncompressed per 2020 quarter (658 MB compressed); 2019–2021 total to be measured. 28.3 million loan-month rows in 2020 Q1 alone |
| 2 | **HMDA** (FFIEC Data Browser) | Aggregations endpoint, no key required | Home-purchase applications and decisions, aggregated to metro × year | Aggregated outputs, small; the underlying HMDA files are tens of GB per year |
| 3 | **Fannie Mae Selling Guide and data glossary** (RAG corpus) | Public PDFs and HTML | Underwriting guidance and file layout documentation | Hundreds of pages, thousands of chunks |

**Why this is big data**

- **Volume:** the 2019–2021 Fannie Mae files contain tens of millions of loan-month rows and tens of GiB uncompressed. Processing and analysis of the full quarterly files need distributed compute.
- **Variety:** fixed-layout delimited files, JSON API responses, aggregated HMDA tables and unstructured regulatory text.
- **Velocity:** Fannie Mae publishes new quarters on its own schedule and HMDA publishes annually, so loads run incrementally as new data appears.
- **Veracity:** coded values, blanks, forbearance-period distortions and geographic code changes between years all require cleaning and auditing.

### 5.2 Technology stack

| Layer | Choice | Justification |
|---|---|---|
| **Cloud** | AWS | Fannie Mae delivers files from S3 links, so landing data in S3 is natural. EMR Serverless runs Spark on AWS. Render hosts the API and Streamlit Community Cloud hosts the front end. |
| **Storage** | Amazon S3: bronze (raw), silver and gold (Parquet, partitioned by acquisition year and quarter) | Durable, low-cost object storage. Partitioned Parquet keeps scans efficient. |
| **Compute** | Undecided between Apache Spark on EMR Serverless and DuckDB for the quarterly transformation; DuckDB is used for prototyping and the read-only SQL path either way | Spark parses and transforms the quarterly files in parallel and fits the rubric's "parallel big-data transformation" requirement. DuckDB can process the same files on one machine and avoids cluster setup. The choice depends on the instructor's guidance and on measured full-quarter processing time. |
| **Data orchestration** | Apache Airflow, run in Docker locally | Schedules quarterly and annual ingestion, manages dependencies, and retries failed tasks. |
| **Machine learning** | Logistic regression (primary), XGBoost (comparison), scikit-learn, SHAP, MLflow | Logistic regression matched XGBoost out of time on the conditional label and beat it on the unconditional label, and its coefficients give the Risk Explainer a simple, direct basis for explanations. XGBoost and SHAP provide the comparison. |
| **LLM provider** | Anthropic Claude (larger model for explanations and SQL planning; smaller model for routing and validation) | Strong tool use and structured output. Smaller model for cheap steps. |
| **Agent orchestration** | LangGraph | Explicit state graph with conditional routing, retries and human-in-the-loop interrupts. |
| **Tool access** | MCP server with read-only DuckDB over the gold Parquet tables | A standard interface so agents query data through a controlled, auditable tool rather than raw file access. |
| **Vector store** | Chroma | Simple to run locally and in the container. Alternatives to be evaluated if needed. |
| **API** | FastAPI in a Docker container on Render | Typed endpoints with Pydantic, async support, auto-generated OpenAPI docs. |
| **CI/CD** | GitHub Actions | Lint, unit tests, integration tests on sample data, Docker builds on every pull request. |
| **Front end** | Streamlit, hosted on Streamlit Community Cloud | Fast to build data apps with charts, forms and chat in Python. |
| **Secrets and logging** | Host environment variables and GitHub Actions secrets; LangSmith | API credentials kept out of code; Render's service logs; LLM trace and token logging. |

### 5.3 Architecture

#### System architecture

```mermaid
flowchart LR
    subgraph Sources
        FNMA["Fannie Mae API<br/>Loan Performance"]
        HMDA["FFIEC HMDA<br/>Data Browser"]
        DOCS["Selling Guide<br/>& glossary"]
    end

    AF["Apache Airflow"]

    subgraph Lake["AWS S3 (Parquet)"]
        BR["Bronze<br/>raw files"]
        SL["Silver<br/>typed, sampled"]
        GD["Gold<br/>loan_features, scores"]
    end

    SP["Spark on<br/>EMR Serverless"]
    ML["Logistic + XGBoost<br/>training job"]
    EMB["Embedding job"]

    subgraph AI["Agent layer (LangGraph)"]
        RT["Router"]
        RE["Risk Explainer"]
        PA["Portfolio Analyst"]
        GR["Guardrails"]
        MCP["MCP server<br/>read-only DuckDB"]
        VS["Vector store"]
    end

    subgraph Serving
        API["FastAPI<br/>Render"]
        UI["Streamlit app"]
        HITL["Human review<br/>queue"]
    end

    FNMA & HMDA --> AF
    AF --> BR --> SP --> SL --> SP --> GD
    GD --> ML --> MR[("Model artifacts<br/>S3 / MLflow")]
    DOCS --> EMB --> VS
    UI <--> API
    API --> MR
    API <--> RT
    RT --> RE & PA
    RE --> VS
    PA --> MCP --> GD
    RE & PA --> GR --> API
    API --> HITL
```

#### Data flow diagram

```mermaid
flowchart TD
    A["Fannie Mae API<br/>request signed link per quarter"] --> B["Download zip to S3 bronze<br/>+ checksum, size, row count"]
    B --> C["Spark: parse pipe-delimited file<br/>apply 114-field layout, cast types"]
    C --> D["Split: origination<br/>1 row per loan"]
    C --> E["Split: performance<br/>1 row per loan-month"]
    E --> F["Default label<br/>90+ DPD or default zero-balance code<br/>within 36 months, excluding forbearance"]
    D & F --> G["Gold: loan_features<br/>1 row per loan (20% sample by loan ID)"]
    H["HMDA API"] --> I["Aggregate to metro × year<br/>hmda_context (context only)"]
    G --> J["Train / validate models<br/>out-of-time split"]
    J --> K["Score loans<br/>loan_scores"]
    K --> L["Watchlist candidates<br/>score above threshold"]
    L --> M{"Human review"}
    M -->|approve| N["Confirmed watchlist"]
    M -->|reject| O["Dismissed + reason logged"]
    G & K & I --> P["Portfolio Analyst agent<br/>read-only SQL"]
    K --> Q["Risk Explainer agent<br/>coefficients / SHAP + retrieved guidance"]
    P & Q --> R["Streamlit app"]
```

#### Components

1. **Data ingestion.** Airflow DAGs request the Fannie Mae link for each acquisition quarter (OAuth client-credentials token, `x-public-access-token` header), download the file to S3 bronze immediately, and record file size, checksum and row count. A separate DAG pulls HMDA aggregates. Credentials come from environment variables and GitHub Actions secrets.
2. **Cleaning and preprocessing.** Spark applies the 114-field layout, converts blanks to NULL, casts numerics and `MMYYYY` dates, decodes categorical codes, and treats MSA `00000` as non-metro. The 20% loan-level sample is applied by `hash(loan_id) % 5 = 0`, which keeps each loan's full history.
3. **Parallel transformation.** The team is choosing between Spark on EMR Serverless and DuckDB for this step. Either engine splits each quarter into origination and performance tables, builds the loan-level default label, and writes Parquet partitioned by acquisition year and quarter.
4. **Embedding and vector pipeline.** The Selling Guide and glossary are chunked, embedded in batch, and stored with metadata (document, section, page) for citations. Re-embedding runs only when a document changes (hash check).
5. **LLM workflows.** A LangGraph router sends requests to the **Risk Explainer agent** (score, drivers and retrieved guidance → structured explanation) or the **Portfolio Analyst agent** (question → SQL plan → validated read-only query → result → narrative using only numbers returned by the query).
6. **Guardrail and moderation layers.** Input checks before the router; SQL validation before the MCP tool; Pydantic validation and grounding checks before any response is returned (details in 5.6).
7. **HITL decision points.** Analysts approve or reject watchlist additions; expensive or unusual queries require confirmation; low-confidence agent answers are labeled for review.
8. **REST API endpoints**

| Method | Endpoint | Purpose |
|---|---|---|
| `POST` | `/score` | Score an origination profile; returns probability and top drivers |
| `POST` | `/explain` | Risk Explainer agent: plain-English explanation with citations |
| `POST` | `/ask` | Portfolio Analyst agent: question → answer, SQL used and data |
| `GET` | `/portfolio/summary` | Default rates and risk distribution by vintage, state and metro |
| `GET` | `/watchlist` | Loans pending review and confirmed |
| `POST` | `/watchlist/{loan_id}/review` | Human approval or rejection with reason |
| `GET` | `/health` | Service and dependency health |

9. **Front-end application (Streamlit).**
   - **What-if scorer:** enter credit score, LTV, DTI, rate, purpose and state or metro → risk score, drivers and explanation
   - **Portfolio dashboard:** default rates by vintage, state and metro, with HMDA denial rates shown as context
   - **Watchlist:** elevated-risk origination profiles awaiting human review, with approve and reject actions
   - **Ask LoanSight:** chat with the Portfolio Analyst agent, showing the SQL and data behind each answer

### 5.4 Data processing and transformation

**Batch, not stream.** Fannie Mae publishes quarterly and HMDA annually. Airflow loads each new quarter once and rebuilds only that quarter's partitions when rerun.

**Formats and storage**

| Layer | Format | Key tables |
|---|---|---|
| **Bronze** (S3) | Original zip and CSV, as downloaded | `fannie/raw/{year}{quarter}.zip`, `hmda/raw/{year}.csv` |
| **Silver** (S3 Parquet, partitioned by acquisition year and quarter) | Typed, cleaned, decoded, sampled | `fannie_origination` (1 row per loan), `fannie_performance` (1 row per loan-month), `hmda_clean` |
| **Gold** (S3 Parquet) | Analysis-ready | `loan_features` (1 row per loan: features and label), `hmda_context` (metro × year), `loan_scores`, `watchlist` |

Every quarter has a manifest recording its file name, size, checksum, row count and the DuckDB version used for the sampling hash.

**Core gold schema: `loan_features`**

| Group | Columns |
|---|---|
| Keys | `loan_id`, `acquisition_quarter`, `origination_date`, `msa`, `property_state` |
| Borrower and loan | `credit_score`, `orig_ltv`, `dti`, `orig_interest_rate`, `orig_upb`, `orig_loan_term`, `loan_purpose`, `occupancy_status`, `property_type`, `num_units`, `first_time_homebuyer`, `channel`, `mi_pct`, `amortization_type`, `prepayment_penalty`, `special_eligibility_program` |
| Context only (not model inputs) | `hmda_denial_rate` (metro × year, prior calendar year) |
| Label | `default_flag`, `months_to_default`, `outcome` (performing, prepaid, default, non-default exit) |

**Default label.** Loan age is months since first payment date (field 15) plus one, which matches field 16 on every row that populates it.

- **Default (primary):** within 36 months of first payment, the loan is 90 or more days delinquent (field 40 ≥ 3) in a month not under forbearance (field 102 ≠ F), **or** ends with a default zero-balance code (02, 03, 09, 15).
- **Non-default exits:** codes 06 (repurchase) and 16 (reperforming note sale). Code 96 is censoring.
- **Primary population (conditional):** defaults, plus loans that reach 36 months without prepaying or exiting for a non-default reason.
- **Sensitivity (unconditional):** all loans, with prepaid loans counted as non-defaults.
- **Cure-then-prepay:** loans that were 90+ days delinquent and later prepaid count as defaults under the primary label. In 2020 Q1, that is 28% of defaults, so a strict credit-event definition is reported as a sensitivity check.

**Processing strategy**

1. Parse and type each quarter independently, in parallel across quarters.
2. Split origination from performance so static fields are not repeated across billions of monthly rows.
3. Collapse performance to the label **before** joining, so the gold table stays at one row per loan.
4. Join HMDA context on metro and origination year, with year-specific division lists and a state fallback for non-metro loans.

**Feature engineering.** Credit score bands; LTV and DTI buckets; the rate spread over the market rate at origination (loan rate minus the Freddie Mac 30-year rate, measured at origination). Interaction features are tested only if they improve out-of-time performance. Protected attributes are not available in the GSE data, and HMDA demographic fields are never requested or used.

**Model training.** Logistic regression (primary) and XGBoost (comparison), both trained on 2019 vintages and tested out of time on 2020–2021. Class weighting handles the rare default class. The conditional label is primary; the unconditional label is reported alongside it as a sensitivity analysis.

**Embedding generation.** The batch job chunks the RAG corpus, embeds it, and writes vectors with metadata. Embeddings are cached by content hash, so unchanged documents are never re-embedded.

### 5.5 LLM integration strategy

**Agentic workflow (LangGraph)**

```mermaid
flowchart LR
    U["User request"] --> G1["Input guardrail"]
    G1 --> R{"Router<br/>(small model)"}
    R -->|"score / why"| E["Risk Explainer"]
    R -->|"data question"| P["Portfolio Analyst"]
    R -->|"out of scope"| X["Polite refusal"]
    E --> T1["Tool: get_score + drivers"]
    E --> T2["Tool: retrieve_guidance (RAG)"]
    P --> T3["Tool: plan_sql"]
    T3 --> V["SQL validator"]
    V -->|"valid"| T4["Tool: run_sql via MCP"]
    V -->|"invalid, retry ≤ 2"| T3
    T1 & T2 & T4 --> G2["Output guardrail<br/>schema + grounding"]
    G2 --> O["Response"]
    G2 -->|"low confidence"| H["Flag for human review"]
```

**Prompt design**
- System prompts define each agent's role, allowed tools and rules: use only numbers returned by tools, cite retrieved guidance, never infer borrower demographics, and never present a score as a credit decision.
- The Portfolio Analyst prompt includes the gold schema (table and column descriptions) and a few question → SQL examples.
- All agent outputs use Pydantic models, for example `RiskExplanation{summary, top_drivers[], cited_sources[], confidence}`.
- Static prompt parts (instructions, schema, examples) come first so they can be cached.

**Retrieval-augmented generation.** The Risk Explainer retrieves the most relevant Selling Guide passages for a loan's main drivers (for example, maximum DTI or mortgage insurance requirements above 80% LTV) and explains the score in that context, with citations.

**API usage pattern**
- Router and validators use a small, fast model; explanations and SQL planning use a larger model.
- Tool calls run in parallel where they are independent.
- Timeouts on every LLM and tool call, with retries and exponential backoff.
- Every call logs model, tokens, latency and cost to an `llm_calls` table.

### 5.6 Guardrails and fallbacks

| Layer | Mechanism |
|---|---|
| **Input moderation** | Length limits; prompt-injection pattern detection; topic filter (mortgage and portfolio questions only); requests to infer or use race, ethnicity, sex or other protected characteristics are refused |
| **Output validation and schema enforcement** | Pydantic models for every agent output and API response; invalid outputs are retried once with the validation error, then fall back |
| **SQL safety** | SQL parsed with `sqlglot`: only `SELECT`, approved tables only, mandatory `LIMIT`, query cost estimate; the DuckDB connection is opened read-only on the gold tables |
| **Hallucination detection** | Grounding check: every number in a narrative must appear in the tool results; explanations must cite retrieved sources; unsupported claims fail validation |
| **Toxicity and tone** | Lightweight moderation check on outputs; neutral language required for anything describing borrowers |
| **Fair-lending safeguard** | Protected attributes are excluded from features; HMDA demographic fields are not requested; HMDA denial rates are labeled as metro-level context, which may reflect local composition |
| **Human approval required** | (1) adding loans to the watchlist; (2) queries estimated above a cost or row threshold; (3) answers the grader model marks low-confidence |
| **Fallbacks** | LLM timeout or error → retry with backoff → smaller model → if still failing, return the model score and driver table without narrative, with a clear message. SQL failure → retry → return the generated SQL for manual review. Vector store unavailable → explanation without citations, labeled as such. Pipeline task failure → Airflow retries, then alerts; the app keeps serving the last successful data |

### 5.7 Evaluation and testing

**Model evaluation**
- **Out-of-time test:** train on 2019 vintages; test on 2020–2021. 2020 and 2021 are also reported separately because the period is atypical (forbearance and the refinance wave).
- **Metrics:** ROC-AUC, PR-AUC, recall and precision at the top risk decile, Brier score and calibration curve. The base rate is reported alongside every recall figure, since a random ranking captures about 10% of defaults in the top decile.
- **Baselines:** logistic regression (primary model) and XGBoost (comparison).

**LLM evaluation framework**
- **Golden set for the Portfolio Analyst:** about 50 questions with answers computed directly in SQL; measure execution accuracy and answer correctness.
- **Rubric grading for the Risk Explainer:** faithfulness to the model drivers, correct citation use, clarity, and no prohibited content; scored 1–5 by an LLM judge, with about 20% human spot-checks to calibrate the judge.
- **Guardrail red-team set:** prompt-injection attempts, requests for demographic inference, and attempts to run non-SELECT SQL. The blocked count is reported with the set size.
- The golden set runs in CI on any prompt or agent change.

**Testing**
- **Unit tests (pytest):** schema parsing, type casting, label logic (including forbearance and prepayment edge cases), HMDA aggregation, SQL validator, Pydantic models, and LLM wrappers with mocked responses.
- **Integration tests:** end-to-end pipeline on a small committed sample in the Fannie layout; API tests for every endpoint; agent flows with recorded LLM responses.
- **Data quality tests:** row-count reconciliation, uniqueness, null thresholds and value ranges at each layer.

**CI pipeline (GitHub Actions).** On every pull request: lint (ruff), unit tests, integration tests on sample data, Docker build. On merge to main: build and push images, deploy.

**Metrics tracked:** model metrics; agent answer accuracy; API latency (p50 and p95); pipeline throughput (rows per minute per quarter); tokens and cost per request.

### 5.8 Proof of concept (data prototyping)

Notebooks: [`notebooks/`](../notebooks/README.md) (ingestion and sampling, schema and data quality, default label, context sources, models and decision rule, EDA). Original scripts and saved outputs: [`data-prototyping/`](../data-prototyping/README.md).

**Completed**

1. **API access.** Registered a Fannie Mae Developer Portal application, obtained OAuth client credentials, and confirmed the token flow. Requests carry the `x-public-access-token` header.
2. **Downloads.** The API returns signed S3 links that expire after about an hour, so each download requests its link immediately before fetching. Files come from the 2026 Q3 release.
3. **Schema mapping.** Mapped positions 1–110 of the November 2026 glossary (118 positions) to typed snake_case columns. Positions 111 to 114 are not used: position 111 is populated in about 6% of 2020 Q1 rows and 112–114 are empty.
4. **Sample.** Drew a 20% sample of loans per quarter for 2019 through 2021 using `hash(loan_id) % 5 = 0` in DuckDB. Measured sample share is 19.92% to 20.03% per quarter, and no loan appears in two quarters.
5. **Label verification.** Built the default label and checked it against the file layout.
6. **Economic and HMDA joins.** Joined FRED, FHFA, BLS and HMDA to 2020 Q1 loans and measured coverage for each source (below).
7. **Single-quarter pilot and out-of-time test.** Ran the models under the decision rule (below).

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

Out-of-range values (credit score 300–850, LTV 1–200, DTI 0–65): none in the 2019–2021 sample ([notebook 02](../notebooks/02_schema_and_data_quality.ipynb)).

**Discrepancy found.** The glossary says field 102 (borrower assistance plan) is populated from April 2020, but the 2020 Q1 file has values in January through March 2020. The label excludes forbearance from field 102 in all months, so this affects only the early months of 2020.

**Sample by vintage**

| Year | Full loans | Sampled loans |
|---|---|---|
| 2019 | 2,112,934 | 422,380 |
| 2020 | 4,817,647 | 963,891 |
| 2021 | 4,782,092 | 954,624 |
| **Total** | **11,712,673** | **2,340,895** |

The 20% sample reproduces the full-file 2020 Q1 default rate (2.00% versus 2.01%). Volume more than doubled from 2019 to 2020, which reflects the refinance wave.

**Default rates by vintage (sample)**

| Vintage | Conditional rate | Unconditional rate | Share in conditional population |
|---|---|---|---|
| 2019 Q1 | 9.24% | 2.67% | 28.9% |
| 2019 Q2 | 7.77% | 2.40% | 30.8% |
| 2019 Q3 | 5.74% | 2.14% | 37.3% |
| 2019 Q4 | 4.85% | 2.12% | 43.7% |
| 2020 Q1 | 4.35% | 2.00% | 45.9% |
| 2020 Q2 | 1.56% | 0.96% | 61.7% |
| 2020 Q3 | 0.90% | 0.67% | 74.2% |
| 2020 Q4 | 0.76% | 0.62% | 81.6% |
| 2021 Q1 | 0.83% | 0.71% | 85.1% |
| 2021 Q2 | 0.99% | 0.85% | 85.8% |
| 2021 Q3 | 1.34% | 1.17% | 87.6% |
| 2021 Q4 | 1.50% | 1.32% | 88.5% |

The high conditional rates for 2019 mostly reflect survivor selection: many 2019 borrowers refinanced in 2020–2021, leaving a riskier population behind. The drop from 2020 Q2 onward also appears in the unconditional rates, so it is real. Rates rise through 2021, consistent with those loans' windows covering the 2022–2024 rate increases.

**2020 Q1 label rates (full file)**
- Unconditional: 2.01% (13,763 of 683,742)
- Conditional: 4.39% (13,763 of 313,538)
- Prepaid within 36 months: 55% of loans
- Strict credit-event definition (excluding cure-then-prepay): 1.45% unconditional, 3.19% conditional
- 60-month window: 2.42% unconditional

**Context coverage, 2020 Q1**

| Source | Measured coverage | Use |
|---|---|---|
| FRED 30-year rate | 100% of loans matched (monthly means) | Tested in pilot; not a model input |
| FHFA house price index | 39.5% 100-metro, 30.5% parent metro, 30.0% state; 0.16% missing | Tested in pilot; not a model input |
| BLS unemployment | 90.8% metro, 9.2% state; 0.02% missing | Tested in pilot; not a model input |
| HMDA denial rate | 66.0% parent metro, 24.8% division, 8.6% state; 0.6% null (2018 originations without a prior year) | Context only, shown in app |

**Single-quarter pilot (2020 Q1, random 70/30 split)**

| Model | AUC |
|---|---|
| Logistic regression, origination features | 0.7657 |
| XGBoost, origination features (Model A) | 0.7667 |
| XGBoost, origination + economic features (Model B) | 0.7718 |

Model B beat Model A by +0.0051 on one seed and +0.0029 to +0.0043 on three others, which did not clear the decision rule. In an ablation, HMDA added +0.0036 and FHFA house prices +0.0027, which overlapped; unemployment and FRED each added about +0.0009. One quarter cannot separate economic effects from time effects, so this is a pilot.

**Out-of-time test (train 2019, test 2020–2021)**

| | Conditional label (primary) | Unconditional label (sensitivity) |
|---|---|---|
| Training set | 155,390 loans, 6.17% default | 422,380 loans, 2.27% default |
| Test set | 1,494,034 loans, 1.22% default | 1,918,515 loans, 0.95% default |
| Logistic regression AUC | **0.7769** (2020: 0.7908; 2021: 0.7646) | **0.7950** (2020: 0.7873; 2021: 0.8020) |
| XGBoost, origination (Model A) AUC | 0.7750 (2020: 0.7926; 2021: 0.7589) | 0.7770 (2020: 0.7744; 2021: 0.7793) |
| XGBoost, with economic features (Model B) AUC | 0.7671 (2020: 0.7715; 2021: 0.7629) | 0.7766 (2020: 0.7691; 2021: 0.7833) |
| Model B minus Model A, three seeds | −0.0079 to −0.0099 | −0.0005 to +0.0019 |
| Bootstrap interval for B minus A | [−0.0091, −0.0067] | [−0.0019, +0.0009] |
| Decision under the rule | Do not keep economic features | Do not keep economic features |

**Decision rule (set before testing).** Keep economic features only if Model B beats Model A by at least 0.005 AUC on every seed, with a bootstrap interval above zero.

**Interpretation**
1. Economic features did not improve out-of-time prediction. Under the primary label they reduced AUC, mostly in 2020, when unemployment at origination was well above anything in the 2019 training data and the trees could not extrapolate. By 2021 that penalty disappeared.
2. Logistic regression matched or beat XGBoost out of time. In the saved runs it led by 0.002 on the conditional label and 0.018 on the unconditional label. A re-run with a newer XGBoost version reproduced the logistic results exactly but put XGBoost Model A ahead by 0.0005 on the conditional label ([notebook 05](../notebooks/05_models_and_decision_rule.ipynb)), so the two models are effectively tied there. Logistic regression leads clearly only on the unconditional label. XGBoost was not tuned.
3. The origination signal holds: out-of-time AUC of 0.777 to 0.795 is in line with the pilot.
4. The proposal's AUC target of 0.78 is met under the unconditional label (0.795) and narrowly missed under the primary conditional label (0.777).
5. Brier and log loss reflect the base-rate gap between training and test, so predicted probabilities need recalibration before they are presented as probabilities.

**Top drivers (SHAP, Model B).** Credit score, interest rate, DTI, UPB and LTV lead in both runs. Unemployment ranks sixth in the conditional run.

**Preliminary EDA ([notebook 06](../notebooks/06_eda.ipynb)).** Distributions of credit score, LTV and DTI; loans by state; delinquency by month since origination; the 2020 forbearance spike; and payoff rates during the 2020–2021 refinance wave.

**Lessons learned so far**
- The API returns signed S3 links, not records, so ingestion is a two-step request-then-download pattern. Links expire quickly.
- The files have no header row, and the layout has changed between releases, so layout versioning is required.
- The conditional label is more sensitive to the choice of population, so both labels are reported.
- Economic indicators added little out of time. The team should not claim them as model drivers.

---

## 6. Project plan and timeline

### 6.1 Milestones

| Milestone | Focus | Owner |
|---|---|---|
| **M1** | Data ingestion: Fannie Mae API DAG, HMDA DAG; bronze layer in S3; manifests and checksums | Julio |
| **M2** | Big-data pipeline: Spark parsing, silver and gold Parquet, default labels, sampling, audit checks | Julio |
| **M3** | Model training and evaluation (logistic and XGBoost, out-of-time); LLM integration, agents, RAG and guardrails | Kahan |
| **M4** | Backend APIs (FastAPI), MCP server, model serving | Kahan / Dany |
| **M5** | Front end and application (Streamlit) | Dany |
| **M6** | Cloud deployment: Render (API), Streamlit Community Cloud, EMR Serverless, S3, secrets | Dany / Julio |
| **M7** | Testing and evaluation: unit and integration tests, CI, golden sets, red-team tests | All |
| **M8** | Final polish: Codelab, video, README, token and cost report | All |

### 6.2 Timeline

| Task | Dec 4 | Dec 5–7 | Dec 8–10 | Dec 11–13 | Dec 14–16 | Dec 17–18 |
|---|:-:|:-:|:-:|:-:|:-:|:-:|
| Proposal (due 4:00 p.m. today) | ██ | | | | | |
| M1 Data ingestion | | ██ | | | | |
| M2 Big-data pipeline | | ██ | ██ | | | |
| M3 Model + LLM/agents + guardrails | | ██ | ██ | ██ | | |
| M4 Backend APIs + MCP | | | ██ | ██ | | |
| M5 Front end | | | | ██ | ██ | |
| M6 Cloud deployment | | | | ██ | ██ | |
| M7 Testing and evaluation | | | ██ | ██ | ██ | |
| M8 Final polish and delivery | | | | | ██ | ██ |

Work is tracked in GitHub Projects: _[link / screenshot]_.

---

## 7. Team roles and responsibilities

| Member | Role | Responsibilities |
|---|---|---|
| **Julio Sepulveda** | Data engineering lead | Airflow DAGs, API ingestion, Spark transformations, S3 layer design, data quality and audit checks, HMDA aggregation |
| **Kahan** | ML & LLM/agent engineer | Model training and evaluation, SHAP and coefficient explanations, LangGraph agents, RAG pipeline, prompts, guardrails, LLM evaluation |
| **Dany** | Cloud, application & QA lead | Render and Streamlit deployment, containerization, FastAPI, Streamlit app, CI/CD, test suite, documentation, Codelab and video |

All members review each other's pull requests and contribute to testing and documentation.

---

## 8. Risks and mitigation

### 8.1 Potential risks

| Risk | Impact |
|---|---|
| **Data volume** exceeds time or budget (download, storage, compute) | Pipeline delays, cloud cost overruns |
| **Forbearance** distorts delinquency in 2020–2021 vintages | Mislabeled defaults, misleading model |
| **Label sensitivity** to population and definition | Conclusions that depend on one definition |
| **Class imbalance** (defaults are low single-digit percentages) | Model that predicts "no default" for everything |
| **Schema drift** between Fannie Mae releases | Parsing failures or shifted columns |
| **Signed links expire** or the API has outages or rate limits | Failed or partial downloads |
| **Out-of-time shift** (2020–2021 differs from 2019) | Lower accuracy on new vintages |
| **LLM hallucination** (invented numbers or rules) | Wrong answers presented as fact |
| **Unsafe SQL** or expensive queries generated by the agent | Data exposure or high compute cost |
| **LLM API costs** | Budget overrun |
| **Tight timeline** (two weeks) | Incomplete features |
| **Fair-lending misuse** of risk scores | Ethical and regulatory concerns |
| **Credential exposure** | Unauthorized API use |

### 8.2 Mitigation strategies

| Risk | Mitigation |
|---|---|
| Data volume | Process quarter by quarter; 20% loan sample; Parquet with partitioning; EMR Serverless scales only while jobs run; DuckDB for local development |
| Forbearance | Exclude forbearance-period delinquency from labels; report 2020–2021 separately as a stress test |
| Label sensitivity | Report primary and sensitivity labels side by side; strict credit-event definition as a check |
| Class imbalance | Class weights, PR-AUC and top-decile recall reported with the base rate, calibration checks |
| Schema drift | Field-count check against the layout on every load; versioned layouts; pipeline fails loudly on mismatch |
| Expiring links and outages | Request the link immediately before download; resumable downloads; Airflow retries with backoff; idempotent loads |
| Out-of-time shift | Report 2020 and 2021 separately; economic features tested out of time before any claim |
| Hallucination | Grounding checks, tool-only numbers, citations, LLM-judge evaluation, human review for low confidence |
| Unsafe SQL | SELECT-only validator, table allowlist, mandatory LIMIT, read-only connection, cost threshold with human approval |
| LLM costs | Small model for routing and validation, prompt caching, response caching, batching, per-request token budget |
| Timeline | Vertical slice first (one vintage end to end); stretch goals (Freddie Mac) only if time allows |
| Fair-lending | No protected attributes as features; demographic inference refused by guardrails; scores labeled as analytics, not credit decisions |
| Credentials | Environment variables and `.env` excluded from Git; rotate credentials; no secrets in logs |

---

## 9. Expected outcomes and metrics

### 9.1 KPIs

| Area | KPI | Target |
|---|---|---|
| Model | Out-of-time ROC-AUC, primary (conditional) label | ≥ 0.78 (measured 0.777 with logistic regression) |
| Model | Out-of-time ROC-AUC, sensitivity (unconditional) label | ≥ 0.78 (measured 0.795) |
| Model | Top-decile recall, reported with the base rate | Reported against the base rate and a random baseline of about 10% of defaults; numeric target set after recalibration |
| Model | Calibration (Brier score) | Numeric threshold set after recalibration; compared with the logistic baseline |
| Pipeline | Throughput: one acquisition quarter, raw to gold | Measured and reported; target to be set after the first full run |
| Pipeline | Audit checks passing per load | 100% |
| Agent | Portfolio Analyst execution accuracy (golden set) | ≥ 85% |
| Agent | Risk Explainer faithfulness (rubric) | ≥ 4.0 / 5 average; 0 ungrounded numbers |
| Guardrails | Red-team attacks blocked | Reported as blocked / set size |
| API | `/score` p95 latency | < 1 second |
| API | `/ask` and `/explain` p95 latency | < 10 seconds |
| Cost | Average LLM cost per agent request | < $0.02 |
| Cost | Token reduction from caching vs. uncached baseline | ≥ 40% |

### 9.2 Expected benefits

- **Unified view:** Fannie Mae performance and HMDA lending context in one queryable pipeline.
- **Explainable risk:** every score comes with its drivers and a plain-English explanation grounded in underwriting guidance.
- **Faster analysis:** questions that take an analyst hours of SQL and spreadsheets answered in seconds, with the SQL shown.
- **Honest modeling:** the project shows which candidate signals help and which do not, under a pre-set rule.
- **Reusable architecture:** the ingestion, lake, model and agent pattern applies to other credit datasets.

---

## 10. Token and cost report

**Measurement**
- A LangGraph callback logs every LLM call to `llm_calls` (timestamp, agent, model, input tokens, cached tokens, output tokens, latency, estimated cost, request ID). LangSmith traces runs for debugging.
- The final report includes total tokens by agent and model, cost per request type, cache hit rate, and cost per 1,000 requests.
- AWS costs (S3, EMR Serverless) are tracked with Cost Explorer tags; Render usage is tracked in its dashboard.

**Cost drivers**
- Portfolio Analyst SQL planning (schema context in the prompt) and retries after validation failures
- Risk Explainer retrieved context
- Embedding the RAG corpus (one-time, small)
- Spark compute for the quarterly parsing jobs

**Prompt optimization strategy**
- Concise system prompts; schema descriptions limited to gold tables and relevant columns
- Retrieve only the top-k chunks (k = 3–5) and trim them
- Structured outputs to avoid verbose free text
- Route simple requests to the smaller model

**Caching and batching**
- **Prompt caching** for static prefixes (instructions, schema, few-shot examples)
- **Response caching** for repeated questions and explanations of the same loan and model version
- **Embedding cache** keyed by content hash
- **Batch processing** for offline jobs, such as pre-generating explanations for watchlist loans

---

## 11. Conclusion

Mortgage default risk affects lenders, investors, housing agencies and homeowners, yet the public data needed to understand it is large, complex and difficult to use. LoanSight turns Fannie Mae loan performance data into a documented, auditable pipeline, a model with an honest out-of-time evaluation, and an agent-driven application that analysts can query in plain English. The project's economic-indicator test was pre-registered and returned a clear negative result, and the platform reports it as such. The result is a practical, transparent tool for origination-time risk review, built entirely on public data.

---

## 12. References

**Datasets and APIs**
- Fannie Mae Single-Family Loan Performance Data: https://capitalmarkets.fanniemae.com/credit-risk-transfer/single-family-credit-risk-transfer/fannie-mae-single-family-loan-performance-data
- Fannie Mae Developer Portal (Single-Family Loan Performance API): https://developer.fanniemae.com
- Fannie Mae Single-Family Loan Performance Dataset Glossary and File Layout (November 2026 version)
- Fannie Mae Single-Family Loan Performance Data FAQs: https://capitalmarkets.fanniemae.com/media/8921/display
- FFIEC HMDA Data Browser and API: https://ffiec.cfpb.gov/data-browser/ · https://ffiec.cfpb.gov/documentation/api/data-browser/
- Fannie Mae Selling Guide: https://selling-guide.fanniemae.com
- FHFA House Price Index: https://www.fhfa.gov/data/hpi
  _This product uses FHFA Data but is neither endorsed nor certified by FHFA._
- BLS Local Area Unemployment Statistics and Public Data API: https://www.bls.gov/lau/ · https://www.bls.gov/developers/
- FRED API, MORTGAGE30US series (Freddie Mac survey): https://fred.stlouisfed.org/docs/api/fred/

**Tools and frameworks**
- Apache Airflow: https://airflow.apache.org
- Apache Spark and Amazon EMR Serverless: https://spark.apache.org · https://aws.amazon.com/emr/serverless/
- DuckDB: https://duckdb.org
- scikit-learn: https://scikit-learn.org
- XGBoost: https://xgboost.readthedocs.io
- SHAP: https://shap.readthedocs.io
- MLflow: https://mlflow.org
- LangGraph: https://langchain-ai.github.io/langgraph/
- Model Context Protocol: https://modelcontextprotocol.io
- Anthropic Claude API: https://docs.claude.com
- Chroma: https://docs.trychroma.com
- FastAPI: https://fastapi.tiangolo.com
- Streamlit: https://docs.streamlit.io
- Streamlit Community Cloud: https://share.streamlit.io
- Render (API hosting): https://render.com/docs
- Pydantic: https://docs.pydantic.dev
- sqlglot: https://github.com/tobymao/sqlglot
- GitHub Actions: https://docs.github.com/actions
