# LoanSight: An Agentic Big-Data Platform for Mortgage Default Risk Intelligence

**DAMG 7245 – Big Data and Intelligent Analytics, Fall 2026 · Final Project Proposal**

| | |
|---|---|
| **Team** | Julio Sepulveda · Kahan · Dany |
| **Proposal due** | Monday, December 7, 2026, 4:00 p.m. ET |
| **Final delivery** | December 18, 2026 |
| **Codelab** | **[loansight-codelab.vercel.app](https://loansight-codelab.vercel.app)** · [Codelab source](docs/codelab.md) · claat build in [`docs/codelab/loansight-proposal/`](docs/codelab/loansight-proposal/index.html) (rebuild with `claat export -o docs/codelab docs/codelab.md`; view it over http, e.g. `claat serve`, not as a local file) |
| **Video (≤ 10 min)** | _[link to video]_ |

---

## Team and attestation

| Member | Role | Contribution |
|---|---|---|
| Julio Sepulveda | Data engineering lead | 33% |
| Kahan | LLM & agent engineer | 33% |
| Dany | Cloud, application & data science lead | 34% |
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

- **Payment-trouble list:** loans that are 30 or more days late, were late in the last 12 months, or were recently in forbearance. Simple yes/no rules on recent payments pick these loans, and they are grouped by severity tier (60+ days late first). With every loan this is about 400,000 loans a release, so the app shows it as counts by tier, movement since the previous release and groups (state, acquisition year and others), with the loans one click away and downloadable.
- **Hidden-risk list:** loans whose payment records are clean, so no payment rule can flag them. A logistic regression model ranks them on their loan details, such as credit score, debt-to-income (DTI) and loan-to-value (LTV) ratios, and the top 0.5% (about 55,000 loans) go on a watch list. Each release, analysts review a short queue from it: the 50 highest-ranked loans that are new to the list.

Our prototype supports this split for one test year (Section 5.8), and an earlier test gave the opposite answer, so the design is **provisional**. The first modeling task checks it on every quarterly release from March 2022 to June 2025 (the **14-release check**, Section 5.7), and we keep it only if it holds there.

The model is **retrained every quarter on recent releases**, and every active loan gets a probability of default. Analysts can **replay** past releases from March 2022 to June 2025 and see what happened to flagged loans, and use June 2026 as the live view.

Analysts work from an agent-driven application where they review both lists, see why each loan was flagged, and ask questions in plain English. HMDA data is used for one job: checking whether the lists flag some communities more than others (Section 5.7).

| Required component | How LoanSight delivers it |
|---|---|
| **Data engineering** | Airflow-orchestrated ingestion from the Fannie Mae API and HMDA; downloads landed in S3 bronze, then Spark transformation into silver and gold Parquet layers; for each quarterly release, a table with one row per active loan, built only from data available at that release; data-quality checks at every layer that stop the pipeline on failure |
| **Agentic components** | LangGraph multi-agent system: a router, a **Risk Explainer agent** (explains why a loan was flagged, from the rule and payment history or from the model's drivers, with retrieval over the Fannie Mae Selling and Servicing Guides) and a **Portfolio Analyst agent** (answers questions through read-only SQL over the gold tables via an MCP server) |
| **Deployed cloud-native architecture** | AWS, provisioned with Terraform: S3 for data; Airflow and Spark in Docker on a processing EC2 instance that runs only during quarterly runs; FastAPI API in a Docker container on an always-on EC2 instance (image in Amazon ECR); Streamlit front end on Streamlit Community Cloud; CI/CD via GitHub Actions |
| **User-facing application** | A web app (Streamlit) that only invited analysts can open. On every page, the analyst picks which quarterly release to look at: the latest one (June 2026) or any earlier one back to March 2022. A **Find a loan** box at the top of every page opens any loan by its ID, whether or not it is on a list. The app has seven pages:<br>1. **Payment-trouble list:** loans that are behind on payments or were recently (about 400,000 a release). The page opens on totals, not a long list: how many loans are in each severity tier, how loans moved between tiers since the previous release (newly late, worse, recovered, defaulted), and which states or other groups have the most. Clicking any number shows those loans, and the full set can be downloaded. Nobody approves this list; the payment rule decides who is on it.<br>2. **Hidden-risk list:** loans that pay on time but that the model thinks are most likely to default, with the model's estimate and the three loan details that raised it most. Each release, an analyst reviews a queue of 50 loans (the highest-ranked loans new to the list), approving or rejecting each, with a reason required to reject. The rest of the list (about 55,000 loans) is shown by group and can be downloaded.<br>3. **Loan detail:** any loan, reached from a list or from Find a loan: one loan's details, which list it is on (or neither), why it was flagged, its last 36 months of payments, and a plain-English explanation with sources from Fannie Mae's guides.<br>4. **Portfolio dashboard:** charts of default rates by year, state and area.<br>5. **Fairness view:** whether either list flags some areas more often than others.<br>6. **Ask LoanSight:** a chat where analysts ask questions about the data; each answer shows the query and numbers behind it.<br>7. **Releases and model:** for each release, whether we know yet which loans defaulted, which model version was used, and how the model compared with a simple scoring rule. |

**Deliverables:** the data pipeline with quarterly flagging, retraining and re-scoring; a replay of past releases; the rules engine and the hidden-risk model, with an evaluation report; the agent system; a FastAPI backend; the Streamlit app; tests and CI; the Codelab; the video; and the token and cost report.

---

## 3. Project overview

### 3.1 Scope

| Area | In scope | Out of scope |
|---|---|---|
| **Data sources** | Fannie Mae Single-Family Loan Performance Data for every loan Fannie Mae acquired from 2019 Q1 onward (all loans, no sampling; each new acquisition quarter is added as Fannie Mae publishes it; monthly performance through the latest release, June 2026 today); HMDA metro-level aggregates for the fairness check; Fannie Mae Selling Guide, Servicing Guide and data glossary (RAG corpus) | Freddie Mac data; loans acquired before 2019 (documented as a limitation); FHA/VA, jumbo and adjustable-rate loans; loan-level matching between HMDA and Fannie Mae (no shared ID). Economic indicators (FHFA, BLS, FRED) are a stretch goal |
| **ETL pipelines** | Airflow DAGs that check weekly for a new Fannie Mae release and run only when one appears; batch ingestion via API; Spark parsing and typing; origination/performance split; silver that grows by appending only each release's new months, with a row-count check that rebuilds a quarter when Fannie Mae corrects it; a snapshot of every active loan at each quarterly release, built only from data up to that release; and, in a separate table, whether each of those loans defaulted in the following 12 months (filled in as time passes); rule flags and tiers; quarterly re-scoring of active loans; HMDA aggregation; Parquet storage; data-quality checks that stop the run; export of each release to a read-only DuckDB file for the API (Section 5.3) | Real-time streaming (source data is released quarterly); keeping a history of raw downloads (bronze keeps only the latest release) |
| **LLM components** | Flag explanations (Risk Explainer), natural-language-to-SQL analyst agent (Portfolio Analyst), routing, retrieval over the Selling and Servicing Guides, structured Pydantic outputs; an MCP server that is the agents' only access to data (`get_loan`, `search_guidance`, `list_tables`, `describe_table`, `schema_overview`, `run_sql`); provider-agnostic LLM access through LiteLLM, with the provider chosen by a comparison on the evaluation sets (Section 5.5) | Fine-tuning LLMs; LLM-made credit or servicing decisions; agents writing to any table or reading raw files |
| **Data science** | Rules engine with severity tiers (payment-trouble list); logistic regression ranking loans with clean payment records (hidden-risk list), retrained quarterly and calibrated; comparison against simple rules and rankings at the same list size, out of time | Production underwriting or servicing decisions. XGBoost and economic features are stretch goals (Section 5.7) |
| **Cloud infrastructure** | AWS (us-east-1), provisioned with Terraform: one S3 bucket; a processing EC2 instance (r6i.2xlarge, Airflow + Spark in Docker) that EventBridge Scheduler starts only for runs; an always-on API EC2 instance (t3.medium, FastAPI behind Caddy for HTTPS, in Docker); Amazon ECR for the API image; IAM roles for S3 access (no keys). Streamlit Community Cloud for the front end; GitHub Actions for CI/CD | Multi-region deployment, autoscaling beyond a demo load |
| **Guardrails and logging** | **Question screening:** chat questions that are too long, off-topic, try to trick the agents into ignoring their rules, or ask about a borrower's race, ethnicity, sex or age are refused before any agent sees them.<br>**Read-only queries:** the chat agent can only run read-only `SELECT` queries on approved tables, with a row limit.<br>**Answer checks:** every agent answer must match a fixed format (Pydantic), and every number in it must come from the data the agent retrieved.<br>**No demographics in the lists:** race, ethnicity, sex, age, and area data that stands in for them are never used to decide which loans are flagged.<br>**Fairness check:** each release, we measure whether either list flags some states or areas more often, or less accurately, than others, and show it on the Fairness page.<br>**Logging:** every request and every LLM call is logged, with tokens used and cost. | Formal model risk management certification |
| **Evaluation** | Rules vs model metrics, LLM golden sets and rubric grading, unit and integration tests, CI | Third-party audits |

### 3.2 Stakeholders and end users

| Stakeholder | How they use LoanSight | Benefit |
|---|---|---|
| **Credit risk analysts** (lenders, servicers, investors) | Each release, check where payment trouble is growing and review the hidden-risk queue; investigate why loans were flagged, explore portfolio risk, ask ad-hoc questions | A view of where payment trouble is growing, plus a short review queue of loans that look fine on payments but carry hidden risk; faster analysis without writing SQL |
| **Loss mitigation and servicing teams** | See which groups of loans are moving to worse tiers; download a group's loans to feed their own work queues; use the hidden-risk list for early, light-touch outreach | Earlier warning of where workout capacity will be needed |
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
- **Automated decision support:** each quarterly release re-scores every active loan and refreshes both lists, with the change since the previous release; analysts see where payment trouble is growing and what changed, and review the hidden-risk queue.

### 4.3 Existing tools and where LoanSight fits

Mortgage credit monitoring is a mature field. Fannie Mae uses Desktop Underwriter at origination and runs its own loan-level default, prepayment and loss models on its full data, which includes fields the public files leave out (updated credit scores, automated property valuations, servicer data that is days old rather than months). Servicers run their own behavioral and collections scores. Commercial tools come from ICE (formerly Black Knight), CoreLogic, Moody's Analytics, Andrew Davidson and others, and platforms such as dv01 and Recursion work with this same public data.

LoanSight does not compete with those systems. Its contribution is an **open, reproducible reference pipeline** on public data: scoring that uses only data available at each release, a published comparison of rules against a model, flags explained in plain English with citations to Fannie Mae's guides, and a fairness check. That is useful to groups without vendor licenses, such as smaller lenders, housing finance agencies, researchers and students.

---

## 5. Methodology

### 5.1 Data sources

| # | Source | Access | Content | Why we need it | Expected volume |
|---|---|---|---|---|---|
| 1 | **Fannie Mae Single-Family Loan Performance Data** (primary dataset) | Developer Portal API (`/v1/sf-loan-performance-data/years/{year}/quarters/{quarter}`), OAuth client credentials, returns signed S3 links | Loan-level origination attributes and monthly performance, 114 fields per row | Everything the lists and models use | About 8.5 GiB uncompressed per 2020 quarter (658 MB compressed); 28.3 million loan-month rows in 2020 Q1 alone. The 24 quarters for 2019–2024 hold about 14.6 million loans (measured on a 20% sample of 2.9 million in the prototype), and every new quarter adds more |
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
| **Cloud** | AWS (us-east-1), provisioned with Terraform | Fannie Mae delivers files from S3 links, so landing data in S3 is natural. A processing EC2 instance (r6i.2xlarge) runs Airflow and Spark in Docker; EventBridge Scheduler starts it for runs and it is off otherwise. An always-on API EC2 instance (t3.medium) serves the API. IAM roles give both instances S3 access without keys. Streamlit Community Cloud hosts the front end. |
| **Storage** | Amazon S3: bronze (latest downloads only, deleted by a lifecycle rule), silver (one growing copy, Parquet partitioned by acquisition year and quarter) and gold (one snapshot per quarter-end) | Durable, low-cost object storage. Partitioned Parquet keeps scans efficient. Keeping one silver copy and throwing downloads away after use avoids storing near-duplicate histories. |
| **Compute** | Apache Spark in Docker on the processing EC2 instance for the quarterly transformation; DuckDB for prototyping and the read-only SQL path | Spark parses and transforms the quarterly files in parallel and fits the rubric's "parallel big-data transformation" requirement. Running it on one EC2 instance that is on only during runs avoids managing a cluster and keeps cost low. |
| **Data orchestration** | Apache Airflow, in Docker on the processing EC2 instance | Schedules quarterly and annual ingestion, manages dependencies, retries failed tasks, and stops downstream tasks when a data-quality check fails. |
| **Data quality** | Checks written into each Spark job: every row has the field count of a known layout in `layouts.yaml` (114 today), row counts match the source, no duplicate loan-months, values in valid ranges. A failed check stops the Airflow run, and the app keeps showing the last good release. | No extra library to learn or run: each job returns its check results, which are saved in the release manifest, and Airflow stops the run on a failure instead of passing bad data to the lists. |
| **Data science** | scikit-learn logistic regression; model files in S3 (`models/{version}/`) and a `model_registry` table recording every retrain | Logistic regression matched or beat XGBoost in the prototype, and its coefficients give the Risk Explainer a direct basis for explanations. The registry table records every retrain, so any past score can be traced to the model that produced it. |
| **LLM access** | LiteLLM (Python library, in the API container) with two model aliases set in `llm_config.yaml`: `llm-small` for routing and `llm-large` for explanations and SQL. Default: Groq (`groq/openai/gpt-oss-20b`, `groq/openai/gpt-oss-120b`); fallback: the same models on OpenRouter. Direct models from Anthropic or OpenAI can be set for either alias. | The code calls an alias, never a provider, so changing provider or model is a config change. LiteLLM handles timeouts, retries, fallback and per-call cost. Groq serves open-weight models quickly and cheaply; the final choice for each alias is made by the provider comparison in Section 5.7. |
| **Agent orchestration** | LangGraph | Explicit state graph with conditional routing, retries and human-in-the-loop interrupts. |
| **Tool access** | MCP server (`loansight-data`, Python MCP SDK, stdio) with six read-only tools: `get_loan`, `search_guidance`, `list_tables`, `describe_table`, `schema_overview`, `run_sql` (Section 5.5) | Agents reach data only through these tools, so every access is validated and logged; the SQL validator sits inside the server. |
| **Guidance search (RAG)** | No vector database: the guide passages (92 today) in a Parquet file (`chunks.parquet`) and their embeddings in a NumPy array (`embeddings.npy`), versioned under `rag/{corpus_version}/` in S3 with a `rag/current.json` pointer; `BAAI/bge-small-en-v1.5` embeddings run locally with fastembed (ONNX, CPU); exact cosine search in NumPy. Agents reach it only through the MCP server's `search_guidance` tool | With 92 passages, comparing a question with every passage takes well under a millisecond, gives the same result every time, and needs no extra service or memory on the API instance. Local embeddings cost nothing per query and have no rate limits. A vector database (Chroma, pgvector) can be swapped in if the guides grow. |
| **API** | FastAPI in a Docker container on the API EC2 instance, behind Caddy for HTTPS; image stored in Amazon ECR | Typed endpoints with Pydantic, async support, auto-generated OpenAPI docs. |
| **CI/CD** | GitHub Actions | Lint, unit tests, integration tests on sample data, Docker builds on every pull request. |
| **Front end** | Streamlit, hosted on Streamlit Community Cloud | Fast to build data apps with charts, forms and chat in Python. |
| **Secrets and logging** | IAM roles, instance environment variables and GitHub Actions secrets; LangSmith | No AWS keys on the instances; API credentials kept out of code; container logs on the API instance; LLM trace and token logging. |

### 5.3 Architecture

#### System architecture

**Cloud deployment.** Where each part runs on AWS and outside it. Source: [`docs/architecture/loansight_architecture.drawio`](docs/architecture/loansight_architecture.drawio) (open in draw.io); [SVG version](docs/architecture/loansight_architecture.svg).

![LoanSight cloud architecture](docs/architecture/loansight_architecture.png)

**Logical components.** How data and requests move between the parts:

```mermaid
flowchart LR
    subgraph Sources
        FNMA["Fannie Mae API<br/>Loan Performance"]
        HMDA["FFIEC HMDA<br/>Data Browser"]
        DOCS["Selling & Servicing<br/>Guides, glossary"]
    end

    AF["Apache Airflow"]

    subgraph Lake["AWS S3 (Parquet)"]
        BR["Bronze<br/>latest zips only"]
        SL["Silver<br/>typed, all loans"]
        GD["Gold<br/>loan_snapshots, flags,<br/>scores, watchlist"]
    end

    SP["Spark in Docker<br/>processing EC2"]
    ML["Rules engine +<br/>model retrain and scoring"]
    EMB["Embedding job"]

    subgraph AI["Agent layer (LangGraph)"]
        RT["Router"]
        RE["Risk Explainer"]
        PA["Portfolio Analyst"]
        GR["Guardrails"]
        MCP["MCP server<br/>get_loan · search_guidance · run_sql<br/>list_tables · describe_table · schema_overview"]
        VS["Guidance index"]
    end

    subgraph Serving
        API["FastAPI<br/>API EC2"]
        UI["Streamlit app"]
        HITL["Human review<br/>queue"]
    end

    FNMA & HMDA --> AF
    AF --> BR --> SP --> SL --> SP --> GD
    GD --> ML --> MR[("Model files in S3<br/>+ model_registry")]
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
    E --> F2["Gold: loan_outcomes<br/>default in the next 12 months,<br/>filled in as windows close"]
    D & F --> G["Gold: loan_snapshots<br/>1 row per loan per release"]
    F2 --> TR
    G --> RU["Rules engine: payment-trouble flag<br/>and severity tier"]
    G --> TR["Retrain model on the 8 latest releases<br/>with known outcomes; calibrate"]
    RU --> L1["Payment-trouble list<br/>ordered by tier"]
    RU -->|"clean payment record"| SC["Score with model"]
    TR --> SC
    SC --> L2["Hidden-risk list<br/>top 0.5% by model score"]
    L1 --> WK["Totals by tier, movement<br/>and group; loans on request"]
    L2 --> Q["Review queue: 50 highest-ranked<br/>loans new to the list"]
    Q --> M{"Human review"}
    M -->|approve| N["Confirmed watch"]
    M -->|reject| O["Dismissed + reason logged"]
    H["HMDA API"] --> I["Aggregate to metro × year<br/>hmda_context"]
    I & L1 & L2 --> FR["Fairness check<br/>flag rates and precision by metro group"]
    G & L1 & L2 --> P["Portfolio Analyst agent<br/>read-only SQL"]
    L1 & L2 --> Q["Risk Explainer agent<br/>rule or drivers + retrieved guidance"]
    P & Q & FR --> R["Streamlit app"]
```

#### Pipeline orchestration (Airflow)

**How new data gets in.** Fannie Mae publishes a release each quarter, but not on a fixed date, so the pipeline checks weekly. Each release re-issues the file for **every** acquisition quarter, each with the loans' full monthly history up to the release's data-as-of month. A new release therefore means re-downloading every acquisition quarter in scope (2019 Q1 onward) and keeping only the months that are new.

**Where Airflow runs.** Airflow and Spark run in Docker Compose on the processing EC2 instance (r6i.2xlarge: 8 vCPU, 64 GiB memory, 200 GB EBS volume; sized for the full data and confirmed by measuring one full release, the first task of M2):

- **Containers:** Airflow scheduler and webserver with the LocalExecutor; a Postgres container for Airflow's metadata, on the EBS volume so run history survives a stop; and a Spark standalone master and worker.
- **Logs:** Airflow task logs are written to S3 (`logs/airflow/`), so they can be read while the instance is off.
- **Credentials:** the Fannie Mae and FFIEC credentials are instance environment variables. S3 and EC2 access come from the instance's IAM role, so there are no AWS keys on the machine.

**Run lifecycle.**

```mermaid
sequenceDiagram
    participant EB as EventBridge Scheduler
    participant EC2 as Processing EC2
    participant AF as Airflow (Docker)
    participant FM as Fannie Mae API
    participant S3 as Amazon S3
    participant API as API EC2
    EB->>EC2: StartInstances (Mondays 06:00 UTC)
    EC2->>AF: boot: docker compose up, then trigger weekly_run
    AF->>FM: request token, then link for a reference quarter
    FM-->>AF: token and signed link (file size, date)
    alt no new release
        AF->>EC2: StopInstances
    else new release
        AF->>FM: request link for each acquisition quarter
        FM-->>AF: signed link (expires in about an hour)
        AF->>FM: GET the signed link
        FM-->>AF: zip file (streamed to disk)
        AF->>S3: bronze zip, silver, gold, serving/, manifest
        API->>S3: read serving/current.json (every 15 minutes)
        S3-->>API: new release's DuckDB file
        AF->>EC2: StopInstances
    end
```

**DAGs.** One controller DAG starts the three data DAGs and the glossary watch, waits for them, and always stops the instance at the end, even after a failure.

```mermaid
flowchart LR
    T["Boot script<br/>triggers weekly_run"] --> W
    subgraph W["DAG weekly_run"]
        direction LR
        A["trigger fannie_release<br/>wait for completion"] --> D["stop_instance<br/>trigger rule: all_done"]
        B["trigger hmda_annual<br/>wait for completion"] --> D
        C["trigger rag_refresh<br/>wait for completion"] --> D
        E["watch_glossary<br/>warn if the file layout<br/>document changed"] --> D
    end
```

| DAG | What it does | Usually |
|---|---|---|
| `weekly_run` | Controller. Starts the three DAGs below and the `watch_glossary` task in parallel and waits for them, then stops the instance (`ec2:StopInstances` on itself) whatever the result. `dagrun_timeout` of 8 hours, so a hung task cannot keep the instance running. | Every Monday |
| `fannie_release` | Detects a new Fannie Mae release; if there is one, runs ingestion through serving (below) | Stops at the first task about 12 weeks in 13 |
| `hmda_annual` | Checks the FFIEC Data Browser API for a new HMDA year; if found, downloads it to `bronze/hmda/`, cleans it to `silver/hmda_clean`, and aggregates to `gold/hmda_context` (metro × year) | Stops at the first task except once a year |
| `rag_refresh` | Hashes the Selling Guide, Servicing Guide and glossary; re-chunks and re-embeds only changed passages and writes the guidance index to `rag/` | Stops at the first task |
| `watch_glossary` (task in `weekly_run`) | Downloads Fannie Mae's Glossary and File Layout document, compares its SHA-256 with the last one recorded, and emails a warning if it changed. A warning only: it never stops a run | Finds no change |

Review decisions and LLM call logs are stored in a SQLite file on the API instance, the one that is always on. The API copies that file to S3 as `backups/app-{timestamp}.sqlite` right after every review decision is saved, so a lost instance loses no reviews; a lifecycle rule deletes backups older than 30 days (Infrastructure, below). A nightly cron job on the same instance makes one more copy, which also covers the LLM call logs written since the last review. Each copy uses SQLite's backup command, so it is consistent even while the app is writing. S3 is read only to restore: when the API container starts and finds no SQLite file on the disk (a new or rebuilt instance), it downloads the newest `backups/app-*.sqlite` and uses it, so review history survives a lost instance. While the app runs, it only ever reads and writes the local file. This is not an Airflow task, because Airflow's instance is off most of the week.

**DAG `fannie_release`.**

```mermaid
flowchart TD
    D1{"detect_release<br/>ShortCircuitOperator"} -->|no new release| X["skip all downstream"]
    D1 -->|new release| L["list_quarters<br/>2019Q1 … newest acquisition quarter"]
    L --> G
    subgraph G["per acquisition quarter (dynamic task mapping, 2 at a time)"]
        direction TB
        Q1["download_zip<br/>token → signed link → stream to EBS<br/>→ upload to bronze, SHA-256"] --> Q2{"gate_layout<br/>field count matches a<br/>layout in layouts.yaml?"}
        Q2 -->|no| F1["fail: new layout,<br/>map it in layouts.yaml"]
        Q2 -->|yes| Q3["spark_to_silver<br/>parse, type, decode (all loans)"]
        Q3 --> Q4{"reconcile_months<br/>past months vs silver:<br/>row counts and fingerprints;<br/>new months as expected;<br/>no loans vanished"}
        Q4 -->|all match| Q5["append new months only"]
        Q4 -->|"past months differ<br/>(≤ 1% of rows)"| Q6["rewrite this quarter's partition<br/>(Fannie Mae correction)"]
        Q4 -->|"missing or extra months,<br/>vanished loans, or > 1% changed"| F4["stop for review"]
        Q5 & Q6 --> Q7{"dq_silver<br/>row count matches the file,<br/>unique loan-month, nulls, ranges"}
        Q7 -->|fail| F2["fail: keep serving last release"]
        Q7 -->|pass| Q8["cleanup_local<br/>delete unzipped files"]
    end
    G --> S1["build_snapshot<br/>gold.loan_snapshots for month t"]
    S1 --> S2["update_outcomes<br/>outcomes for the last 4 releases"]
    S2 --> DQ{"dq_gold<br/>point-in-time check, one row<br/>per loan per release"}
    DQ -->|fail| F3["fail"]
    DQ -->|pass| R1["rules_and_tiers<br/>gold.loan_flags"]
    DQ -->|pass| M1["retrain_model<br/>8 releases, calibrate on held-out"]
    M1 --> M2{"champion_check<br/>BranchPythonOperator"}
    M2 -->|refit wins| M3["promote refit"]
    M2 -->|refit loses| M4["keep current model"]
    M2 -->|model loses to risk points| M5["use risk-points ranking<br/>and say so in the app"]
    M3 & M4 & M5 --> M6["score_clean_loans<br/>gold.loan_scores, model_registry"]
    R1 & M6 --> W1["build_watchlist<br/>both lists"]
    W1 --> FR["fairness_report"]
    FR --> SV["export_serving<br/>DuckDB file → serving/{release}/,<br/>then serving/current.json"]
    SV --> MF["write_manifest"]
```

| Task | Operator | Reads | Writes | On failure |
|---|---|---|---|---|
| `detect_release` | `ShortCircuitOperator` | Fannie Mae API (token, signed link for 2019 Q1), last manifest | XCom: release ID | Retries 3× with backoff, then fails. Nothing downstream runs. |
| `list_quarters` | `@task` | Manifest | XCom: list of acquisition quarters | Fails the run |
| `download_zip` | `@task` (mapped) | Fannie Mae API | Local EBS file; `bronze/fannie_mae/zip/{release}/{yyyyQq}.zip`; size and SHA-256 | Retries 3×. Each retry asks for a new signed link, because links expire in about an hour. |
| `gate_layout` | `@task` (mapped) | Local file, `layouts.yaml` | Layout version in XCom (used by `spark_to_silver` to pick the column mapping) | Fails the quarter with “new layout: map it in layouts.yaml”. Nothing is loaded until a person adds the new layout. |
| `spark_to_silver` | `SparkSubmitOperator` (mapped) | Local file | `silver/fannie_performance`, `silver/fannie_origination` (partition `acq_quarter=…`) | Retries once. Writes go to a temporary path and are moved into place only after `dq_silver` passes. |
| `reconcile_months` | part of the Spark job | Silver's row count and fingerprint per reporting month (a combined hash of every row, independent of row order), the last loaded month, the loans active in it | Rebuild flag per quarter; changed months listed in the manifest; new fingerprints stored with silver | Small corrections (≤ 1% of a quarter's past rows) rewrite that quarter. Stops the run if the new months are not exactly the next quarter, if an active loan disappears without a zero-balance code, or if more than 1% of past rows changed (likely a bad file, not a correction). |
| `dq_silver` | part of the Spark job (mapped) | New silver partition | Check results in the manifest: row count matches the file, one row per loan-month, nulls under their limits, values in range | Fails the run. Silver is not replaced. |
| `cleanup_local` | `@task` (mapped) | none | Deletes unzipped files | Always runs (`all_done`) so the disk does not fill up |
| `build_snapshot` | `SparkSubmitOperator` | Silver | `gold/loan_snapshots/release=t` | Fails the run |
| `update_outcomes` | `SparkSubmitOperator` | Silver, changed months from the manifest | `gold/loan_outcomes` for the 4 most recent earlier releases (`complete` for _t_ − 12, `so_far` for the others), plus any earlier release whose 12-month window includes a corrected month | Fails the run |
| `dq_gold` | `@task` | Gold snapshot, silver | Check results: no defaulted or exited loans in the snapshot, default rate of the release whose outcomes just completed within the expected range, point-in-time check on a sample of loans (rebuilt with later months blanked, features must match) | Fails the run |
| `rules_and_tiers` | `@task` (DuckDB) | Snapshot | `gold/loan_flags/release=t` | Fails the run |
| `retrain_model` | `@task` (scikit-learn) | Snapshots and outcomes for the 9 latest complete releases | Candidate model in `models/{version}/` | Fails the run. The current model is untouched. |
| `champion_check` | `BranchPythonOperator` | Candidate, current model, held-out release | Decision in `model_registry` | n/a |
| `score_clean_loans` | `@task` | Snapshot, chosen model | `gold/loan_scores/release=t` | Fails the run |
| `build_watchlist` | `@task` | Flags, scores, previous release's flags | `gold/watchlist/release=t` (both lists and the 50-loan review queue), `gold/list_movement/release=t` | Fails the run |
| `fairness_report` | `@task` | Watchlist, `hmda_context` | `gold/fairness_report/release=t` | Fails the run |
| `export_serving` | `@task` | Gold tables (not `hmda_context`), silver for `loan_history` | `serving/{release}/loansight.duckdb`: the lists, rows for listed loans only, and summary tables (Section 5.5), about 1–2 GB with every loan (estimate; measured in M2); then `serving/current.json`. Full tables stay in `gold/` | Fails the run. `current.json` is written last, so the API keeps the previous release. |
| `write_manifest` | `@task` | XComs | `manifests/{release}.json`: files, sizes, checksums, row counts, check results, model version, DuckDB version | Fails the run |

**Rules that hold across every task.**

- **Idempotent.** Rerunning a task overwrites its own output and nothing else. Gold, serving and manifests are written to paths keyed by release. Silver is keyed by acquisition quarter, and each release's new loan-months go into files named by that release inside the quarter's partition, so a rerun replaces those files instead of adding the rows twice. A quarter rewritten for a correction is written to a temporary path and swapped in whole.
- **Serving is all-or-nothing.** The API reads only the serving file that `serving/current.json` points to, and reads gold in S3 only for the releases listed in it. A failed run leaves the app on the last good release, and partly written gold partitions are never read.
- **One run at a time.** `fannie_release` has `max_active_runs=1`, so two runs never write the same silver partition or race to update `current.json`.
- **Throttled.** Every release re-delivers every acquisition quarter (each zip holds that quarter's full history), so each run downloads all of them, about 30 today and one more each quarter. At most two download and process at once. Each unzipped quarter is up to about 8.5 GiB, so this keeps the 200 GB disk from filling, with room for Spark's temporary files. Only the new months are written to silver (`reconcile_months`).
- **Backfill (first run only).** Fannie Mae's API offers only its latest release, but that release holds every month of history, so past releases are rebuilt from it rather than downloaded.
  1. **Load.** The first run downloads every acquisition quarter from 2019 Q1 onward once (two at a time, as above). With silver empty, every month counts as new.
  2. **Snapshots and outcomes for every quarter-end** from March 2019 to the latest release (29 past releases before June 2026). The 12 releases from March 2019 to December 2021 are never shown in the app; they are needed because the model for March 2022 trains on releases back to March 2019. Each snapshot uses only months up to its release, as in Section 5.8. Outcomes come from silver in one pass, `complete` wherever the 12 months have passed.
  3. **Rules, retrain and scores, oldest release first,** from March 2022 to the latest release. The order matters: each release's champion check compares the new model with the one promoted at the previous release, so every past list is ranked by the model that would have been in use then.
  4. **One `export_serving`** at the end, writing the serving file with every served release.

  Steps 2–4 run as `fannie_release` triggered with a `release` parameter: when it is set, the download and silver tasks are skipped, and runs go one at a time. Past releases are rebuilt from today's data, which includes any corrections Fannie Mae made after the original release, so the replay is slightly cleaner than a live run would have been. M2 measures how long the backfill takes.

#### Infrastructure (Terraform)

Every AWS resource is defined in Terraform (`infra/`), so the whole setup can be created, changed or deleted with `terraform apply` and `terraform destroy`. Region `us-east-1`; Terraform state is kept in the same S3 bucket under `tfstate/`.

| Resource | Terraform type | Settings |
|---|---|---|
| **Data bucket** | `aws_s3_bucket` (+ public access block, encryption) | One bucket for everything: `bronze/`, `silver/`, `gold/`, `serving/`, `rag/`, `models/`, `manifests/`, `logs/`, `backups/`, `tfstate/`. All public access blocked; server-side encryption (SSE-S3). |
| **Lifecycle rules** | `aws_s3_bucket_lifecycle_configuration` | `bronze/fannie_mae/zip/`: delete after 100 days (only the latest release's downloads are kept). `backups/`: delete after 30 days (each review keeps a timestamped copy of the SQLite file). |
| **Container registry** | `aws_ecr_repository` | `loansight-api` image, pushed by GitHub Actions on merge to `main`; keeps the last 10 images. |
| **Processing instance** | `aws_instance` | r6i.2xlarge (8 vCPU, 64 GiB), 200 GB gp3 disk, Docker Compose with Airflow and Spark. Stopped except during runs. No inbound ports. |
| **API instance** | `aws_instance` + `aws_eip` | t3.medium (2 vCPU, 4 GiB), 30 GB gp3 disk, Docker with Caddy and the API container. The API and MCP server used about 570 MB together on the prototype data, so 4 GiB leaves room for DuckDB. Always on, with a fixed public IP (Elastic IP) and a DNS name so Caddy can get an HTTPS certificate. |
| **Firewall rules** | `aws_security_group` | API instance: inbound 80 and 443 only. Processing instance: no inbound. Both: outbound HTTPS. No SSH: the team connects with AWS Systems Manager Session Manager. |
| **Processing role** | `aws_iam_role` + instance profile | Read and write the data bucket; stop its own instance (`ec2:StopInstances`, limited to that instance); Session Manager access. |
| **API role** | `aws_iam_role` + instance profile | Read `serving/`, `rag/` and `gold/` (except `gold/hmda_context/`, denied); read and write `backups/` (write after each review, read to restore on startup); pull the API image from ECR; Session Manager access. No access to `bronze/` or `silver/`. |
| **Weekly start** | `aws_scheduler_schedule` + `aws_iam_role` | Starts the processing instance every Monday at 06:00 UTC (`ec2:StartInstances` on that instance only). |
| **Cost alert** | `aws_budgets_budget` | Monthly budget with an email alert at 80% of the limit. |

Not in Terraform: the Streamlit Community Cloud app (set up in its web console, with the API's URL and key in Streamlit secrets), and the API keys for Fannie Mae, FFIEC and the LLM providers (set as environment variables on each instance, never in the Terraform files or the repository).

#### Components

Each component in one line, with the section that designs it. The API endpoints and front-end pages are listed here in full.

1. **Data ingestion.** Airflow requests a signed link per acquisition quarter from the Fannie Mae API (OAuth client-credentials token, `x-public-access-token` header), downloads each zip to bronze, and records size and checksum; `hmda_annual` loads HMDA once a year. See [Pipeline orchestration](#pipeline-orchestration-airflow).
2. **Cleaning and preprocessing.** Spark detects the layout from the field count (`layouts.yaml`), types every field, turns blanks into NULL and `MMYYYY` into dates, and writes silver directly, keeping Fannie Mae's category codes (text labels come from `code_labels`). See [Section 5.4](#54-data-processing-and-transformation).
3. **Data-quality checks.** Written into the Spark jobs and run on every release; a failed check stops the run and the app keeps the last good release. See `reconcile_months`, `dq_silver` and `dq_gold` in [Pipeline orchestration](#pipeline-orchestration-airflow).
4. **Transformation.** Spark builds silver (partitioned by acquisition quarter) and the gold tables (partitioned by release, sorted by loan ID). See [Gold table design](#gold-table-design).
5. **Rules engine and model.** Payment-trouble flag and tier for every active loan; quarterly retrain, calibration and champion check; scores for loans with clean payment records. See [Labels, rules and the model](#labels-rules-and-the-model).
6. **Guidance search (RAG).** Passages from the Fannie Mae guides (92 today), embedded with fastembed and stored as `chunks.parquet` and `embeddings.npy` in `rag/{corpus_version}/`; no vector database. Agents reach it through the `search_guidance` MCP tool. See [Section 5.5](#55-llm-integration-strategy).
7. **LLM workflows.** A LangGraph router sends each request to the Risk Explainer or the Portfolio Analyst, which read data only through the `loansight-data` MCP server. See [Section 5.5](#55-llm-integration-strategy).
8. **Guardrails.** Question screening before the router, SQL validation before `run_sql`, Pydantic and grounding checks before any answer is returned. See [Section 5.6](#56-guardrails-and-fallbacks).
9. **Human review.** Each release, analysts approve or reject a queue of the 50 highest-ranked hidden-risk loans new to the list (`review_queue_size` in the config); a reason is required to reject. A review records the analyst's judgment and does not change the loan, its score or the list; rejection reasons are read before each retrain. The payment-trouble list needs no approval. Expensive queries need confirmation, and low-confidence answers are labeled.
10. **REST API.** Specified in OpenAPI 3.1 (Swagger): [`docs/api/openapi.yaml`](docs/api/openapi.yaml), browsable at **[loansight-api-docs.vercel.app](https://loansight-api-docs.vercel.app)**. It covers 13 endpoints with their parameters, request and response schemas, and error codes: loan lookup (`/loans/{loan_id}`), the two lists (`/watchlist`, `/watchlist/summary`, `/watchlist/movement`), the review queue and reviews (`/review-queue`, `/watchlist/{loan_id}/review`), the agents (`/explain`, `/ask`), portfolio and fairness summaries, releases, the model registry and `/health`. Every call except `/health` needs the `X-API-Key` header. Once the API runs, FastAPI serves the same contract as interactive Swagger UI at `/docs`, and a test checks that the generated `/openapi.json` matches this file.

11. **Front-end application (Streamlit).** Wireframes for every page are below the list.
    - **Find a loan:** a loan ID box in the top bar of every page that opens Loan detail for any loan, listed or not. The search boxes inside the list pages are labeled "Filter this list" so the two are not confused
    - **Release selector:** replay any release from March 2022 to June 2025 (outcomes known), September 2025 to March 2026 (outcomes so far), or June 2026 (live)
    - **Payment-trouble list:** counts by tier with change since the previous release; a movement table (tier at the previous release × tier now, off the list, defaulted, paid off); counts by state, acquisition year, channel, purpose or metro; clicking a count lists those loans (100 per page, CSV for all) with the rule that fired and, for past releases, a **What happened** column (defaulted, still paying, prepaid)
    - **Hidden-risk list:** the review queue of 50 loans, each with its probability and main drivers, and approve and reject actions (a reason is required to reject); the full watch list by group with loan search and CSV download; the same What happened column
    - **Loan detail:** score history, payment and forbearance history, reasons and the Risk Explainer's explanation; the review panel for loans in the review queue
    - **Portfolio dashboard:** default rates and score distributions by acquisition year, state and metro
    - **Fairness view:** flag rates and precision of both lists across states and HMDA metro groups, with the limits of metro-level data stated on the page
    - **Ask LoanSight:** chat with the Portfolio Analyst agent, showing the SQL and data behind each answer
    - **Releases and model:** every release with its outcome status, the model version that scored it and the champion-check result, plus the 14-release design check (model vs risk points per release)

    **Wireframes.** Layout and content, not visual design. Blue tags name the API endpoint behind each part; dashed boxes are other states of the same page; values in [brackets] are placeholders the pipeline fills in.

    <details><summary>Payment-trouble list</summary>

    ![Payment-trouble list wireframe](docs/wireframes/payment-trouble.png)

    </details>

    <details><summary>Hidden-risk list</summary>

    ![Hidden-risk list wireframe](docs/wireframes/hidden-risk.png)

    </details>

    <details><summary>Loan detail</summary>

    ![Loan detail wireframe](docs/wireframes/loan-detail.png)

    </details>

    <details><summary>Portfolio dashboard</summary>

    ![Portfolio dashboard wireframe](docs/wireframes/portfolio.png)

    </details>

    <details><summary>Fairness view</summary>

    ![Fairness view wireframe](docs/wireframes/fairness.png)

    </details>

    <details><summary>Ask LoanSight</summary>

    ![Ask LoanSight wireframe](docs/wireframes/ask-loansight.png)

    </details>

    <details><summary>Releases and model</summary>

    ![Releases and model wireframe](docs/wireframes/releases-and-model.png)

    </details>

### 5.4 Data processing and transformation

**Batch, not stream.** Fannie Mae publishes quarterly and HMDA annually. Each release re-delivers every acquisition quarter with its full history, plus one new acquisition quarter. The pipeline downloads them all but writes only what is new: the new loan-months in `fannie_performance` and the new loans in `fannie_origination`, so silver grows by about three months of data per release.

**Fannie Mae corrections.** Each release re-sends every past month, so for each acquisition quarter the pipeline compares the past months against silver in two ways: the row count per month (catches loans added or dropped) and a fingerprint per month, a combined hash of every row (catches changed values with the same row count, such as a revised delinquency status or forbearance flags filled in for earlier months). It also checks that the new months are exactly the next quarter, with no gaps, and that every loan active in the last loaded month either continues or exits with a zero-balance code. Small corrections rewrite that quarter in silver and are listed in the manifest; a missing quarter, vanished loans, or more than 1% of past rows changed stops the run for a person to look, because that is more likely a bad file than a correction.

**What a correction changes downstream.** Gold snapshots, flags, scores and lists stay as they were built: each records what the pipeline knew at that release, which is what the replay should show, and they are kept in gold so a past list can always be shown exactly as it was. Outcomes are recalculated from the corrected silver, so the What happened column uses the corrected history. The one exception is the first backfill, which builds every past release from the data as delivered today (Pipeline orchestration, Backfill).

**Data engineering challenges.** The values in the files are clean (Section 5.8); the structure is not. The pipeline has to:

- **Handle layout changes:** files have no header row, and the layout has changed between releases (114 fields in the files, 118 positions in the current glossary). The pipeline keeps a list of known layouts in the repository (`layouts.yaml`): for each version, the field count, the glossary date it comes from, and the mapping from field positions to column names. Today it has one entry, 114 fields from the November 2026 glossary; no code hard-codes 114. Each file's field count picks its layout, and a count with no match stops the load until a person adds the new layout. The Fannie Mae API does not report the layout (it only returns download links), so a weekly `watch_glossary` task downloads Fannie Mae's Glossary and File Layout document and warns the team when its checksum changes, so a new layout can be mapped before the files change. A layout that reorders fields but keeps the same count would pass the field-count check; the value-range checks catch it (for example, credit scores outside 300–850).
- **Type the fields:** blanks that mean "not applicable" in some fields and "unknown" in others, `MMYYYY` dates, and MSA `00000` for non-metro loans. Category fields keep Fannie Mae's codes; the app shows their text from `code_labels`.
- **Turn monthly rows into release snapshots:** hundreds of millions of loan-month rows become one row per active loan per release, with payment-history features as of that release and a 12-month forward label.
- **Keep every feature point-in-time:** no feature may use a month after the release. The prototype checks this by blanking all later months and confirming the features are identical (Section 5.8); `dq_gold` repeats the check on a sample of loans every release.
- **Handle forbearance:** delinquency during an approved forbearance is not a default, and the forbearance field's coverage changes over time (it is blank throughout 2019).
- **Match metros to HMDA by year:** HMDA is never joined to a loan, only summarized by metro and year for the fairness report. Metro definitions change between years, so the match uses each year's metro list, with the state as a fallback.

**Formats and storage**

| Layer | Format | Key tables |
|---|---|---|
| **Bronze** (S3) | Original zip and CSV, as downloaded; Fannie Mae zips kept only for the latest release (lifecycle rule, about 100 days) | `bronze/fannie_mae/zip/{release}/{yyyyQq}.zip`, `bronze/hmda/{year}.csv` |
| **Silver** (S3 Parquet, partitioned by acquisition year and quarter, sorted by loan ID) | Typed and cleaned, all loans, category fields kept as Fannie Mae's codes; one copy that grows by appending each release's new rows | `fannie_origination` (1 row per loan), `fannie_performance` (1 row per loan-month), `hmda_clean` |
| **Gold** (S3 Parquet, partitioned by release, sorted by loan ID; every column below, in Gold table design) | Analysis-ready; one snapshot per quarter-end, built once and not changed afterwards (outcomes are kept in their own table because they become known later) | `loan_snapshots` (1 row per active loan per release: features as of that release), `loan_outcomes` (1 row per loan per release: whether it defaulted in the next 12 months, marked `so_far` until the window closes and `complete` after), `loan_flags` (payment-trouble flag and tier per loan per release), `loan_scores` (model probability per loan per release, with model version), `watchlist` (both lists and the review queue; analysts' review decisions are stored by the API in SQLite, not here), `list_movement` (how payment-trouble loans moved since the previous release), `model_registry` (one row per retrain: training releases, calibration result, whether it replaced the current model), `hmda_context` (metro × year), `fairness_report` (per release) |

Every release has a manifest (`manifests/{release}.json`) recording, for each quarter, its file name, size, checksum, row count and check results, plus the months changed by corrections and the model version.

**Retention.** Silver and gold both grow each release: silver by the new loan-months, gold by one new partition per table (about 11 million `loan_snapshots` rows per release with every loan). Gold holds the history the app shows. The latest bronze zips are enough to re-run the latest processing if something breaks; older zips and raw Parquet copies would only be near-duplicates of silver.

**Embedding generation.** Only the guidance text is embedded; loan data is queried with SQL, never embedded. The `rag_refresh` task hashes the Selling Guide, Servicing Guide and glossary, splits changed sections into passages of about 220 words with 40 words of overlap, and embeds them with `BAAI/bge-small-en-v1.5` (fastembed, on CPU) in a batch job. Unchanged passages reuse their stored embeddings, keyed by content hash. The output is `chunks.parquet` and `embeddings.npy` under `rag/{corpus_version}/` in S3, and `rag/current.json` points to the latest version. Questions are embedded with the same model at query time. Retrieval is covered in [Section 5.5](#55-llm-integration-strategy).

#### Gold table design

**Shared rules for every gold table**

- **Grain.** Loan tables have one row per `loan_id` × `release_month`. `release_month` is the last month of data in a release, always a quarter-end (stored as the first day of that month, shown as `YYYY-MM`). Every loan table is partitioned by `release_month` (`gold/{table}/release=YYYY-MM/`).
- **Point in time.** A row for release month *t* uses only data from months up to *t* (see the point-in-time rule below). Only `loan_outcomes` looks past *t*.
- **Written once.** Each release's partition is written once and not changed, except `loan_outcomes`, which is updated as 12-month windows close or Fannie Mae corrects past months.
- **Sorted by loan ID.** Inside each partition, rows are sorted by `loan_id` (silver `fannie_performance` by `loan_id`, then month). Parquet keeps the smallest and largest value of each chunk of rows, so a lookup of one loan reads only the chunk that can hold it instead of the whole partition. This is what makes Find a loan fast for loans that are not on a list.
- **Codes, not labels.** Categorical columns keep Fannie Mae's codes (for example `loan_purpose = 'C'`). The model uses the codes; the app shows text from the `code_labels` table in the serving file. One shared module under `code/` holds the label and feature logic, so the pipeline and the notebooks cannot drift apart.
- **No people data.** Fannie Mae publishes no names or addresses. HMDA data stays in `hmda_context` and `fairness_report` and is never joined to a loan row.

| Table | One row per | Written by (task) | Owner |
|---|---|---|---|
| `loan_snapshots` | active loan not in default × release | `build_snapshot` | Julio |
| `loan_outcomes` | `loan_snapshots` row | `update_outcomes` | Julio |
| `loan_flags` | `loan_snapshots` row | `rules_and_tiers` | Julio |
| `loan_scores` | loan with a clean payment record × release | `score_clean_loans` | Kahan |
| `watchlist` | loan on either list × release | `build_watchlist` | Kahan |
| `list_movement` | release × tier at previous release × status now | `build_watchlist` | Kahan |
| `model_registry` | retrain | `retrain_model`, `champion_check` | Kahan |
| `hmda_context` | metro × HMDA year | `hmda_annual` | Julio |
| `fairness_report` | release × list × group | `fairness_report` | Kahan |

**`loan_snapshots`**: every loan that is active (no zero-balance code) and not in default at month *t*, described as of *t*. Field numbers and model input names are in the [behavioral model spec](docs/behavioral_model_spec.md), Section 4.

| Group | Column | Type | Meaning |
|---|---|---|---|
| Keys | `loan_id` | string | Fannie Mae loan identifier |
| | `release_month` | date | Release the row belongs to (partition) |
| | `acquisition_quarter` | string | Quarter Fannie Mae acquired the loan, for example `2019Q1` |
| | `property_state` | string | Two-letter state code |
| | `msa` | string | Metropolitan statistical area code (`00000` if none) |
| Origination (same at every release) | `credit_score` | int | Lower of borrower and co-borrower credit score |
| | `has_co_borrower` | bool | Co-borrower credit score is filled |
| | `num_borrowers` | int | Number of borrowers |
| | `orig_ltv` | int | Loan-to-value at origination, % |
| | `orig_cltv` | int | Combined loan-to-value at origination, % |
| | `dti` | int | Debt-to-income at origination, % |
| | `orig_interest_rate` | decimal | Interest rate at origination, % |
| | `orig_upb` | decimal | Loan amount at origination, $ |
| | `orig_loan_term` | int | Term in months |
| | `loan_purpose` | code | Purchase, cash-out refinance, other refinance |
| | `occupancy_status` | code | Principal residence, second home, investor |
| | `property_type` | code | Single-family, condo, co-op, manufactured, PUD |
| | `num_units` | int | Units in the property (1–4) |
| | `first_time_homebuyer` | code | Y or N |
| | `channel` | code | Retail, broker, correspondent |
| | `special_eligibility` | code | Special eligibility program (for example HomeReady) |
| | `mi_pct` | decimal | Mortgage insurance coverage, %; blank stored as 0 |
| | `high_balance` | bool | High-balance loan indicator |
| Payment behavior (months up to *t*) | `months_delinquent_now` | int | Payments behind in month *t* (0 = current) |
| | `late_months_6m` | int | Months 30+ days late in the last 6 months |
| | `late_months_12m` | int | Months 30+ days late in the last 12 months |
| | `ever_late_3y` | bool | Any month 30+ days late in the last 36 months |
| | `months_since_last_late` | int | Months since the last late month, capped at 36 |
| Assistance and changes | `in_forbearance_now` | bool | In forbearance in month *t* |
| | `forbearance_6m` | bool | In forbearance in any of the last 6 months |
| | `ever_forbearance_3y` | bool | In forbearance in any of the last 36 months |
| | `months_since_forbearance` | int | Months since the last forbearance month, capped at 36 |
| | `modified` | bool | Loan has been modified |
| Status at *t* | `loan_age` | int | Months since the first payment |
| | `current_interest_rate` | decimal | Interest rate in month *t*, % |
| | `rate_change` | decimal | Current minus original rate, percentage points |
| | `current_upb` | decimal | Unpaid balance in month *t*, $ (shown in the app and summed in `portfolio_summary`; not a model input) |

**`loan_outcomes`**: what happened in the 12 months after each snapshot. This is the label, kept apart from the snapshot because it becomes known later.

| Column | Type | Meaning |
|---|---|---|
| `loan_id`, `release_month` | string, date | Same keys as the snapshot row |
| `default_next_12m` | bool | Defaulted in months *t*+1 to *t*+12 (definition below). While the window is open, true only if it has already defaulted |
| `default_month` | date | First month of default in the window; null if none |
| `outcome` | string | `defaulted`, `prepaid` (zero-balance code 01), `other_exit` (any other zero-balance code that is not a default), or `active` |
| `outcome_month` | date | Month of default or exit; null if `active` |
| `months_observed` | int | Months of the window with data so far (0–12) |
| `outcome_status` | string | `so_far` while `months_observed` < 12, `complete` after |
| `updated_release` | date | Release whose data last changed this row |

**`loan_flags`**: the payment-trouble rules for every snapshot row (rules R1 to R4 and R9 from [notebook 07](notebooks/07_rules_baseline.ipynb)).

| Column | Type | Meaning |
|---|---|---|
| `loan_id`, `release_month` | string, date | Keys |
| `r1_30dpd` | bool | 30+ days late now |
| `r2_60dpd` | bool | 60+ days late now |
| `r3_late_12m` | bool | 30+ days late in any of the last 12 months, including now |
| `r4_forbearance_6m` | bool | In forbearance now or in any of the last 6 months |
| `payment_trouble` | bool | R9 = R1 or R3 or R4. True puts the loan on the payment-trouble list; false makes it a loan with a clean payment record, which the model scores |
| `tier` | int | 1–4 (table below); null when `payment_trouble` is false |
| `tier_reason` | string | Plain words for the app, for example "30 days late now; late 3 of the last 12 months" |
| `rules_version` | string | Version of the rule definitions |

**`loan_scores`**: the hidden-risk score for every loan with a clean payment record (`payment_trouble` = false).

| Column | Type | Meaning |
|---|---|---|
| `loan_id`, `release_month` | string, date | Keys |
| `model_version` | string | Model that scored the row (matches `model_registry`) |
| `scorer` | string | `model`, or `risk_points` when the model lost the champion check and the fallback ranks the list |
| `pd_raw` | decimal | Model probability before calibration |
| `pd_calibrated` | decimal | Probability of default in the next 12 months after calibration |
| `risk_points` | int | 0–3: one point each for credit score under 660, DTI over 45%, LTV over 95% |
| `rank_in_clean` | int | Rank among this release's loans with clean payment records (1 = riskiest), by the active `scorer` |
| `percentile` | decimal | `rank_in_clean` as a share of those loans |
| `top_drivers` | list of (feature, contribution) | The three largest coefficient × standardized value terms for this loan |

**`watchlist`**: the two lists the analysts see. Review decisions are not stored here: the API keeps them in SQLite (Section 5.3).

| Column | Type | Meaning |
|---|---|---|
| `loan_id`, `release_month` | string, date | Keys |
| `list` | string | `trouble` (every loan with `payment_trouble`) or `hidden` (top 0.5% of `rank_in_clean`) |
| `rank` | int | Order in the list: trouble by tier, most recent late payment, then lowest credit score; hidden by `rank_in_clean` |
| `tier` | int | Trouble list only |
| `pd_calibrated` | decimal | Hidden list only, when `scorer` = `model` |
| `reason` | string | `tier_reason` for the trouble list; the top driver in plain words for the hidden list |
| `previous_list`, `previous_rank` | string, int | Where the loan was at the previous release; null if it was on neither list |
| `change_since_previous` | string | `new`, `moved_up`, `moved_down`, `same`, or `switched_list` |
| `in_review_queue` | bool | Hidden list only: one of the `review_queue_size` (50) highest-ranked loans new to the list this release |
| `queue_rank` | int | 1–50 within the review queue; null otherwise |

**`list_movement`**: how payment-trouble loans moved since the previous release, for the movement table on the payment-trouble page. Built from this release's and the previous release's `loan_flags`, plus why a loan is no longer in the snapshot.

| Column | Type | Meaning |
|---|---|---|
| `release_month` | date | Release *t* |
| `from_status` | string | At the previous release: `not_listed`, `tier_1` … `tier_4` |
| `to_status` | string | At *t*: `tier_1` … `tier_4`, `off_list` (still active, clean payment record), `defaulted` (in default, so not in the snapshot), or `exited` (paid off or other zero-balance code) |
| `loans` | int | Number of loans |
| `upb` | decimal | Their unpaid balance at the previous release, $ |

**`model_registry`**: one row per retrain, whether or not the new model was promoted.

| Column | Type | Meaning |
|---|---|---|
| `model_version` | string | For example `2026-06_r1` |
| `trained_at` | timestamp | When the fit ran |
| `train_releases` | list of dates | The eight training releases |
| `holdout_release` | date | Release used for calibration and the champion check |
| `train_rows`, `train_loans` | int | Size of the 1-in-8 training sample |
| `c_value` | decimal | Regularization strength chosen |
| `feature_list` | list of strings | Inputs used, including the category levels seen in training |
| `calib_a`, `calib_b` | decimal | Platt calibration parameters |
| `holdout_top_rate_model` | decimal | Default rate in the top 0.5% by this model on the held-out release |
| `holdout_top_rate_current` | decimal | The same for the model in use |
| `holdout_top_rate_points` | decimal | The same for the risk-points ranking |
| `holdout_pr_auc` | decimal | PR-AUC on the held-out release |
| `calib_mean_pred`, `calib_actual` | decimal | Mean predicted probability and actual default rate on the held-out release |
| `promoted` | bool | Replaced the model in use |
| `decision` | string | `promoted`, `kept_current`, or `fallback_risk_points`, with the reason |
| `artifact_path` | string | `s3://…/models/{model_version}/` |
| `code_commit` | string | Git commit of the training code |

**`hmda_context`**: HMDA applications per metro and year, for the fairness view only.

| Column | Type | Meaning |
|---|---|---|
| `msa`, `hmda_year` | string, int | Keys |
| `applications`, `originations`, `denials` | int | Counts of conventional home-purchase and refinance applications |
| `denial_rate` | decimal | `denials` / `applications` |
| `minority_share` | decimal | Share of applications from minority applicants |
| `minority_band` | string | `low`, `middle` or `high` (thirds of metros by `minority_share` in that year) |

**`fairness_report`**: how the lists fall across states and metro groups. Aggregates only; never a model input.

| Column | Type | Meaning |
|---|---|---|
| `release_month`, `list` | date, string | Keys |
| `group_type` | string | `state` or `hmda_band` |
| `group_value` | string | State code, or `low` / `middle` / `high` |
| `hmda_year` | int | HMDA year used for the band (latest available at the release) |
| `active_loans`, `flagged_loans` | int | Loans in the group, and loans on the list |
| `flag_rate` | decimal | `flagged_loans` / `active_loans` |
| `precision` | decimal | Share of flagged loans that defaulted in the next 12 months; null until outcomes are complete |
| `mean_pd`, `actual_rate` | decimal | Hidden list only: mean predicted probability and actual default rate, for calibration by group |
| `outcome_status` | string | `so_far` or `complete` |

**Serving tables** (built by `export_serving` into `loansight.duckdb`; Section 5.5). `watchlist`, `list_movement`, `fairness_report`, `model_registry` and the `loan_flags` rows for the payment-trouble list are copied as they are. Five more are built from gold and silver:

| Table | One row per | Columns |
|---|---|---|
| `listed_loans` | loan × release, loans on either list | All `loan_snapshots` columns, the `loan_flags` columns, `pd_calibrated`, `scorer` and `top_drivers` from `loan_scores`, and `default_next_12m`, `outcome`, `outcome_status` from `loan_outcomes` |
| `loan_history` | loan × month, stored once per month (not repeated for each release), for every loan on either list at any served release, from 36 months before its first listing | `loan_id`, `month`, `months_delinquent`, `in_forbearance`, `modified`, `current_upb`, `current_interest_rate` (from silver) |
| `portfolio_summary` | release × acquisition year × state × metro | `active_loans`, `total_upb`, `trouble_loans`, `hidden_loans`, `loans_by_tier` (1–4), `defaults_next_12m`, `default_rate`, `outcome_status`, `pd_p50`, `pd_p90`, `pd_p99` |
| `code_labels` | field × code | `field`, `code`, `label` (text the app shows for each code) |
| `loan_index` | loan (every loan acquired from 2019 Q1 onward, about 15 million) | `loan_id`, `acquisition_quarter`, `first_release`, `last_release` (last release where the loan is in `loan_snapshots`), `final_outcome` (`active`, `defaulted`, `prepaid`, `other_exit`), `outcome_month`. About 0.2 GB. Lets Find a loan go straight to the right partition, or report a loan that has left the book or never existed |


#### Labels, rules and the model

**Default and label.** A loan is in **default** when it is 90 or more days delinquent (field 40 ≥ 3) in a month not under forbearance (field 102 ≠ F), or ends with a default zero-balance code (02, 03, 09, 15). Each release has data up to some month *t*; in training, a snapshot at each quarter-end month stands in for a past release. For each loan that is active and **not already in default** in month *t*, the label is 1 if it defaults in months *t*+1 to *t*+12, else 0. A loan that prepays inside the window without defaulting is 0. Loans that defaulted earlier and cured are eligible again.

**Point-in-time rule.** Every input for release month *t* must have been known by month *t*. Fields that are only filled at or after a default or exit (zero-balance code and dates, foreclosure and disposition dates, last paid installment date, losses and write-offs) are used for labels, never as inputs.

**The payment-trouble rule and tiers.** A loan has payment trouble (rule R9) if it is 30+ days late now, was late in any of the last 12 months, or is in forbearance now or was in the last 6 months. Each loan gets the first tier whose condition it meets. Within a tier, loans are ordered by most recent late payment, then by lowest credit score. The shares and default rates below are from the 2024 test (notebook 09, 20% sample):

| Tier | Condition | Share of the list | Default in next 12 months (2024 test) |
|---|---|---|---|
| 1 | 60+ days late now | 8% | 66% |
| 2 | 30 days late now | 22% | 21% |
| 3 | In forbearance now or in the last 6 months | 2% | 14% |
| 4 | Current now, late in the last 12 months | 68% | 6% |

**The hidden-risk model.** A logistic regression on origination features, payment history, loan age and rate change (full list in the [behavioral model spec](docs/behavioral_model_spec.md), Section 4). It is fit on every eligible loan in the training releases, with or without payment trouble, but only its ranking of loans with a clean payment record is used; for those loans the payment-history inputs are mostly zero. To keep each refit fast, the fit uses a fixed 1-in-8 sample of loans (chosen by an MD5 hash of the loan ID, so a loan's rows stay together and the default rate is unchanged), as in notebook 09; calibration, the champion check and scoring use every loan.

**Retraining each release.**

1. **Training window:** the 8 most recent releases (2 years) whose 12-month outcomes are complete, excluding the most recent complete release, which is held out. This is the design tested on 2024 (train on 2021–2022 releases, hold out March 2023).
2. **Fit and calibrate:** fit with C = 0.01, 0.1 and 1.0, keep the C with the best PR-AUC on the held-out release, then calibrate its probabilities on the held-out release (Platt scaling).
3. **Champion and challenger:** the refit replaces the current model only if it does at least as well on the held-out release (default rate in the top 0.5% of loans with clean payment records), and only if it beats the risk-points ranking there (Section 5.7). Otherwise the current model keeps scoring, as long as it still beats risk points on the held-out release. If neither does, the hidden-risk list for that release is ranked by risk points, and the app says so.
4. **Score and record** every loan with a clean payment record, storing the model version with each score.

For the live June 2026 release, the latest release with a complete outcome is June 2025, so it is the held-out release and training uses the eight releases from June 2023 to March 2025. Every served release (March 2022 to the live release) is scored by the model that would have been in use at the time. March 2022 is the first release with eight earlier releases of complete outcomes in our data, since our loans start in 2019. Training for a release uses the releases from 15 to 36 months before it, so every release up to March 2023 trains on 2019 and early 2020 releases, whose outcome windows include the 2020 shock (Finding 2).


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
    E --> T2["Tool: search_guidance (RAG) via MCP"]
    P --> T3["Tool: plan_sql"]
    T3 --> V["SQL validator"]
    V -->|"valid"| T4["Tool: run_sql via MCP"]
    V -->|"invalid, retry ≤ 2"| T3
    T1 & T2 & T4 --> G2["Output guardrail<br/>schema + grounding"]
    G2 --> O["Response"]
    G2 -->|"low confidence"| H["Flag for human review"]
```

#### Where the agents run

Everything runs in one Docker container on the API EC2 instance. The agents never read S3 or the raw files; they reach data only through the MCP server's six read-only tools. (The proof of concept's `score_loan` tool, which scored a what-if loan profile on the spot, is not in the final version: every score comes from the quarterly pipeline run and is stored with its model version.)

```mermaid
flowchart LR
    UI["Streamlit app"] -->|HTTPS| C["Caddy"]
    subgraph EC2["API EC2 (t3.medium)"]
        C --> F["FastAPI"]
        subgraph CT["Docker container"]
            F --> LG["LangGraph graph<br/>router · Risk Explainer · Portfolio Analyst"]
            LG -->|"MCP client (stdio)"| M["MCP server<br/>loansight-data"]
            M -->|"read-only"| DB[("loansight.duckdb<br/>lists and summaries")]
            M --> VS[("Guide passages (92)<br/>chunks.parquet + embeddings.npy")]
            F --> SQ[("SQLite<br/>reviews, llm_calls")]
        end
    end
    LG -->|"LiteLLM Router<br/>llm-small, llm-large"| GQ["Groq (default)<br/>OpenRouter (fallback)"]
    S3[("S3 serving/ and rag/")] -.->|"pulled when<br/>current.json changes"| DB & VS
    M -->|"read-only, chat questions<br/>that need every loan"| GOLD[("S3 gold/<br/>full tables, all loans")]
```

- **FastAPI** receives `/explain` and `/ask`, runs the LangGraph graph, and writes every LLM call to `llm_calls` in SQLite. After each review decision it copies the SQLite file to S3 (Section 5.3, Pipeline orchestration).
- **The MCP server** (`loansight-data`, Python MCP SDK) is started by FastAPI as a child process and talks to it over stdio. It is the only code that opens the DuckDB file or the guidance index. The SQL validator lives inside it, so no agent prompt can get around it.
- **The data files** come from the pipeline. `export_serving` writes `serving/{release}/loansight.duckdb`, and `rag_refresh` writes the guide passages and their embeddings to `rag/{corpus_version}/`, then updates `rag/current.json`. The API checks `serving/current.json` every 15 minutes, downloads a new release to local disk, and switches to it between requests.

#### What data the agents can see

The agents read two kinds of data, both read-only. Neither contains names or addresses (Fannie Mae publishes none) or HMDA demographic data.

**1. The serving file** (`loansight.duckdb`, downloaded to the API instance's disk each release). It holds only what the pages need, so they load fast: the lists, the rows for listed loans only, and summary tables, for every served release (March 2022 to the live release). With every loan this is about 9 million list rows (about 450,000 listed loans per release over 18 releases) and an estimated 1–2 GB file. A page for release *t* reads the 36 months before *t* from `loan_history`, which stores each loan-month once, so a loan that stays on the list for several releases does not repeat its history.

**Size check.** M2 measures the file on one full release. The API disk (30 GB) holds the live file and the previous one, and DuckDB reads from disk, so 4 GiB of memory is enough. If the file grows past 5 GB, the serving file keeps list rows only for the latest 4 releases, and pages for older releases read S3 gold instead (seconds rather than under a second).

Full column lists are in Section 5.4 (Gold table design).

| Table | One row per | Main columns |
|---|---|---|
| `watchlist` | loan × release × list | `list` (`trouble` or `hidden`), `rank`, `change_since_previous`, `in_review_queue` |
| `list_movement` | release × previous status × status now | Loan counts and balance moving between tiers, off the list, into default or paid off |
| `loan_flags` | loan × release (loans on the payment-trouble list) | `r1_30dpd` to `r4_forbearance_6m`, `tier`, `tier_reason` |
| `listed_loans` | loan × release (loans on either list) | The `loan_snapshots` and `loan_flags` columns, `pd_calibrated` and `top_drivers` (three largest coefficient × standardized value terms) for hidden-risk loans, and the outcome so far |
| `loan_history` | loan × month (loans on either list), each month stored once | `months_delinquent`, `in_forbearance`, `modified`, from 36 months before the loan's first listing |
| `portfolio_summary` | release × acquisition year × state × metro | Active loans, loans on each list, default rate (where outcomes are known), score distribution |
| `fairness_report` | release × list × group | Flag rate and precision by state and by HMDA metro group (aggregates only) |
| `model_registry` | retrain | Training releases, held-out release, `C`, held-out results, promoted or not |
| `code_labels` | field × code | Text the app shows for each Fannie Mae code |
| `loan_index` | loan (every loan, about 15 million) | Acquisition quarter, first and last release, final outcome: where to find any loan |

**2. The full tables in S3** (`gold/`, Parquet). Every active loan at every release: `loan_snapshots`, `loan_outcomes` and `loan_scores`. DuckDB on the API instance reads them directly from S3 (its `httpfs` extension), reading only the release and columns a query needs. These queries take seconds rather than milliseconds, so they are used only by chat questions that need every loan (for example, a default rate by state across the whole book) and by `get_loan` for a loan that is not on either list.

`hmda_context` is not in the serving file, and the API instance's IAM role is denied `gold/hmda_context/`, so no agent can join metro demographics to an individual loan. Review decisions stay in SQLite and are not visible to the agents.

The guidance index holds passages from the Fannie Mae guides (92 passages today), split at section headings into chunks of about 220 words with 40 words of overlap. Each passage carries `doc`, `section_id`, `title`, `url`, `topics` and a content hash. Passages are embedded with `BAAI/bge-small-en-v1.5` (fastembed, runs on CPU), both in `rag_refresh` and at query time; unchanged passages reuse their stored embeddings. The agents reach the index only through the MCP server's `search_guidance` tool, which embeds the question and returns the closest passages by cosine similarity, optionally only those with the requested topics.

#### MCP server tools

| Tool | Input | Output | What it does |
|---|---|---|---|
| `get_loan` | `loan_id`, `release` (default: live) | `LoanFacts`: snapshot columns, flag and tier or probability and `top_drivers`, outcome so far, 36-month `loan_history` | Fixed, parameterized queries. No SQL from the model. Reads the serving file for listed loans. For any other loan, looks up `loan_index`, then reads only that loan's rows from the full tables in S3 (snapshot, score, outcome) and from silver for its 36-month history; about 1–3 seconds. |
| `search_guidance` | `query`, `k` (default 4, max 8), `topics` (optional filter, for example `dti`, `ltv`, `mortgage_insurance`, `delinquency`, `forbearance`, `workout`) | List of `{doc, section, page, text, score}` | Embeds the query and returns the `k` nearest passages from the Selling Guide, Servicing Guide and glossary |
| `list_tables` | none | Each allowed table with a description and row count | Lets the agent see what data exists |
| `describe_table` | `table` | That table's columns: type, description, example values for coded columns | Lets the agent check a table before writing SQL |
| `schema_overview` | none | All allowed tables and columns in one call | Used once per release to build the Portfolio Analyst's schema prompt |
| `run_sql` | `sql` | `{columns, rows, row_count, truncated, sql_executed}` or `{error, message}` | Validates with `sqlglot` (single `SELECT`, allowed tables only: the serving tables and the three full tables in S3, `LIMIT` ≤ 200 added if missing), checks the estimated row count with `EXPLAIN`, runs on a read-only connection with a 10-second timeout |

#### Agent inputs and outputs

| Agent | Called by | Input | Tools | Output (Pydantic) |
|---|---|---|---|---|
| **Router** (`llm-small`) | `POST /ask` | The analyst's question | none | `RouteDecision{route: analyst \| explainer \| out_of_scope, confidence, reason}` (skipped when the question names a loan) |
| **Risk Explainer** (`llm-large`) | `POST /explain`, or the router | `loan_id`, `release` | `get_loan`, `search_guidance` | `FlagExplanation{loan_id, release, data_as_of, list, reason, tier?, pd_calibrated?, top_drivers[], narrative, driver_explanations[{feature, explanation, citation_ids[]}], caveats, template}` |
| **Portfolio Analyst** (`llm-large`) | The router | Question, `release` | `schema_overview`, `list_tables`, `describe_table`, `run_sql` | `SQLPlan{sql, rationale}`, then `Narrative{answer, caveats}` over the returned rows |

**What the API returns.** FastAPI wraps every agent result in one response shape (full schema in [`docs/api/openapi.yaml`](docs/api/openapi.yaml)): `trace_id` (links to the request's rows in `llm_calls`), `status` (`answered`, `fallback`, `needs_confirmation`, `refused` or `error`), `release` and `data_version`, `answer`, `grounded`, `fallback_used`, `confidence`, `needs_review`, `warnings`, `usage` (calls, tokens, cache hits, cost) and `latency_ms`. `/ask` adds `route`, `sql`, `columns`, `rows`, `row_count`, `truncated`, and, for an expensive query, `estimated_rows` and `confirm_token`; `/explain` (and `/ask` when it routes to the Risk Explainer) adds the `FlagExplanation` and its `citations` (`chunk_id`, `doc`, `section_id`, `title`, `url`). A fallback is still a 200 response, with `status: fallback`, so the app always has something to show.

**Risk Explainer, step by step.** Only step 3 uses the LLM.

```mermaid
sequenceDiagram
    participant UI as Streamlit
    participant API as FastAPI
    participant RE as Risk Explainer
    participant MCP as MCP server
    participant LLM as LiteLLM (llm-large)
    UI->>API: POST /explain {loan_id, release}
    API->>RE: start graph
    RE->>MCP: get_loan(loan_id, release)
    MCP-->>RE: LoanFacts (flag or score, drivers, 36-month history)
    Note over RE: build the search query from the facts,<br/>e.g. tier 2 → "30 days delinquent, workout options"
    RE->>MCP: search_guidance(query, topics)
    MCP-->>RE: 4 passages with doc, section, page
    RE->>LLM: facts + passages + output schema
    LLM-->>RE: FlagExplanation (JSON)
    Note over RE: output guardrail: schema valid,<br/>every number appears in LoanFacts,<br/>every citation is one of the 4 passages
    RE-->>API: FlagExplanation
    API-->>UI: 200 + ExplainResponse
```

The search query is built by code from the flag, not by the LLM: the payment-trouble list searches the Servicing Guide for the tier (delinquency, forbearance, workout options), and the hidden-risk list searches the Selling Guide for the top driver (for example, DTI limits, or mortgage insurance above 80% LTV).

**Portfolio Analyst, step by step.**

```mermaid
sequenceDiagram
    participant UI as Streamlit
    participant API as FastAPI
    participant R as Router (llm-small)
    participant PA as Portfolio Analyst
    participant MCP as MCP server
    participant LLM as LiteLLM (llm-large)
    UI->>API: POST /ask {question, release}
    API->>R: question
    R-->>API: Route = analyze
    API->>PA: start graph
    PA->>MCP: schema_overview()
    MCP-->>PA: tables and columns (cached per release)
    PA->>LLM: schema + examples + question
    LLM-->>PA: SQL
    PA->>MCP: run_sql(sql)
    alt validation or execution error
        MCP-->>PA: {error, message}
        PA->>LLM: same prompt + error (at most 2 retries)
    else rows returned
        MCP-->>PA: {columns, rows, row_count}
    end
    PA->>LLM: question + rows
    LLM-->>PA: Narrative
    Note over PA: grounding check: every number in<br/>the answer appears in the rows
    PA-->>API: SQL, rows and Narrative
    API-->>UI: 200 + AskResponse
```

**Shortcuts, rewrites and fallbacks inside the graph**
- **Routing without the LLM when the answer is obvious.** A question that contains a loan ID goes straight to the Risk Explainer, without calling `llm-small`. Only other questions go to the router model. If the router model is unavailable, the question is treated as a data question rather than refused.
- **One rewrite before a fallback.** If a narrative or explanation fails the grounding check (a number not in the tool results, a citation not among the retrieved passages, or decision language), it is sent back to the LLM once with the problems listed. If the rewrite also fails, the agent falls back.
- **Template explanation.** When the LLM is unavailable or both attempts fail, the Risk Explainer builds a short explanation from `LoanFacts` alone: the rule and tier, or the probability and the top 3 drivers in plain words. It is grounded by construction and labeled "template explanation" in the app.
- **Rows sent to the LLM.** The Portfolio Analyst's narrative sees at most the first 50 rows of a result. The app still shows every returned row (up to the 200-row limit).

**LLM calls per request:** `/explain` makes 1 call to `llm-large` (plus 1 rewrite if the output fails validation or grounding). `/ask` makes at most 1 call to `llm-small` (none when the question names a loan) and 2 to `llm-large` (plus up to 2 SQL retries and 1 rewrite). Repeat requests served from the response cache make no call. The token and cost report (Section 10) is built from these counts in `llm_calls`.

**Prompt design**
- System prompts define each agent's role, allowed tools and rules: use only numbers returned by tools, cite retrieved guidance, never infer borrower demographics, and never present a flag or score as a credit decision.
- The Portfolio Analyst prompt includes the gold schema (table and column descriptions) and a few question → SQL examples.
- All agent outputs use Pydantic models, for example `FlagExplanation{list, reason, narrative, driver_explanations[], caveats}`. The class is passed to LiteLLM as `response_format`, so the provider is asked for JSON matching its schema; the reply is then checked with `FlagExplanation.model_validate_json()`. If that fails, the call is repeated once with the validation error in the prompt.
- Static prompt parts (instructions, schema, examples) come first so they can be cached.

**Retrieval-augmented generation.** The Risk Explainer explains each list differently:
- **Payment-trouble list:** the rule that fired, the tier, and the loan's payment and forbearance history, with Servicing Guide passages on delinquency, forbearance and workout options.
- **Hidden-risk list:** the model's main drivers for that loan (coefficient × value), with Selling Guide passages on the relevant underwriting limits (for example, maximum DTI, or mortgage insurance above 80% LTV).

**API usage pattern**
- Every LLM call goes through one LiteLLM `Router`, built from `llm_config.yaml`. Agents ask for `llm-small` or `llm-large`; the config maps each alias to a provider and model.
- The router uses `llm-small`; explanations and SQL planning use `llm-large`.
- Tool calls run in parallel where they are independent (for example, one `search_guidance` call per top driver).
- **Response cache.** Replies are cached in SQLite, keyed by model alias, prompt, output schema and release. The same question on the same release is answered from the cache, and a new release starts a fresh cache.
- **Limits that protect the free tiers.** At most 4 agent requests run at once (others wait), and each request has a 60-second limit, after which it returns its fallback.
- LiteLLM applies a timeout to every LLM call (30 seconds), retries twice with backoff, then falls back to the same model on OpenRouter. MCP tool calls have their own timeouts (MCP server tools, above).
- A LiteLLM success and failure callback writes every call to the `llm_calls` table (model, provider, tokens, latency, cost from `completion_cost()`).

`llm_config.yaml` (default setup). LiteLLM reads the keys from the `GROQ_API_KEY` and `OPENROUTER_API_KEY` environment variables (and `ANTHROPIC_API_KEY` or `OPENAI_API_KEY` if a direct model is used), so none are in the file. To use a direct model, change one line, for example `model: anthropic/<model-id>` or `model: openai/<model-id>`:

```yaml
model_list:
  - model_name: llm-small
    litellm_params: {model: groq/openai/gpt-oss-20b}
  - model_name: llm-large
    litellm_params: {model: groq/openai/gpt-oss-120b}
  - model_name: llm-small-fallback
    litellm_params: {model: openrouter/openai/gpt-oss-20b}
  - model_name: llm-large-fallback
    litellm_params: {model: openrouter/openai/gpt-oss-120b}
router_settings:
  timeout: 30
  num_retries: 2
  fallbacks: [{llm-small: [llm-small-fallback]}, {llm-large: [llm-large-fallback]}]
```

### 5.6 Guardrails and fallbacks

| Layer | Mechanism |
|---|---|
| **Input moderation** | Length limits; prompt-injection pattern detection; topic filter (mortgage and portfolio questions only); requests to infer or use race, ethnicity, sex or other protected characteristics are refused |
| **Output validation and schema enforcement** | Pydantic models for every agent output and API response; invalid outputs are retried once with the validation error, then fall back |
| **SQL safety** | SQL parsed with `sqlglot`: only `SELECT`, approved tables only, mandatory `LIMIT`, query cost estimate; the DuckDB connection is opened read-only on the gold tables |
| **Hallucination detection** | Grounding check: every number in a narrative must appear in the tool results; explanations must cite retrieved sources; unsupported claims fail validation |
| **Toxicity and tone** | Lightweight moderation check on outputs; neutral language required for anything describing borrowers |
| **No credit-decision language** | A pattern check on every narrative and explanation rejects wording such as "approve the loan", "should not lend" or "not creditworthy"; the text is rewritten once, then falls back. Flags and scores are always described as signals for review |
| **Fair-lending safeguard** | Fair lending law applies to servicing, modifications and collections, not just approval, so it covers both lists. Protected attributes and area-level proxies for them (such as metro minority share) are never model inputs. HMDA demographic aggregates are used only in the fairness check (Section 5.7), never as inputs or in agent answers about individual loans |
| **Human approval required** | (1) the hidden-risk review queue (50 loans per release); (2) queries estimated above a cost or row threshold; (3) answers the grader model marks low-confidence |
| **Fallbacks** | LLM timeout or error → retry with backoff → same model on OpenRouter → if still failing, a template explanation built only from the loan's facts (the rule and tier, or the probability and top drivers), labeled as such; for chat, the query results without a narrative, with a clear message. SQL failure → retry → return the generated SQL for manual review. Guidance index unavailable → explanation without citations, labeled as such. Model retrain fails or loses the champion check → the previous model keeps scoring. Pipeline task or data-quality failure → Airflow retries, then alerts; the app keeps serving the last successful release |

### 5.7 Evaluation and testing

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

### 5.8 Proof of concept (data prototyping)

Notebooks: [`notebooks/`](notebooks/README.md). AI service and app prototype: branch [`kahan/ai-service`](https://github.com/codeofduty3/loansight/tree/kahan/ai-service). Notebooks 01–06 cover ingestion and sampling, schema and data quality, the default label, context sources, an earlier origination-only model and EDA. Notebooks 07–09 settle the design of the lists. Original scripts and saved outputs: [`data-prototyping/`](data-prototyping/README.md).

**Completed**

1. **API access.** Registered a Fannie Mae Developer Portal application, obtained OAuth client credentials, and confirmed the token flow. Requests carry the `x-public-access-token` header.
2. **Downloads.** The API returns signed S3 links that expire after about an hour, so each download requests its link immediately before fetching. Files come from the 2026 Q3 release.
3. **Schema mapping.** Mapped positions 1–110 of the November 2026 glossary (118 positions) to typed snake_case columns. Positions 111 to 114 are not used: position 111 is populated in about 6% of 2020 Q1 rows and 112–114 are empty.
4. **Sample (prototype only; the pipeline uses every loan).** Drew a 20% sample of loans per quarter for 2019 through 2024 (24 quarters, 2,930,847 loans) using `hash(loan_id) % 5 = 0` in DuckDB. For 2019–2021, measured sample share is 19.92% to 20.03% per quarter, and no loan appears in two quarters.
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

Out-of-range values (credit score 300–850, LTV 1–200, DTI 0–65): none in the 2019–2021 sample ([notebook 02](notebooks/02_schema_and_data_quality.ipynb)). These checks passing is the expected result for a published dataset; they stay in the pipeline because a layout change or a bad download would show up here first.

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

#### Finding 1: simple payment rules were strong in 2019–2021 ([notebook 07](notebooks/07_rules_baseline.ipynb))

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

#### Finding 2: a model trained on the pandemic year failed on 2021 ([notebook 08](notebooks/08_model_vs_rules.ipynb))

Trained on the 2019 releases (outcomes in 2020) and tested on 2021, the model lost to the rules. At the size of the R9 list, the rule caught 77% of defaults and the model 69%. On loans that were current (not late at the release), the rule's list defaulted at 1.9% and the model's at 1.0%. Calibration was off by more than double (1.23% predicted, 0.51% actual). The model learned from a year when defaults came from borrowers with clean records, and it could not learn forbearance at all, because that field is blank in 2019. **This suggests the training period matters and the model should be retrained on recent data.** It is one example of a shock in the training window; how much it matters in calmer periods is part of the 14-release check.

#### Finding 3: in 2024, the model only tied the rules on loans with payment trouble ([notebook 09](notebooks/09_model_vs_rules_2024.ipynb))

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
- **It is a thin list.** About 1 in 37 loans on it defaults, against about 1 in 7 on the payment-trouble list, and the top 0.5% catches about 6% of this group's defaults. That is why the full list is a watch list, and only a queue of 50 loans per release is reviewed one by one.

#### Finding 5: calibrated probabilities were close in 2024 (notebook 09)

Trained on a normal period and calibrated on March 2023, the model's mean prediction on 2024 is 0.67% against an actual 0.74% (0.49% before calibration). Calibration is a required pipeline step. In the 2021 test it was off by more than double (Finding 2), so how well it holds will be reported for every release.

#### Earlier work: origination-only model and economic features ([notebook 05](notebooks/05_models_and_decision_rule.ipynb))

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

## 6. Project plan and timeline

### 6.1 Milestones

| Milestone | Focus | Owner |
|---|---|---|
| **M1** | Data ingestion: Fannie Mae API DAG, HMDA DAG; bronze layer in S3; manifests and checksums | Julio |
| **M2** | Big-data pipeline: first, measure one full release on the processing instance (time, disk, serving file size against the 5 GB limit in Section 5.5, lookup time for a loan on neither list) and confirm the instance sizes; layout detection and parsing, silver and gold Parquet, the per-release loan table (`loan_snapshots`) with 12-month outcomes, data-quality checks that stop the run; the backfill's load and its snapshots and outcomes for the 29 past releases (Section 5.3, Backfill, steps 1–2), ready by Dec 11 for the 14-release check; export of the serving file with `loan_index` | Julio |
| **M3** | Rules and model: rules engine and tiers; hidden-risk model with quarterly retraining, calibration and champion check; the 14-release check (Section 5.7); the backfill's rules, retraining and scores for every replay release (steps 3–4); review queue and list movement (`build_watchlist`); fairness check | Dany |
| **M4** | LLM and agents, starting from Kahan's prototype (Section 5.8): move model calls to LiteLLM; drop `score_loan` and `/score` (scores come from the pipeline); add the Servicing Guide and glossary to the guidance index; the shared response shape for `/ask` and `/explain` with the template explanation as fallback; MCP server, prompts, guardrails (including the credit-decision language check), response cache and request limits; LLM evaluation | Kahan |
| **M5** | Backend API (FastAPI): the read endpoints over the serving file and the `/ask` and `/explain` endpoints, as specified in [`docs/api/openapi.yaml`](docs/api/openapi.yaml) (spec done and published at https://loansight-api-docs.vercel.app); release switching from `serving/current.json` | Dany / Kahan |
| **M6** | Front end and application (Streamlit), following the [wireframes](docs/wireframes/): Find a loan on every page; summary-first payment-trouble page (tier totals, movement since the previous release, groups, download); hidden-risk page with the 50-loan review queue; loan detail; portfolio dashboard; fairness view; Ask LoanSight; Releases and model page | Dany |
| **M7** | Cloud deployment: Terraform for EC2 (processing and API), S3, IAM, ECR and EventBridge; Streamlit Community Cloud; secrets | Dany / Julio |
| **M8** | Testing and evaluation: unit and integration tests, CI, golden sets, red-team tests | All |
| **M9** | Final polish: update and redeploy the Codelab, video, README, token and cost report | All |

### 6.2 Timeline

| Task | Dec 7 | Dec 8–10 | Dec 11–13 | Dec 14–16 | Dec 17–18 |
|---|:-:|:-:|:-:|:-:|:-:|
| Revised proposal (due 4:00 p.m.) | ██ | | | | |
| M1 Data ingestion | | ██ | | | |
| M2 Big-data pipeline, per-release loan table and backfill | | ██ | ██ | | |
| M3 Rules, model, 14-release check and fairness | | ██ | ██ | ██ | |
| M4 LLM, agents, RAG, MCP and guardrails | | ██ | ██ | ██ | |
| M5 Backend API | | | ██ | ██ | |
| M6 Front end | | | ██ | ██ | |
| M7 Cloud deployment | | | ██ | ██ | |
| M8 Testing and evaluation | | ██ | ██ | ██ | |
| M9 Final polish and delivery | | | | ██ | ██ |

**The 14-release check comes as early as the data allows,** because the rest of the design depends on it. It needs snapshots and outcomes for all loans from March 2019 onward, which come from the M2 backfill. So M3 runs in two steps:

- **Dec 8–10:** build the rules engine, retraining and calibration code and the check itself, and run it on the 20% sample already used in the notebooks, as a dry run.
- **Dec 11–13:** as soon as the backfill has the releases it needs, run the check on all loans. These are the results we report, and the same run produces the scores for the replay.

**If time runs short,** the minimum version is: the rules engine and tiers for every release, the 14-release check with its per-release results, and the live June 2026 release. The stretch goals (XGBoost, economic features) come after.

Work is tracked in GitHub Projects: _[link / screenshot]_.

---

## 7. Team roles and responsibilities

| Member | Role | Responsibilities |
|---|---|---|
| **Julio Sepulveda** | Data engineering lead | Airflow DAGs, API ingestion, Spark transformations, S3 layer design, data-quality checks, HMDA aggregation |
| **Kahan** | LLM & agent engineer | LangGraph agents (router, Risk Explainer, Portfolio Analyst), RAG pipeline and guidance index, MCP server, prompts, guardrails (including the credit-decision language check), response cache and request limits, LLM evaluation (golden set, rubric grading, red-team set), token and cost logging |
| **Dany** | Cloud, application & data science lead | Rules engine and tiers, model training, retraining and calibration, 14-release check, review queue and list movement, fairness check; FastAPI read endpoints and API spec; Streamlit app; AWS deployment with Terraform (EC2, ECR, IAM, EventBridge), Streamlit deployment, containerization, CI/CD; documentation, Codelab and video |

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
| **Lists too large to review** (about 400,000 payment-trouble and 55,000 hidden-risk loans per release with every loan) | Pages nobody uses; analysts approving loans without looking |
| **LLM hallucination** (invented numbers or rules) | Wrong answers presented as fact |
| **Unsafe SQL** or expensive queries generated by the agent | Data exposure or high compute cost |
| **LLM API costs** | Budget overrun |
| **Tight timeline** (two weeks) | Incomplete features |
| **Fair-lending concerns** with either list | Ethical and regulatory concerns |
| **Credential exposure** | Unauthorized API use |

### 8.2 Mitigation strategies

| Risk | Mitigation |
|---|---|
| Data volume | All loans from 2019 Q1 onward, processed two quarters at a time; Parquet partitioned by acquisition quarter and release; a larger processing instance that runs only during quarterly runs; the API serves a file of lists and summaries (estimated 1–2 GB, 5 GB limit, measured in M2) and reads full tables from S3 only for chat questions and loans not on a list |
| Forbearance | Exclude forbearance-period delinquency from labels; forbearance is its own tier and its own features |
| Unusual training period | Rolling two-year training window; champion check on the latest complete release; fall back to the risk-points ranking if the model stops beating it |
| Class imbalance | Precision and recall at fixed list sizes reported with the base rate; calibration checks |
| Schema drift | Known layouts listed in `layouts.yaml`; each file's field count picks its layout and an unknown count stops the load; weekly warning when Fannie Mae's file layout document changes; value-range checks catch reordered fields |
| Expiring links and outages | Request the link immediately before download; resumable downloads; Airflow retries with backoff; idempotent loads |
| Look-ahead leakage | Point-in-time unit tests on every feature (blank later months, features must not change); outcome fields barred from inputs |
| No loans acquired before 2019 | Documented limitation; adding older acquisition years uses the same pipeline |
| Retrain makes the model worse | Champion and challenger check; model versions recorded, so any release can be traced and rolled back |
| Lists too large to review | The payment-trouble page opens on totals, movement and groups, with loans on request; only 50 hidden-risk loans per release go to review; the hidden-risk list is labeled as a watch list with its expected hit rate (about 1 in 37) |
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
| API | `/loans/{loan_id}` (listed loans) and `/watchlist` p95 latency | < 1 second |
| API | `/loans/{loan_id}` for a loan on neither list, p95 latency | < 3 seconds |
| API | `/ask` and `/explain` p95 latency | < 10 seconds |
| Cost | Average LLM cost per agent request | < $0.02 |
| Cost | Token reduction from caching vs. uncached baseline | ≥ 40% |

### 9.2 Expected benefits

- **A list analysts can work:** the payment-trouble list in an order that puts the likeliest defaults first.
- **Early warning beyond the obvious:** a watch list of loans with clean payment records that carry hidden risk, which rules cannot find, with a short queue reviewed each release.
- **Explainable flags:** every flag comes with its reason and a plain-English explanation grounded in Fannie Mae guidance.
- **Faster analysis:** questions that take an analyst hours of SQL and spreadsheets answered in seconds, with the SQL shown.
- **Honest modeling:** the project shows where a model helps and where simple rules are enough, and checks whether the lists fall unevenly on some communities.
- **Reusable architecture:** the ingestion, lake, rules, model and agent pattern applies to other credit datasets.

---

## 10. Token and cost report

**Measurement**
- A LiteLLM callback logs every LLM call to `llm_calls` (timestamp, agent, alias, provider and model, input tokens, cached tokens, output tokens, latency, cost from LiteLLM's price table, request ID). LangSmith traces LangGraph runs for debugging.
- The final report includes total tokens by agent and model, cost per request type, cache hit rate, and cost per 1,000 requests.
- AWS costs (S3, EC2, ECR) are tracked with Cost Explorer tags.

**Cost drivers**
- Portfolio Analyst SQL planning (schema context in the prompt) and retries after validation failures
- Risk Explainer retrieved context
- Embedding the RAG corpus (one-time, small)
- Spark compute for the quarterly parsing jobs

**Prompt optimization strategy**
- Concise system prompts; schema descriptions limited to gold tables and relevant columns
- Retrieve only the top-k chunks (k = 3–5) and trim them
- Structured outputs to avoid verbose free text
- Routing uses `llm-small`; only explanation and SQL steps use `llm-large`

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
- Apache Spark: https://spark.apache.org
- DuckDB: https://duckdb.org
- scikit-learn: https://scikit-learn.org
- XGBoost: https://xgboost.readthedocs.io
- LangGraph: https://langchain-ai.github.io/langgraph/
- Model Context Protocol: https://modelcontextprotocol.io
- LiteLLM: https://docs.litellm.ai
- Groq API: https://console.groq.com/docs · OpenRouter: https://openrouter.ai/docs · gpt-oss models: https://openai.com/index/introducing-gpt-oss/
- fastembed and BAAI/bge-small-en-v1.5: https://github.com/qdrant/fastembed · https://huggingface.co/BAAI/bge-small-en-v1.5
- FastAPI: https://fastapi.tiangolo.com
- Streamlit: https://docs.streamlit.io
- Streamlit Community Cloud: https://share.streamlit.io
- Amazon EC2: https://docs.aws.amazon.com/ec2/ · Amazon ECR: https://docs.aws.amazon.com/ecr/ · Amazon EventBridge Scheduler: https://docs.aws.amazon.com/scheduler/
- Terraform: https://developer.hashicorp.com/terraform/docs
- Caddy: https://caddyserver.com/docs/
- Pydantic: https://docs.pydantic.dev
- sqlglot: https://github.com/tobymao/sqlglot
- GitHub Actions: https://docs.github.com/actions
