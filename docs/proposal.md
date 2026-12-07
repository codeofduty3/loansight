# LoanSight: An Agentic Big-Data Platform for Mortgage Default Risk Intelligence

**DAMG 7245 – Big Data and Intelligent Analytics, Fall 2026 · Final Project Proposal**

| | |
|---|---|
| **Team** | Julio Sepulveda · Kahan · Dany |
| **Proposal due** | Monday, December 7, 2026, 4:00 p.m. ET |
| **Final delivery** | December 18, 2026 |
| **Codelab** | [Codelab source](codelab.md) · claat build in [`docs/codelab/loansight-proposal/`](codelab/loansight-proposal/index.html) (rebuild with `claat export -o docs/codelab docs/codelab.md`; view it over http, e.g. `claat serve`, not as a local file) |
| **Video (≤ 10 min)** | _[link to video]_ |

---

## Team and attestation

| Member | Role | Contribution |
|---|---|---|
| Julio Sepulveda | Data engineering lead | 33% |
| Kahan | LLM & agent engineer | 33% |
| Dany | Cloud, application & ML lead | 34% |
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
- **Structure:** pipe-delimited files with no header row, coded fields, and a layout that has changed between releases. The current glossary (November 2026) defines 118 positions; the 2020 Q1 file contains 114 fields per row. The values themselves are clean (Section 5.8); the work is in turning monthly rows into something an analyst can use.
- **Outcome definitions:** a loan's default outcome is only known after its payment history plays out, and many loans prepay first. Labels must handle this carefully.
- **Accessibility:** risk analysts who are not data engineers cannot easily ask questions of the data or understand why a loan was flagged.

### 2.2 Objective

LoanSight is a pipeline that takes in each new Fannie Mae loan performance release and **flags active loans that are likely to default in the next 12 months**, so analysts can review them. Fannie Mae publishes a release every quarter; with each one, LoanSight scores every loan that is still active. **Default** means 90 or more days behind on payments outside an approved forbearance (a temporary pause in payments), or a loan that ends in foreclosure, a short sale or a similar loss.

Each release produces two lists:

- **Payment-trouble list:** loans that are 30 or more days late, were late in the last 12 months, or were recently in forbearance. Simple yes/no rules on recent payments pick these loans, and they are ordered by severity (60+ days late first) for analyst review.
- **Hidden-risk list:** a short list of loans whose payment records are clean, so no payment rule can flag them. A logistic regression model ranks them on their loan details, such as credit score, debt-to-income (DTI) and loan-to-value (LTV) ratios, and the top-ranked loans go on a light-touch watch list.

Our prototype supports this split for one test year (Section 5.8), and an earlier test gave the opposite answer, so the design is **provisional**. The first modeling task checks it on every quarterly release from March 2022 to June 2025 (the **14-release check**, Section 5.7), and we keep it only if it holds there.

The model is **retrained every quarter on recent releases**, and every active loan gets a probability of default. Analysts can **replay** past releases from March 2022 to June 2025 and see what happened to flagged loans, and use June 2026 as the live view.

Analysts work from an agent-driven application where they review both lists, see why each loan was flagged, and ask questions in plain English. HMDA data is used for one job: checking whether the lists flag some communities more than others (Section 5.7).

