# LoanSight: An Agentic Big-Data Platform for Mortgage Default Risk Intelligence

**DAMG 7245 – Big Data and Intelligent Analytics, Fall 2026 · Final Project Proposal**

| | |
|---|---|
| **Team** | Julio Sepulveda · Kahan · Dany |
| **Proposal due** | Monday, December 7, 2026, 4:00 p.m. ET |
| **Final delivery** | December 18, 2026 |
| **Full proposal** | This page summarizes each section. The full detail is in **[`docs/proposal/`](docs/proposal/README.md)**, one page per section. |
| **Codelab** | **[loansight-codelab.vercel.app](https://loansight-codelab.vercel.app)** · [Codelab source](docs/codelab.md) · claat build in [`docs/codelab/loansight-proposal/`](docs/codelab/loansight-proposal/index.html) (rebuild with `claat export -o docs/codelab docs/codelab.md`; view it over http, e.g. `claat serve`, not as a local file) |
| **API spec** | [loansight-api-docs.vercel.app](https://loansight-api-docs.vercel.app) · [`docs/api/openapi.yaml`](docs/api/openapi.yaml) |
| **Proof of concept (5.8)** | **Live demo: [loansight-poc.streamlit.app](https://loansight-poc.streamlit.app)** · code on branch [`kahan/ai-service`](https://github.com/codeofduty3/loansight/tree/kahan/ai-service) · [Section 5.8](#58-proof-of-concept-data-prototyping) · [notebooks 01–09](notebooks/README.md) · [scripts and outputs](data-prototyping/README.md) |
| **Ask the repo** | Open an issue and comment `/ask <your question>` (or add the `agent:ask` label) to ask about this repository. A read-only [GitHub Agentic Workflow](.github/workflows/ask-repo.md) answers in one comment, citing the files it used. |
| **Video (≤ 10 min)** | **[youtu.be/y3k826GQ7TU](https://youtu.be/y3k826GQ7TU)** |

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

## Contents

| Section | Summary below | Full detail |
|---|---|---|
| 1. Title | [1](#1-title) | This page only |
| 2. Introduction | [2](#2-introduction) | [02-introduction](docs/proposal/02-introduction.md) |
| 3. Project overview | [3](#3-project-overview) | [03-project-overview](docs/proposal/03-project-overview.md) |
| 4. Problem statement | [4](#4-problem-statement) | [04-problem-statement](docs/proposal/04-problem-statement.md) |
| 5.1 Data sources | [5.1](#51-data-sources) | [05-1-data-sources](docs/proposal/05-1-data-sources.md) |
| 5.2 Technology stack | [5.2](#52-technology-stack) | [05-2-technology-stack](docs/proposal/05-2-technology-stack.md) |
| 5.3 Architecture | [5.3](#53-architecture) | [05-3-architecture](docs/proposal/05-3-architecture.md) |
| 5.4 Data processing and transformation | [5.4](#54-data-processing-and-transformation) | [05-4-data-processing](docs/proposal/05-4-data-processing.md) |
| 5.5 LLM integration strategy | [5.5](#55-llm-integration-strategy) | [05-5-llm-integration](docs/proposal/05-5-llm-integration.md) |
| 5.6 Guardrails and fallbacks | [5.6](#56-guardrails-and-fallbacks) | [05-6-guardrails](docs/proposal/05-6-guardrails.md) |
| 5.7 Evaluation and testing | [5.7](#57-evaluation-and-testing) | [05-7-evaluation](docs/proposal/05-7-evaluation.md) |
| 5.8 Proof of concept | [5.8](#58-proof-of-concept-data-prototyping) | [05-8-proof-of-concept](docs/proposal/05-8-proof-of-concept.md) |
| 6. Project plan and timeline | [6](#6-project-plan-and-timeline) | [06-plan-and-timeline](docs/proposal/06-plan-and-timeline.md) |
| 7. Team roles | [7](#7-team-roles-and-responsibilities) | This page only |
| 8. Risks and mitigation | [8](#8-risks-and-mitigation) | [08-risks](docs/proposal/08-risks.md) |
| 9. Expected outcomes and metrics | [9](#9-expected-outcomes-and-metrics) | [09-outcomes-and-metrics](docs/proposal/09-outcomes-and-metrics.md) |
| 10. Token and cost report | [10](#10-token-and-cost-report) | [10-token-and-cost](docs/proposal/10-token-and-cost.md) |
| 11. Conclusion | [11](#11-conclusion) | This page only |
| 12. References | [12](#12-references) | [12-references](docs/proposal/12-references.md) |

**Repository map:** [`notebooks/`](notebooks/README.md) (proof-of-concept notebooks 01–09) · [`data-prototyping/`](data-prototyping/README.md) (original scripts and result tables) · branch [`kahan/ai-service`](https://github.com/codeofduty3/loansight/tree/kahan/ai-service) (AI service and Streamlit app prototype) · [`docs/architecture/`](docs/architecture/) (architecture diagram) · [`docs/wireframes/`](docs/wireframes/) (app screens) · [`docs/api/`](docs/api/) (API spec) · [`docs/behavioral_model_spec.md`](docs/behavioral_model_spec.md) (spec for the model and the two lists)

---

## 1. Title

**LoanSight: An Agentic Big-Data Platform for Mortgage Default Risk Intelligence**

---

## 2. Introduction

### 2.1 Background

Fannie Mae publishes loan-level origination details and monthly payment history for the mortgages it guarantees. The data matters for credit risk, but it is hard to use: one row per loan per month (about 28 million rows and 8.5 GiB for a single 2020 quarter), files with no header row and a layout that changes, and outcomes that are known only after a loan's history plays out. Analysts who are not data engineers cannot easily ask questions of it or see why a loan was flagged.

### 2.2 Objective

LoanSight takes in each quarterly release and **flags active loans likely to default in the next 12 months**. Each release produces two lists:

- **Payment-trouble list:** loans that are late now, were late in the last 12 months, or were recently in forbearance, picked by simple payment rules and grouped by severity tier (about 400,000 loans a release).
- **Hidden-risk list:** loans with clean payment records, ranked by a logistic regression on their loan details; the top 0.5% (about 55,000 loans) form a watch list, and analysts review the 50 highest-ranked new loans each release.

The design is provisional: it rests on one test year, so we check it on 14 quarterly releases before relying on it. Analysts use an agent-driven app to review the lists, see why each loan was flagged, and ask questions in plain English.

| Required component | How LoanSight delivers it |
|---|---|
| Data engineering | Airflow ingestion from the Fannie Mae API and HMDA; Spark builds bronze, silver and gold Parquet layers on S3; data-quality checks that stop the run |
| Agentic components | LangGraph router, Risk Explainer and Portfolio Analyst agents, reaching data only through an MCP server |
| Cloud-native deployment | AWS with Terraform (S3, EC2, ECR, EventBridge), FastAPI in Docker, Streamlit Community Cloud, GitHub Actions |
| User-facing application | Streamlit app with seven pages: both lists, loan detail, portfolio dashboard, fairness view, chat, and releases and model |

**[Full detail: background, objective, the seven app pages and deliverables →](docs/proposal/02-introduction.md)**

---

## 3. Project overview

### 3.1 Scope

**In scope:** every Fannie Mae loan acquired from 2019 Q1 onward (no sampling in the pipeline), HMDA metro aggregates for the fairness check, and Fannie Mae's guides as the retrieval corpus; quarterly batch ETL; two agents with retrieval and read-only SQL; AWS deployment; guardrails and logging; evaluation of the lists and the agents. **Out of scope:** Freddie Mac data, loans acquired before 2019, real-time streaming, fine-tuning LLMs, and any LLM-made credit or servicing decision.

### 3.2 Stakeholders and end users

- **Credit risk analysts** review both lists each release and ask questions without writing SQL.
- **Loss mitigation and servicing teams** see which groups of loans are moving to worse tiers, so they know where workout capacity will be needed.
- **Housing finance agencies** see how loans like those in their programs perform.
- **Regulators and researchers** explore default trends and the fairness check on public data.

**[Full detail: scope table and stakeholders →](docs/proposal/03-project-overview.md)**

---

## 4. Problem statement

### 4.1 Current challenges

- **Fragmented, large data:** loan performance and lending data come from separate agencies, and one quarter alone has about 28 million loan-month rows.
- **Manual workflows:** analysts build extracts and reports by hand for each question.
- **Too many flags, no order:** about 400,000 loans have payment trouble each release, more than any team can review.
- **Hidden risk:** about a third of next year's defaults come from loans with clean payment records, which payment rules cannot see.
- **Black-box scores:** risk scores are rarely explained in terms people can act on.

### 4.2 Opportunities

- **Scalable pipeline:** Spark processes each release in parallel and adds new ones as they appear.
- **Rules and a model, each where it works:** payment rules where payment history exists, a model only where it doesn't.
- **LLM-assisted analysis:** plain-English questions answered with validated, read-only SQL.
- **Explainable flags:** each flag comes with its reason and citations to Fannie Mae's guides.
- **Quarterly decision support:** both lists refreshed every release, with what changed since the last one.

LoanSight does not compete with vendor or GSE systems; it is an open, reproducible reference pipeline on public data.

**[Full detail: challenges, opportunities and existing tools →](docs/proposal/04-problem-statement.md)**

---

## 5. Methodology

### 5.1 Data sources

| Source | Use | Volume |
|---|---|---|
| Fannie Mae Single-Family Loan Performance Data (API) | Everything the lists and the model use | About 8.5 GiB and 28 million loan-month rows per quarter; about 14.6 million loans for 2019–2024, growing each quarter |
| HMDA (FFIEC API) | Fairness check only, aggregated to metro × year | Small aggregates; tens of GB per year underneath |
| Fannie Mae Selling Guide, Servicing Guide, glossary | Retrieval corpus for flag explanations | Hundreds of pages |
| FHFA, BLS, FRED (stretch goal) | Candidate model inputs | Small |

It is big data by volume (hundreds of millions of loan-month rows), variety (fixed-layout files, JSON, aggregates, regulatory text), velocity (quarterly releases) and veracity (coded values, forbearance distortions, layout changes).

**[Full detail →](docs/proposal/05-1-data-sources.md)**

### 5.2 Technology stack

AWS (S3, EC2, ECR, EventBridge, IAM) provisioned with Terraform · Spark and Airflow in Docker on a processing instance that runs only for quarterly runs · DuckDB for the read-only serving file · LangGraph agents with an MCP server, LLMs through LiteLLM (provider chosen by evaluation) · local `bge-small-en-v1.5` embeddings with exact search in NumPy, no vector database · FastAPI · Streamlit · GitHub Actions · LangSmith.

**[Full detail: every choice and why →](docs/proposal/05-2-technology-stack.md)**

### 5.3 Architecture

![LoanSight cloud architecture](docs/architecture/loansight_architecture.png)

Airflow downloads each release to S3 bronze; Spark types and checks it into silver and builds gold tables (one snapshot per release, flags, scores, lists); a DuckDB serving file is exported for the API. The FastAPI service serves the lists and runs the agents, which reach data only through the MCP server. Streamlit is the front end, and analysts approve the hidden-risk review queue.

**[Full detail: logical component diagram, data flow diagram, Airflow DAGs, Terraform, components and wireframes →](docs/proposal/05-3-architecture.md)**

### 5.4 Data processing and transformation

Batch, not stream: Fannie Mae publishes quarterly. Bronze keeps the raw downloads, silver holds typed Parquet partitioned by acquisition quarter and grows by each release's new months, and gold holds one snapshot per active loan per release with point-in-time features, a 12-month outcome, flags, scores and the lists. The pipeline detects the file layout, handles Fannie Mae's corrections to past months, keeps every feature point-in-time, and treats forbearance separately. Only the Fannie Mae guides are embedded, with `bge-small-en-v1.5`, re-embedding only changed passages.

**[Full detail: corrections, storage schemas, gold table design, labels, rules and the model →](docs/proposal/05-4-data-processing.md)**

### 5.5 LLM integration strategy

A router sends each request to the **Risk Explainer** (why a loan was flagged, grounded in the rule or the model's drivers and cited guide passages) or the **Portfolio Analyst** (question → validated read-only SQL → grounded answer, with the SQL shown). Agents use six MCP tools and return Pydantic outputs. A small model routes; a large model explains and writes SQL. Every call is logged with tokens and cost.

**[Full detail: agent graph, MCP tools, inputs and outputs, API response shape, prompts →](docs/proposal/05-5-llm-integration.md)**

### 5.6 Guardrails and fallbacks

Questions are screened for length, topic, prompt injection and requests about protected characteristics. SQL is parsed and limited to `SELECT` on approved tables with a row limit. Every answer must match its Pydantic schema, every number must come from retrieved data, and wording that sounds like a credit decision is rejected. Humans approve the hidden-risk queue, expensive queries and low-confidence answers. When an LLM or tool fails, the system retries, switches provider, then falls back to a template built only from the loan's facts.

**[Full detail →](docs/proposal/05-6-guardrails.md)**

### 5.7 Evaluation and testing

The lists are compared with simple rules and rankings at the same list size, out of time, on each of 14 releases (March 2022 – June 2025), with decision rules fixed before the results are seen. A fairness check compares flag rates and precision across states and HMDA metro groups. The agents are graded with a 50-question golden set, an LLM-judge rubric and a red-team set. Pytest unit and integration tests run in GitHub Actions on every pull request; we track accuracy, latency, cost and throughput.

**[Full detail: decision rules, LLM evaluation, tests and CI →](docs/proposal/05-7-evaluation.md)**

### 5.8 Proof of concept (data prototyping)

We registered for the Fannie Mae API, mapped the file layout, drew a 20% sample of 2.9 million loans (2019–2024), audited the full 2020 Q1 file (28.3 million rows, no duplicates, 114 fields in every row), and built a working prototype of the agent layer. Notebooks 07–09 settled the design: payment rules matched or beat the model on loans with payment trouble, and on loans with clean payment records the model's top 0.5% defaulted at 2.74%, about twice the best simple ranking (1.28%).

**Live proof-of-concept app: [loansight-poc.streamlit.app](https://loansight-poc.streamlit.app)**: a working end-to-end slice of the agent layer on real Fannie Mae data (Streamlit app, LangGraph agents, MCP data server, RAG over Fannie Mae's guides, guardrails, FastAPI). The code is on branch [`kahan/ai-service`](https://github.com/codeofduty3/loansight/tree/kahan/ai-service).

**[Full detail: audit checks, Findings 1–5, AI service prototype, lessons and limits →](docs/proposal/05-8-proof-of-concept.md)** · [Notebooks](notebooks/README.md) · [Scripts and outputs](data-prototyping/README.md)

---

## 6. Project plan and timeline

### 6.1 Milestones

Nine milestones: data ingestion (M1), the big-data pipeline and backfill (M2), rules, model and the 14-release check (M3), LLM and agents (M4), API (M5), front end (M6), cloud deployment (M7), testing (M8) and final polish (M9).

### 6.2 Timeline

Work runs from Dec 7 to final delivery on Dec 18, with ingestion, modeling and agent work in parallel from Dec 8, the API, front end and deployment from Dec 11, and polish on Dec 17–18. The 14-release check runs as early as the backfill allows, because the rest of the design depends on it. A minimum version is defined in case time runs short.

**[Full detail: milestones, Gantt table and minimum version →](docs/proposal/06-plan-and-timeline.md)**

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

The main risks are data volume, forbearance distorting labels, a model trained on an unusual period (as happened in our 2021 test), schema drift, look-ahead leakage, lists too large to review, LLM hallucination, unsafe SQL, LLM cost, fair-lending concerns and the two-week timeline.

### 8.2 Mitigation strategies

Mitigations include processing two quarters at a time on an instance that runs only when needed, rolling retraining with a champion check, layout detection that stops unknown files, point-in-time tests, summary-first list pages, grounding checks and a read-only SQL validator, caching, and a fairness check on both lists.

**[Full detail: risk and mitigation tables →](docs/proposal/08-risks.md)**

---

## 9. Expected outcomes and metrics

### 9.1 KPIs

Key targets: the two-list design reported on each of the 14 releases; the hidden-risk list beating the risk-points ranking at every retrain; 100% of active loans scored each release; Portfolio Analyst accuracy of at least 85% on the golden set; Risk Explainer faithfulness of at least 4.0 / 5 with no ungrounded numbers; p95 latency under 1 second for list lookups and under 10 seconds for agent requests; under $0.02 per agent request; and at least 40% fewer tokens from caching.

### 9.2 Expected benefits

The benefit is a list analysts can work, early warning beyond payment history, explained flags, and an honest view of where a model helps.

**[Full detail: KPI table and benefits →](docs/proposal/09-outcomes-and-metrics.md)**

---

## 10. Token and cost report

**Total tokens consumed:** a LiteLLM callback logs every LLM call to `llm_calls` (agent, model, input, cached and output tokens, latency, cost); the final report gives total tokens by agent and model, cost per request type, cache hit rate and cost per 1,000 requests, plus AWS costs from Cost Explorer.

**Cost drivers:** SQL planning with schema context and its retries, retrieved context for explanations, the one-time corpus embedding, and Spark compute for quarterly runs.

**Prompt optimization:** short system prompts, schema limited to gold tables, top-k retrieval (k = 3–5), structured outputs, and a small model for routing.

**Caching and batching:** prompt caching of static prefixes, response caching per loan and model version, an embedding cache keyed by content hash, and batch pre-generation of explanations after each release.

**[Full detail →](docs/proposal/10-token-and-cost.md)**

---

## 11. Conclusion

Mortgage default risk affects lenders, investors, housing agencies and homeowners, yet the public data needed to understand it is large, complex and difficult to use. LoanSight turns Fannie Mae loan performance data into a documented, auditable pipeline that flags, every quarter, the active loans most likely to default in the next year. In our 2024 test, simple rules were as good as a model once a loan had payment trouble, while for loans with clean payment records, which held a third of defaults, a model found about twice as many defaults as the best simple ranking. That points to rules for the first group and a model for the second, retrained on recent data because a model trained on the pandemic year failed. One test year is not enough to rely on, so the first step is to check this design on every quarterly release from 2022 to mid-2025 and report where it holds and where it doesn't. Analysts review both lists in an agent-driven application that explains each flag in plain English, answers questions with the SQL shown, and checks whether the lists fall unevenly on some communities. The result is an open, transparent early-warning tool built entirely on public data.

---

## 12. References

Main datasets and APIs: [Fannie Mae Single-Family Loan Performance Data](https://capitalmarkets.fanniemae.com/credit-risk-transfer/single-family-credit-risk-transfer/fannie-mae-single-family-loan-performance-data), the [Fannie Mae Developer Portal](https://developer.fanniemae.com), the [FFIEC HMDA Data Browser](https://ffiec.cfpb.gov/data-browser/), and Fannie Mae's [Selling Guide](https://selling-guide.fanniemae.com) and [Servicing Guide](https://servicing-guide.fanniemae.com).

**[Full list: datasets, APIs, tools and frameworks →](docs/proposal/12-references.md)**