| Required component | How LoanSight delivers it |
|---|---|
| **Data engineering** | Airflow-orchestrated ingestion from the Fannie Mae API and HMDA; Spark transformation from raw files to bronze, silver and gold Parquet layers on S3; for each quarterly release, a table with one row per active loan, built only from data available at that release; data-quality checks at every layer that stop the pipeline on failure |
| **Agentic components** | LangGraph multi-agent system: a router, a **Risk Explainer agent** (explains why a loan was flagged, from the rule and payment history or from the model's drivers, with retrieval over the Fannie Mae Selling and Servicing Guides) and a **Portfolio Analyst agent** (answers questions through read-only SQL over the gold tables via an MCP server) |
| **Deployed cloud-native architecture** | AWS S3 and EMR Serverless for data; FastAPI API in a Docker container on Render; Streamlit front end on Streamlit Community Cloud; CI/CD via GitHub Actions |
| **User-facing application** | Streamlit app with both lists and human review, a loan detail view (score history, payment history, reasons), a portfolio dashboard, a fairness view, and an agent chat |

**Deliverables:** the data pipeline with quarterly flagging, retraining and re-scoring; a replay of past releases; the rules engine and the hidden-risk model, with an evaluation report; the agent system; a FastAPI backend; the Streamlit app; tests and CI; the Codelab; the video; and the token and cost report.

---

## 3. Project overview

### 3.1 Scope

| Area | In scope | Out of scope |
|---|---|---|
| **Data sources** | Fannie Mae Single-Family Loan Performance Data for loans Fannie Mae acquired in 2019–2024 (24 acquisition quarters, 20% of loans sampled per quarter, monthly performance through June 2026); HMDA metro-level aggregates for the fairness check; Fannie Mae Selling Guide, Servicing Guide and data glossary (RAG corpus) | Freddie Mac data; loans acquired before 2019 (documented as a limitation); FHA/VA, jumbo and adjustable-rate loans; loan-level matching between HMDA and Fannie Mae (no shared ID). Economic indicators (FHFA, BLS, FRED) are a stretch goal |
| **ETL pipelines** | Batch ingestion via API, Spark parsing and typing, origination/performance split, per-release loan tables (one row per active loan, using only data available at that release) with each loan's outcome over the next 12 months, rule flags and tiers, quarterly re-scoring of active loans, HMDA aggregation, Parquet storage, data-quality checks | Real-time streaming (source data is released quarterly) |
| **LLM components** | Flag explanations, natural-language-to-SQL analyst agent, retrieval over the Selling and Servicing Guides, routing, structured outputs | Fine-tuning LLMs; LLM-made credit or servicing decisions |
| **Machine learning** | Rules engine with severity tiers (payment-trouble list); logistic regression ranking loans with clean payment records (hidden-risk list), retrained quarterly and calibrated; comparison against simple rules and rankings at the same list size, out of time | Production underwriting or servicing decisions. XGBoost and economic features are stretch goals (Section 5.7) |
| **Cloud infrastructure** | AWS S3, EMR Serverless (Spark), Render (FastAPI), Streamlit Community Cloud, GitHub Actions | Multi-region deployment, autoscaling beyond a demo load |
| **Guardrails and logging** | Input moderation, SQL restrictions, Pydantic schemas, grounding checks, protected-attribute exclusion, fairness check, structured logs and token/cost logging | Formal model risk management certification |
| **Evaluation** | Rules vs model metrics, fairness check, LLM golden sets and rubric grading, unit and integration tests, CI | Third-party audits |

### 3.2 Stakeholders and end users

| Stakeholder | How they use LoanSight | Benefit |
|---|---|---|
| **Credit risk analysts** (lenders, servicers, investors) | Review both lists each release, investigate why loans were flagged, explore portfolio risk, ask ad-hoc questions | A prioritized review list, plus a short list of loans that look fine on payments but carry hidden risk; faster analysis without writing SQL |
| **Loss mitigation and servicing teams** | Work the payment-trouble list in tier order; use the hidden-risk list for early, light-touch outreach | Time to contact borrowers and offer workout options before a default |
| **Housing finance agencies** | Explore how loans like those in their programs (for example, high-LTV or first-time buyer loans) perform, through the dashboard and the Portfolio Analyst agent | Understand the risk of affordability products from real loan outcomes |
| **Regulators and researchers** | Explore default trends by acquisition year, state and metro; check whether the lists fall more heavily on some communities | Transparent, reproducible analysis on public data |

---

## 4. Problem statement

### 4.1 Current challenges

- **Fragmented data:** loan performance and lending activity come from separate agencies' systems, formats and release schedules.
- **Big-data bottlenecks:** a single acquisition quarter has about 28 million loan-month rows, and the full history needs distributed processing or careful sampling.
- **Manual workflows:** analysts hand-build extracts and reports for each question.
- **Too many flags, no order:** loans with payment trouble (Section 2.2) are about 3.7% of active loans each release, roughly 400,000 loans among 2019–2024 originations alone. No team can review that many, so the order of review matters as much as the list.
- **Hidden risk:** in our 2024 test releases, about a third of next year's defaults came from loans with clean payment records, and in 2020 the share was far higher. Payment rules cannot see these loans, and simple thresholds on credit score, DTI or LTV find them only weakly.
- **Black-box risk scores:** model outputs are rarely explained in terms non-technical stakeholders can act on.

### 4.2 Opportunities

- **Scalable pipelines:** a Spark-based pipeline processes each quarter in parallel and adds new releases as they are published.
- **Use rules and models where each works best:** transparent payment rules for loans that are late or recently in forbearance; a model only for loans with clean payment records, where no payment rule can fire, held to beating simple rankings on credit score, DTI and LTV.
- **LLM-assisted analysis:** analysts ask questions in plain English, and the agent writes and runs validated read-only SQL.
- **Explainable flags:** each flag comes with its reason (the rule that fired, or the model's main drivers) and a plain-English explanation grounded in Fannie Mae guidance.
- **Automated decision support:** each quarterly release re-scores every active loan and refreshes both lists for human review, with the change since the previous release.

### 4.3 Existing tools and where LoanSight fits

Mortgage credit monitoring is a mature field. Fannie Mae uses Desktop Underwriter at origination and runs its own loan-level default, prepayment and loss models on its full data, which includes fields the public files leave out (updated credit scores, automated property valuations, servicer data that is days old rather than months). Servicers run their own behavioral and collections scores. Commercial tools come from ICE (formerly Black Knight), CoreLogic, Moody's Analytics, Andrew Davidson and others, and platforms such as dv01 and Recursion work with this same public data.

LoanSight does not compete with those systems. Its contribution is an **open, reproducible reference pipeline** on public data: scoring that uses only data available at each release, a published comparison of rules against a model, flags explained in plain English with citations to Fannie Mae's guides, and a fairness check. That is useful to groups without vendor licenses, such as smaller lenders, housing finance agencies, researchers and students.

---

## 5. Methodology

### 5.1 Data sources

| # | Source | Access | Content | Why we need it | Expected volume |
|---|---|---|---|---|---|
| 1 | **Fannie Mae Single-Family Loan Performance Data** (primary dataset) | Developer Portal API (`/v1/sf-loan-performance-data/years/{year}/quarters/{quarter}`), OAuth client credentials, returns signed S3 links | Loan-level origination attributes and monthly performance, 114 fields per row | Everything the lists and models use | About 8.5 GiB uncompressed per 2020 quarter (658 MB compressed); 28.3 million loan-month rows in 2020 Q1 alone. The 20% sample of 24 quarters holds 2.9 million loans |
| 2 | **HMDA** (FFIEC Data Browser) | Aggregations endpoint, no key required | Applications, decisions and applicant demographics, aggregated to metro × year | The fairness check: Fannie Mae's files have no demographics, so HMDA is the only way to see whether the lists fall more heavily on some communities | Aggregated outputs, small; the underlying HMDA files are tens of GB per year |
| 3 | **Fannie Mae Selling Guide, Servicing Guide and data glossary** (RAG corpus) | Public PDFs and HTML | Underwriting and servicing guidance (delinquency, forbearance, workouts) and file layout documentation | Grounding for the Risk Explainer's explanations | Hundreds of pages, thousands of chunks |
| 4 | **Economic indicators** (stretch goal): FHFA house price index, BLS local unemployment, FRED 30-year mortgage rate | Public downloads and APIs | Metro and state house prices and unemployment; national mortgage rate | Candidate model inputs, kept only if they pass the decision rule (Section 5.7) | Small; already joined in the prototype |

**Why this is big data**

- **Volume:** the 2019–2024 Fannie Mae files contain hundreds of millions of loan-month rows; a single 2020 quarter is 8.5 GiB uncompressed. Rebuilding every loan's history as of each quarterly release needs distributed compute.
- **Variety:** fixed-layout delimited files, JSON API responses, aggregated HMDA tables and unstructured regulatory text.
- **Velocity:** Fannie Mae publishes new data quarterly and HMDA annually, so loads run incrementally as new data appears.
- **Veracity:** coded values, blanks that mean different things in different fields, forbearance-period distortions, layout changes between releases and geographic code changes between years all require handling and auditing.

### 5.2 Technology stack

| Layer | Choice | Justification |
|---|---|---|
| **Cloud** | AWS | Fannie Mae delivers files from S3 links, so landing data in S3 is natural. EMR Serverless runs Spark on AWS. Render hosts the API and Streamlit Community Cloud hosts the front end. |
| **Storage** | Amazon S3: bronze (raw), silver and gold (Parquet, partitioned by acquisition year and quarter) | Durable, low-cost object storage. Partitioned Parquet keeps scans efficient. |
| **Compute** | Undecided between Apache Spark on EMR Serverless and DuckDB for the quarterly transformation; DuckDB is used for prototyping and the read-only SQL path either way | Spark parses and transforms the quarterly files in parallel and fits the rubric's "parallel big-data transformation" requirement. DuckDB can process the same files on one machine and avoids cluster setup. The choice depends on the instructor's guidance and on measured full-quarter processing time. |
| **Data orchestration** | Apache Airflow, run in Docker locally | Schedules quarterly and annual ingestion, manages dependencies, retries failed tasks, and stops downstream tasks when a data-quality check fails. |
| **Data quality** | pandera or Great Expectations checks, run as Airflow tasks | Checks are code, versioned with the pipeline, and fail the run instead of passing bad data to the lists. |
| **Machine learning** | scikit-learn logistic regression, MLflow | Logistic regression matched or beat XGBoost in the prototype, and its coefficients give the Risk Explainer a direct basis for explanations. MLflow records every retrain. |
| **LLM provider** | Anthropic Claude (larger model for explanations and SQL planning; smaller model for routing and validation) | Strong tool use and structured output. Smaller model for cheap steps. |
| **Agent orchestration** | LangGraph | Explicit state graph with conditional routing, retries and human-in-the-loop interrupts. |
| **Tool access** | MCP server with read-only DuckDB over the gold Parquet tables | A standard interface so agents query data through a controlled, auditable tool rather than raw file access. |
| **Vector store** | Chroma | Simple to run locally and in the container. |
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
        DOCS["Selling & Servicing<br/>Guides, glossary"]
    end

    AF["Apache Airflow"]

    subgraph Lake["AWS S3 (Parquet)"]
        BR["Bronze<br/>raw files"]
        SL["Silver<br/>typed, sampled"]
        GD["Gold<br/>loan_snapshots, flags,<br/>scores, watchlist"]
    end

    SP["Spark on<br/>EMR Serverless"]
    ML["Rules engine +<br/>model retrain and scoring"]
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
    ML --> GD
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
    B --> C["Spark: detect layout version, parse,<br/>cast types, decode codes"]
    C --> QC{"Data-quality checks"}
    QC -->|fail| STOP["Stop run, alert,<br/>keep serving last good data"]
    QC -->|pass| D["Split: origination<br/>1 row per loan"]
    QC -->|pass| E["Split: performance<br/>1 row per loan-month"]
    E --> F["Point-in-time features per release<br/>payment history, forbearance, status"]
    E --> F2["Forward label<br/>default in the next 12 months"]
    D & F & F2 --> G["Gold: loan_snapshots<br/>1 row per loan per release"]
    G --> RU["Rules engine: payment-trouble flag<br/>and severity tier"]
    G --> TR["Retrain model on the 8 latest releases<br/>with known outcomes; calibrate"]
    RU --> L1["Payment-trouble list<br/>ordered by tier"]
    RU -->|"clean payment record"| SC["Score with model"]
    TR --> SC
    SC --> L2["Hidden-risk list<br/>top 0.5% by model score"]
    L1 & L2 --> M{"Human review"}
    M -->|approve| N["Confirmed watchlist"]
    M -->|reject| O["Dismissed + reason logged"]
    H["HMDA API"] --> I["Aggregate to metro × year<br/>hmda_context"]
    I & L1 & L2 --> FR["Fairness check<br/>flag rates and precision by metro group"]
    G & L1 & L2 --> P["Portfolio Analyst agent<br/>read-only SQL"]
    L1 & L2 --> Q["Risk Explainer agent<br/>rule or drivers + retrieved guidance"]
    P & Q & FR --> R["Streamlit app"]
```

#### Components

1. **Data ingestion.** Airflow DAGs request the Fannie Mae link for each acquisition quarter (OAuth client-credentials token, `x-public-access-token` header), download the file to S3 bronze immediately, and record file size, checksum and row count. A separate DAG pulls HMDA aggregates. Credentials come from environment variables and GitHub Actions secrets.
2. **Cleaning and preprocessing.** Spark detects the layout version from the field count, applies the matching layout, converts blanks to NULL, casts numerics and `MMYYYY` dates, decodes categorical codes, and treats MSA `00000` as non-metro. The 20% loan-level sample is applied by `hash(loan_id) % 5 = 0`, which keeps each loan's full history.
3. **Data-quality checks.** At each layer: field count against the layout, row-count reconciliation, uniqueness of loan-month pairs, null thresholds and value ranges. A failed check stops the downstream tasks; the app keeps serving the last good release.
4. **Parallel transformation.** Spark (or DuckDB, Section 5.2) splits each quarter into origination and performance tables, builds the per-release loan table (`loan_snapshots`: each active loan described as of that release, plus whether it defaulted in the next 12 months), and writes Parquet partitioned by acquisition year and quarter.
5. **Rules engine and model.** Each release: compute the payment-trouble flag and severity tier for every active loan; retrain and calibrate the model; score loans with clean payment records; write both lists.
6. **Embedding and vector pipeline.** The Selling Guide, Servicing Guide and glossary are chunked, embedded in batch, and stored with metadata (document, section, page) for citations. Re-embedding runs only when a document changes (hash check).
7. **LLM workflows.** A LangGraph router sends requests to the **Risk Explainer agent** (flag reason and retrieved guidance → structured explanation) or the **Portfolio Analyst agent** (question → SQL plan → validated read-only query → result → narrative using only numbers returned by the query).
8. **Guardrail and moderation layers.** Input checks before the router; SQL validation before the MCP tool; Pydantic validation and grounding checks before any response is returned (details in 5.6).
9. **HITL decision points.** Analysts approve or reject list additions each release; expensive or unusual queries require confirmation; low-confidence agent answers are labeled for review.
10. **REST API endpoints**

| Method | Endpoint | Purpose |
|---|---|---|
| `GET` | `/loans/{loan_id}` | Latest flag and tier, model score, data-as-of month, reasons, score history and payment history |
| `POST` | `/explain` | Risk Explainer agent: plain-English explanation of a flag with citations |
| `POST` | `/ask` | Portfolio Analyst agent: question → answer, SQL used and data |
| `GET` | `/portfolio/summary` | Default rates and risk distribution by acquisition year, state and metro |
| `GET` | `/watchlist?release=YYYY-MM&list=trouble\|hidden` | Either list for a release (default: latest), with change since the previous release and, for past releases, what happened next |
| `GET` | `/fairness?release=YYYY-MM` | Flag rates and precision of both lists by state and by HMDA metro group |
| `GET` | `/releases` | Available releases, the model version used for each, and whether outcomes are complete, partial or unknown |
| `POST` | `/watchlist/{loan_id}/review` | Human approval or rejection with reason |
| `GET` | `/health` | Service and dependency health |

11. **Front-end application (Streamlit).**
    - **Release selector:** replay any release from March 2022 to June 2025 (outcomes known), September 2025 to March 2026 (outcomes so far), or June 2026 (live)
    - **Payment-trouble list:** loans in tier order with the rule that fired, data-as-of month, approve and reject actions, and for past releases a **What happened** column (defaulted, still paying, prepaid)
    - **Hidden-risk list:** the model's top-ranked loans with clean payment records, each with its probability and main drivers, and the same review actions and What happened column
    - **Loan detail:** score history, payment and forbearance history, reasons and the Risk Explainer's explanation
    - **Portfolio dashboard:** default rates and score distributions by acquisition year, state and metro
    - **Fairness view:** flag rates and precision of both lists across states and HMDA metro groups, with the limits of metro-level data stated on the page
    - **Ask LoanSight:** chat with the Portfolio Analyst agent, showing the SQL and data behind each answer

### 5.4 Data processing and transformation

**Batch, not stream.** Fannie Mae publishes quarterly and HMDA annually. Airflow loads each new quarter once and rebuilds only that quarter's partitions when rerun. Every row records the release it came from, so any past list can be rebuilt exactly.

**Data engineering challenges.** The values in the files are clean (Section 5.8); the structure is not. The pipeline has to:

- **Handle layout changes:** files have no header row, and the layout has changed between releases (114 fields in the files, 118 positions in the current glossary). The parser detects the version and maps it to one schema, and fails loudly on an unknown layout.
- **Decode and type:** blanks that mean "not applicable" in some fields and "unknown" in others, `MMYYYY` dates, coded categories, and MSA `00000` for non-metro loans.
- **Turn monthly rows into release snapshots:** hundreds of millions of loan-month rows become one row per active loan per release, with payment-history features as of that release and a 12-month forward label.
- **Keep every feature point-in-time:** no feature may use a month after the release. The prototype checks this by blanking all later months and confirming the features are identical (Section 5.8).
- **Handle forbearance:** delinquency during an approved forbearance is not a default, and the forbearance field's coverage changes over time (it is blank throughout 2019).
- **Join HMDA by geography and year:** metro definitions change between years, so joins use year-specific lists with state fallbacks.

**Formats and storage**

| Layer | Format | Key tables |
|---|---|---|
| **Bronze** (S3) | Original zip and CSV, as downloaded | `fannie/raw/{year}{quarter}.zip`, `hmda/raw/{year}.csv` |
| **Silver** (S3 Parquet, partitioned by acquisition year and quarter) | Typed, cleaned, decoded, sampled | `fannie_origination` (1 row per loan), `fannie_performance` (1 row per loan-month), `hmda_clean` |
| **Gold** (S3 Parquet) | Analysis-ready | `loan_snapshots` (1 row per active loan per release: features as of that release, and whether the loan defaulted in the next 12 months), `loan_flags` (payment-trouble flag and tier per loan per release), `loan_scores` (model probability per loan per release, with model version), `watchlist` (both lists, with review decisions), `model_registry` (one row per retrain: training releases, calibration result, whether it replaced the current model), `hmda_context` (metro × year), `fairness_report` (per release) |

Every quarter has a manifest recording its file name, size, checksum, row count and the DuckDB version used for the sampling hash.

**Core gold schema: `loan_snapshots`** (full design in the [behavioral model spec](behavioral_model_spec.md))

| Group | Columns |
|---|---|
| Keys | `loan_id`, `release_month`, `acquisition_quarter`, `msa`, `property_state` |
| Origination (fixed per loan) | `credit_score` (lower of borrower and co-borrower), `has_co_borrower`, `num_borrowers`, `orig_ltv`, `orig_cltv`, `dti`, `orig_interest_rate`, `orig_upb`, `orig_loan_term`, `loan_purpose`, `occupancy_status`, `property_type`, `num_units`, `first_time_homebuyer`, `channel`, `mi_pct`, `high_balance` |
| Payment behavior (as of the release) | `months_delinquent_now`, `late_months_6m`, `late_months_12m`, `ever_late_3y`, `months_since_last_late` |
| Assistance and changes | `in_forbearance_now`, `forbearance_6m`, `ever_forbearance_3y`, `months_since_forbearance`, `modified` |
| Loan status | `loan_age`, `current_interest_rate`, `rate_change` (current minus original rate) |
| Label | `default_next_12m` |

**Default and label.** A loan is in **default** when it is 90 or more days delinquent (field 40 ≥ 3) in a month not under forbearance (field 102 ≠ F), or ends with a default zero-balance code (02, 03, 09, 15). Each release has data up to some month *t*; in training, a snapshot at each quarter-end month stands in for a past release. For each loan that is active and **not already in default** in month *t*, the label is 1 if it defaults in months *t*+1 to *t*+12, else 0. A loan that prepays inside the window without defaulting is 0. Loans that defaulted earlier and cured are eligible again.

**Point-in-time rule.** Every input for release month *t* must have been known by month *t*. Fields that are only filled at or after a default or exit (zero-balance code and dates, foreclosure and disposition dates, last paid installment date, losses and write-offs) are used for labels, never as inputs.

**The payment-trouble rule and tiers.** A loan has payment trouble (rule R9) if it is 30+ days late now, was late in any of the last 12 months, or is in forbearance now or was in the last 6 months. The list is ordered by tier, then by most recent late payment, then by lowest credit score:

| Tier | Condition | Share of the list | Default in next 12 months (2024 test) |
|---|---|---|---|
| 1 | 60+ days late now | 8% | 66% |
| 2 | 30 days late now | 22% | 21% |
| 3 | In forbearance now or in the last 6 months | 2% | 14% |
| 4 | Current now, late in the last 12 months | 68% | 6% |

**The hidden-risk model.** A logistic regression on origination features, payment history (mostly empty for these loans), loan age and rate change, fit on loans with known 12-month outcomes and used to score loans with clean payment records.

**Retraining each release.**

1. **Training window:** the 8 most recent releases (2 years) whose 12-month outcomes are complete, excluding the most recent complete release, which is held out. This is the design tested on 2024 (train on 2021–2022 releases, hold out March 2023).
2. **Calibrate** probabilities on the held-out release.
3. **Champion and challenger:** the refit replaces the current model only if it does at least as well on the held-out release (default rate in the top 0.5% of loans with clean payment records), and only if it beats the risk-points ranking there (Section 5.7). Otherwise the current model keeps scoring.
4. **Score and record** every active loan, storing the model version with each score.

For the live June 2026 release, the latest release with a complete outcome is June 2025, so it is the held-out release and training uses the eight releases from June 2023 to March 2025. The replay releases (March 2022 to June 2025) are each scored by the model that would have been in use at the time. March 2022 is the first release with eight earlier releases of complete outcomes in our data, since our loans start in 2019; so the training windows for releases up to early 2023 include the pandemic years.

**Embedding generation.** The batch job chunks the RAG corpus, embeds it, and writes vectors with metadata. Embeddings are cached by content hash, so unchanged documents are never re-embedded.

### 5.5 LLM integration strategy

**Agentic workflow (LangGraph)**

```mermaid
flowchart LR
    U["User request"] --> G1["Input guardrail"]
    G1 --> R{"Router<br/>(small model)"}
    R -->|"why flagged"| E["Risk Explainer"]
    R -->|"data question"| P["Portfolio Analyst"]
    R -->|"out of scope"| X["Polite refusal"]
    E --> T1["Tool: get_flag + reasons"]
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
- System prompts define each agent's role, allowed tools and rules: use only numbers returned by tools, cite retrieved guidance, never infer borrower demographics, and never present a flag or score as a credit decision.
- The Portfolio Analyst prompt includes the gold schema (table and column descriptions) and a few question → SQL examples.
- All agent outputs use Pydantic models, for example `FlagExplanation{list, reason, top_drivers[], cited_sources[], confidence}`.
- Static prompt parts (instructions, schema, examples) come first so they can be cached.

**Retrieval-augmented generation.** The Risk Explainer explains each list differently:
- **Payment-trouble list:** the rule that fired, the tier, and the loan's payment and forbearance history, with Servicing Guide passages on delinquency, forbearance and workout options.
- **Hidden-risk list:** the model's main drivers for that loan (coefficient × value), with Selling Guide passages on the relevant underwriting limits (for example, maximum DTI, or mortgage insurance above 80% LTV).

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
| **Fair-lending safeguard** | Fair lending law applies to servicing, modifications and collections, not just approval, so it covers both lists. Protected attributes and area-level proxies for them (such as metro minority share) are never model inputs. HMDA demographic aggregates are used only in the fairness check (Section 5.7), never as inputs or in agent answers about individual loans |
| **Human approval required** | (1) adding loans to either list; (2) queries estimated above a cost or row threshold; (3) answers the grader model marks low-confidence |
| **Fallbacks** | LLM timeout or error → retry with backoff → smaller model → if still failing, return the flag and reason table without narrative, with a clear message. SQL failure → retry → return the generated SQL for manual review. Vector store unavailable → explanation without citations, labeled as such. Model retrain fails or loses the champion check → the previous model keeps scoring. Pipeline task or data-quality failure → Airflow retries, then alerts; the app keeps serving the last successful release |

### 5.7 Evaluation and testing

**Model evaluation** (the first two items were done in the prototype; the rest are planned)
- **Same list size:** every comparison gives the model a list of the same length as the rule or ranking it is compared with, so the comparison is fair. Results are reported as the share of the list that defaults (precision) and the share of all defaults caught (recall), with the base rate.
- **Out of time:** train on earlier releases, calibrate on a later one, test on releases whose outcomes come after both. Main test: train on 2021–2022 releases, calibrate on March 2023, test on the four 2024 releases. A second test (train 2019, test 2021) shows what happens when the training period is unusual.
- **Wider out-of-time check (first task in M3):** the same comparisons, rerun on each quarterly release from March 2022 to June 2025 (14 releases), each with the model the retraining rule would have produced at the time. Results are reported per release, not only pooled, so a design that works in some periods and fails in others is visible. The comparisons and decision rules are fixed now, before these results are seen.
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
- The golden set runs in CI on any prompt or agent change.

**Testing**
- **Unit tests (pytest):** layout detection and parsing, type casting, label logic (including forbearance, prepayment and cured-loan edge cases), rule flags and tiers, point-in-time checks (no feature uses months after the release), HMDA aggregation, SQL validator, Pydantic models, and LLM wrappers with mocked responses.
- **Integration tests:** end-to-end pipeline on a small committed sample in the Fannie layout, including a deliberately corrupted file that the data-quality checks must stop; API tests for every endpoint; agent flows with recorded LLM responses.
- **Data quality tests:** row-count reconciliation, uniqueness, null thresholds and value ranges at each layer.

**CI pipeline (GitHub Actions).** On every pull request: lint (ruff), unit tests, integration tests on sample data, Docker build. On merge to main: build and push images, deploy.

**Metrics tracked:** list metrics per release; agent answer accuracy; API latency (p50 and p95); pipeline throughput (rows per minute per quarter); tokens and cost per request.

### 5.8 Proof of concept (data prototyping)

Notebooks: [`notebooks/`](../notebooks/README.md). Notebooks 01–06 cover ingestion and sampling, schema and data quality, the default label, context sources, an earlier origination-only model and EDA. Notebooks 07–09 settle the design of the lists. Original scripts and saved outputs: [`data-prototyping/`](../data-prototyping/README.md).

**Completed**

1. **API access.** Registered a Fannie Mae Developer Portal application, obtained OAuth client credentials, and confirmed the token flow. Requests carry the `x-public-access-token` header.
2. **Downloads.** The API returns signed S3 links that expire after about an hour, so each download requests its link immediately before fetching. Files come from the 2026 Q3 release.
3. **Schema mapping.** Mapped positions 1–110 of the November 2026 glossary (118 positions) to typed snake_case columns. Positions 111 to 114 are not used: position 111 is populated in about 6% of 2020 Q1 rows and 112–114 are empty.
4. **Sample.** Drew a 20% sample of loans per quarter for 2019 through 2024 (24 quarters, 2,930,847 loans) using `hash(loan_id) % 5 = 0` in DuckDB. For 2019–2021, measured sample share is 19.92% to 20.03% per quarter, and no loan appears in two quarters.
5. **Label verification.** Built the default label and checked it against the file layout.
6. **Rules, model and comparison.** Built the per-release loan table for every quarter-end release (one row per active loan, using only data available at that release), tested simple rules (notebook 07), and compared a model with them out of time in two periods (notebooks 08 and 09).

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

Out-of-range values (credit score 300–850, LTV 1–200, DTI 0–65): none in the 2019–2021 sample ([notebook 02](../notebooks/02_schema_and_data_quality.ipynb)). These checks passing is the expected result for a published dataset; they stay in the pipeline because a layout change or a bad download would show up here first.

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
| **Total** | **2,930,847** |

The 20% sample reproduces the full-file 2020 Q1 default rate (2.00% versus 2.01%). Volume more than doubled from 2019 to 2020 with the refinance wave, then fell as rates rose.

**How we compared rules and the model.** At each quarter-end release, we split active loans into **loans with payment trouble** (30+ days late now, late in any of the last 12 months, or in forbearance now or in the last 6 months) and **loans with clean payment records** (everything else). We compared **payment rules**, which are yes/no checks on recent payments, with a logistic regression model that combines the loan's details from when it was made with its payment history. Both were given the same number of loans to flag, and we counted how many of those loans defaulted in the following 12 months.

#### Finding 1: simple payment rules were strong in 2019–2021 ([notebook 07](../notebooks/07_rules_baseline.ipynb))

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

#### Finding 2: a model trained on the pandemic year failed on 2021 ([notebook 08](../notebooks/08_model_vs_rules.ipynb))

Trained on the 2019 releases (outcomes in 2020) and tested on 2021, the model lost to the rules. At the size of the R9 list, the rule caught 77% of defaults and the model 69%. On loans that were current (not late at the release), the rule's list defaulted at 1.9% and the model's at 1.0%. Calibration was off by more than double (1.23% predicted, 0.51% actual). The model learned from a year when defaults came from borrowers with clean records, and it could not learn forbearance at all, because that field is blank in 2019. **This suggests the training period matters and the model should be retrained on recent data.** It is one example of a shock in the training window; how much it matters in calmer periods is part of the 14-release check.

#### Finding 3: in 2024, the model only tied the rules on loans with payment trouble ([notebook 09](../notebooks/09_model_vs_rules_2024.ipynb))

Train on the eight 2021–2022 releases, calibrate on March 2023, test on the four 2024 releases: 8,964,520 loan-releases (one row per active loan per release), 66,327 defaults, a 0.74% base rate. A point-in-time check rebuilt the March 2024 features with every later month blanked; they were identical.

| At the same list size as… | Rule: share of defaults caught | Model: share caught |
|---|---|---|
| R2: 60+ days late now (0.3% of loans) | 25.0% | 20.9% |
| R1: 30+ days late now (1.1%) | 48.3% | 51.3% |
| R9: any payment trouble (3.7%) | 68.8% | 70.0% |

The model gains 1–3 points over most rules, and the 60+ days late rule still beats it. For ordering the R9 list, the simple tiers beat the model at the top: in the first 5% of the list, 67% of the tiers' loans default against 59% of the model's. The model does slightly better past the first quarter of the list. **On this evidence, the payment-trouble list uses the rule and the tiers,** pending the 14-release check.

#### Finding 4: in 2024, on loans with clean payment records, the model beat every simple ranking we tried (notebook 09)

In the 2024 test releases, these loans are 96.3% of the book and hold 31.2% of defaults, at a base rate of 0.24% (about 1 in 420). Payment rules cannot flag them. At the same list size inside this group:

| List (share of loans with clean payment records) | Model | Origination features only | Lowest credit score first | Risk points |
|---|---|---|---|---|
| Top 0.5% | **2.74%** default (1 in 37) | 2.24% | 1.22% | 1.28% |
| Top 1% | **2.26%** | 1.87% | 1.13% | 1.02% |
| Top 5% | **1.32%** | 1.18% | 0.91% | 0.94% |
| Share of the group's defaults in the top 5% | **28%** | 25% | 19% | 20% |

The yes/no combination rule (credit score under 660 and DTI over 45%) also loses: at its list size (0.37%), its loans default at 1.25% and the model's at 2.94%. Two caveats:
- **Most of the gain comes from combining loan details.** The origination-only version gets most of the way; payment history adds a little on top.
- **It is a thin list.** About 1 in 37 loans on it defaults, against about 1 in 7 on the payment-trouble list, and the top 0.5% catches about 6% of this group's defaults. That is why it is a light-touch watch list, not a review queue.

#### Finding 5: calibrated probabilities were close in 2024 (notebook 09)

Trained on a normal period and calibrated on March 2023, the model's mean prediction on 2024 is 0.67% against an actual 0.74% (0.49% before calibration). Calibration is a required pipeline step. In the 2021 test it was off by more than double (Finding 2), so how well it holds will be reported for every release.

#### Earlier work: origination-only model and economic features ([notebook 05](../notebooks/05_models_and_decision_rule.ipynb))

Trained on loans acquired in 2019 and tested on loans acquired in 2020–2021 (default within 36 months of first payment): logistic regression AUC 0.795 on all loans and 0.777 on loans that did not prepay or exit early (55% of 2020 Q1 loans prepaid within 36 months). XGBoost did not beat it meaningfully (tied on the second measure, behind on the first). Economic features at origination (FHFA house prices, BLS unemployment, FRED mortgage rates, HMDA denial rates) failed a decision rule set before testing: they lowered AUC on one label and changed nothing on the other.

**Fields checked and not available.** Credit scores at issuance and current (fields 69–72), delinquent accrued interest (85), classic FICO, Vantage and Fannie scores (glossary positions beyond the 114 in the files) and borrower income are empty or not published. The high-LTV refinance indicator (103) is `N` on every row.

**Lessons learned so far**
- The API returns signed S3 links, not records, so ingestion is a two-step request-then-download pattern. Links expire quickly.
- The files have no header row, and the layout has changed between releases, so layout versioning is required.
- In our 2024 test, once a loan had payment trouble, its payment history dominated. If that holds more widely, a model is worth adding only where that history is empty, and it has to beat simple rankings there, not just a random list.
- In our 2021 test, a model trained on an unusual period carried its lessons into a more normal year. That is why retraining on recent releases is part of the design, not an extra.
- Fannie Mae's acquisition quarter is not the origination date: 44% of 2019 Q1 acquisitions were originated in 2018, so joins must use the origination date (field 14).

**Limits**
- **The main results come from one post-pandemic test year (2024), using a 20% sample.** The earlier test (2021) gave the opposite answer. We do not yet know how the design does across a wider range of periods; the 14-release check (March 2022 – June 2025) is the first step, and it still covers only about three years and one rate cycle.
- Loans that started before 2019 are not in our data; by 2024 they are a small, older part of Fannie Mae's book.
- Only logistic regression has been tested for the lists, with no economic data.
- The 2024 test was designed after the 2021 test failed (Finding 2), so it is a second experiment, not a pre-registered one. The 14-release check uses the design fixed now, before we see its results.

---

## 6. Project plan and timeline

### 6.1 Milestones

| Milestone | Focus | Owner |
|---|---|---|
| **M1** | Data ingestion: Fannie Mae API DAG, HMDA DAG; bronze layer in S3; manifests and checksums | Julio |
| **M2** | Big-data pipeline: layout detection and parsing, silver and gold Parquet, sampling, the per-release loan table (`loan_snapshots`) with 12-month outcomes, data-quality checks that stop the run | Julio |
| **M3** | Rules and model: rules engine and tiers; hidden-risk model with quarterly retraining, calibration and champion check; replay releases; fairness check | Dany |
| **M4** | LLM and agents: LangGraph router, Risk Explainer, Portfolio Analyst, RAG pipeline, MCP server, prompts, guardrails, LLM evaluation | Kahan |
| **M5** | Backend API (FastAPI) and model serving | Dany / Kahan |
| **M6** | Front end and application (Streamlit): both lists, loan detail, dashboard, fairness view, chat | Dany |
| **M7** | Cloud deployment: Render (API), Streamlit Community Cloud, EMR Serverless, S3, secrets | Dany / Julio |
| **M8** | Testing and evaluation: unit and integration tests, CI, golden sets, red-team tests | All |
| **M9** | Final polish: Codelab, video, README, token and cost report | All |

### 6.2 Timeline

| Task | Dec 7 | Dec 8–10 | Dec 11–13 | Dec 14–16 | Dec 17–18 |
|---|:-:|:-:|:-:|:-:|:-:|
| Revised proposal (due 4:00 p.m.) | ██ | | | | |
| M1 Data ingestion | | ██ | | | |
| M2 Big-data pipeline and per-release loan table | | ██ | ██ | | |
| M3 Rules, model and fairness check | | ██ | ██ | ██ | |
| M4 LLM, agents, RAG, MCP and guardrails | | ██ | ██ | ██ | |
| M5 Backend API and model serving | | | ██ | ██ | |
| M6 Front end | | | ██ | ██ | |
| M7 Cloud deployment | | | ██ | ██ | |
| M8 Testing and evaluation | | ██ | ██ | ██ | |
| M9 Final polish and delivery | | | | ██ | ██ |

**The 14-release check comes first** in M3 (Dec 8–10), because the rest of the design depends on it. It also produces the scores for the replay.

**If time runs short,** the minimum version is: the rules engine and tiers for every release, the 14-release check with its per-release results, and the live June 2026 release. The stretch goals (XGBoost, economic features) come after.

Work is tracked in GitHub Projects: _[link / screenshot]_.

---

## 7. Team roles and responsibilities

| Member | Role | Responsibilities |
|---|---|---|
| **Julio Sepulveda** | Data engineering lead | Airflow DAGs, API ingestion, Spark transformations, S3 layer design, data-quality checks, HMDA aggregation |
| **Kahan** | LLM & agent engineer | LangGraph agents (router, Risk Explainer, Portfolio Analyst), RAG pipeline and vector store, MCP server, prompts, guardrails, LLM evaluation (golden set, rubric grading, red-team set), token and cost logging |
| **Dany** | Cloud, application & ML lead | Rules engine and tiers, model training, retraining and calibration, fairness check; FastAPI and model serving; Streamlit app; Render and Streamlit deployment, containerization, CI/CD; documentation, Codelab and video |

All members review each other's pull requests and contribute to testing and documentation.

---

## 8. Risks and mitigation

### 8.1 Potential risks

| Risk | Impact |
|---|---|
| **Data volume** exceeds time or budget (download, storage, compute) | Pipeline delays, cloud cost overruns |
| **Forbearance** distorts delinquency in 2020–2021 | Mislabeled defaults, misleading rules and model |
| **Unusual training period** (a shock like 2020 inside the training window) | The model learns lessons that don't carry over, as in Finding 2 |
| **Class imbalance** (defaults are under 1% of loans per year) | A model that predicts "no default" for everything |
| **Schema drift** between Fannie Mae releases | Parsing failures or shifted columns |
| **Signed links expire** or the API has outages or rate limits | Failed or partial downloads |
| **Look-ahead leakage** (a feature uses months after the release) | Test results better than real use |
| **No loans acquired before 2019** | The book in our data is younger than Fannie Mae's real book |
| **A retrain makes the model worse** | Worse flags after an update |
| **Thin hidden-risk list** is treated like a review queue | Wasted analyst time; loss of trust in the tool |
| **LLM hallucination** (invented numbers or rules) | Wrong answers presented as fact |
| **Unsafe SQL** or expensive queries generated by the agent | Data exposure or high compute cost |
| **LLM API costs** | Budget overrun |
| **Tight timeline** (two weeks) | Incomplete features |
| **Fair-lending concerns** with either list | Ethical and regulatory concerns |
| **Credential exposure** | Unauthorized API use |

### 8.2 Mitigation strategies

| Risk | Mitigation |
|---|---|
| Data volume | Process quarter by quarter; 20% loan sample; Parquet with partitioning; EMR Serverless scales only while jobs run; DuckDB for local development |
| Forbearance | Exclude forbearance-period delinquency from labels; forbearance is its own tier and its own features |
| Unusual training period | Rolling two-year training window; champion check on the latest complete release; fall back to the risk-points ranking if the model stops beating it |
| Class imbalance | Precision and recall at fixed list sizes reported with the base rate; calibration checks |
| Schema drift | Layout detected from the field count on every load; versioned layouts; pipeline fails loudly on mismatch |
| Expiring links and outages | Request the link immediately before download; resumable downloads; Airflow retries with backoff; idempotent loads |
| Look-ahead leakage | Point-in-time unit tests on every feature (blank later months, features must not change); outcome fields barred from inputs |
| No loans acquired before 2019 | Documented limitation; adding older acquisition years uses the same pipeline |
| Retrain makes the model worse | Champion and challenger check; model versions recorded, so any release can be traced and rolled back |
| Thin hidden-risk list | Labeled in the app as a watch list with its expected hit rate; kept separate from the payment-trouble review queue |
| Hallucination | Grounding checks, tool-only numbers, citations, LLM-judge evaluation, human review for low confidence |
| Unsafe SQL | SELECT-only validator, table allowlist, mandatory LIMIT, read-only connection, cost threshold with human approval |
| LLM costs | Small model for routing and validation, prompt caching, response caching, batching, per-request token budget |
| Timeline | Minimum version defined (Section 6.2); vertical slice first; stretch goals only if time allows |
| Fair-lending | No protected attributes or area-level proxies as features; fairness check on flag rates and precision across states and HMDA metro groups for both lists; demographic inference refused by guardrails; flags labeled as analytics, not credit or servicing decisions |
| Credentials | Environment variables and `.env` excluded from Git; rotate credentials; no secrets in logs |

---

## 9. Expected outcomes and metrics

### 9.1 KPIs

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
| API | `/loans/{loan_id}` and `/watchlist` p95 latency | < 1 second |
| API | `/ask` and `/explain` p95 latency | < 10 seconds |
| Cost | Average LLM cost per agent request | < $0.02 |
| Cost | Token reduction from caching vs. uncached baseline | ≥ 40% |

### 9.2 Expected benefits

- **A list analysts can work:** the payment-trouble list in an order that puts the likeliest defaults first.
- **Early warning beyond the obvious:** a short list of loans with clean payment records that carry hidden risk, which rules cannot find.
- **Explainable flags:** every flag comes with its reason and a plain-English explanation grounded in Fannie Mae guidance.
- **Faster analysis:** questions that take an analyst hours of SQL and spreadsheets answered in seconds, with the SQL shown.
- **Honest modeling:** the project shows where a model helps and where simple rules are enough, and checks whether the lists fall unevenly on some communities.
- **Reusable architecture:** the ingestion, lake, rules, model and agent pattern applies to other credit datasets.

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
- **Batch processing** for offline jobs, such as pre-generating explanations for listed loans after each release

---

## 11. Conclusion

Mortgage default risk affects lenders, investors, housing agencies and homeowners, yet the public data needed to understand it is large, complex and difficult to use. LoanSight turns Fannie Mae loan performance data into a documented, auditable pipeline that flags, every quarter, the active loans most likely to default in the next year. In our 2024 test, simple rules were as good as a model once a loan had payment trouble, while for loans with clean payment records, which held a third of defaults, a model found about twice as many defaults as the best simple ranking. That points to rules for the first group and a model for the second, retrained on recent data because a model trained on the pandemic year failed. One test year is not enough to rely on, so the first step is to check this design on every quarterly release from 2022 to mid-2025 and report where it holds and where it doesn't. Analysts review both lists in an agent-driven application that explains each flag in plain English, answers questions with the SQL shown, and checks whether the lists fall unevenly on some communities. The result is an open, transparent early-warning tool built entirely on public data.

---

## 12. References

**Datasets and APIs**
- Fannie Mae Single-Family Loan Performance Data: https://capitalmarkets.fanniemae.com/credit-risk-transfer/single-family-credit-risk-transfer/fannie-mae-single-family-loan-performance-data
- Fannie Mae Developer Portal (Single-Family Loan Performance API): https://developer.fanniemae.com
- Fannie Mae Single-Family Loan Performance Dataset Glossary and File Layout (November 2026 version)
- Fannie Mae Single-Family Loan Performance Data FAQs: https://capitalmarkets.fanniemae.com/media/8921/display
- FFIEC HMDA Data Browser and API: https://ffiec.cfpb.gov/data-browser/ · https://ffiec.cfpb.gov/documentation/api/data-browser/
- Fannie Mae Selling Guide: https://selling-guide.fanniemae.com
- Fannie Mae Servicing Guide: https://servicing-guide.fanniemae.com
- FHFA House Price Index: https://www.fhfa.gov/data/hpi
  _This product uses FHFA Data but is neither endorsed nor certified by FHFA._
- BLS Local Area Unemployment Statistics and Public Data API: https://www.bls.gov/lau/ · https://www.bls.gov/developers/
- FRED API, MORTGAGE30US series (Freddie Mac survey): https://fred.stlouisfed.org/docs/api/fred/

**Tools and frameworks**
- Apache Airflow: https://airflow.apache.org
- Apache Spark and Amazon EMR Serverless: https://spark.apache.org · https://aws.amazon.com/emr/serverless/
- DuckDB: https://duckdb.org
- pandera: https://pandera.readthedocs.io · Great Expectations: https://greatexpectations.io
- scikit-learn: https://scikit-learn.org
- XGBoost: https://xgboost.readthedocs.io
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
