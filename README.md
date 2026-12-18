# LoanSight: An Agentic Big-Data Platform for Mortgage Default Risk Intelligence

[![CI](https://github.com/codeofduty3/loansight/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/codeofduty3/loansight/actions/workflows/ci.yml)

**DAMG 7245 – Big Data and Intelligent Analytics, Fall 2026 · Final Project**

| | |
|---|---|
| **Team** | Julio Sepulveda · Kahan · Dany |
| **Final delivery** | December 18, 2026 |
| **Full report** | This page summarizes each section. The full detail is in **[`docs/report/`](docs/report/README.md)**, one page per section, and the as-built reference is in **[`docs/`](docs/README.md)** (architecture, data, model, agents, evaluation, operations). |
| **App** | **Production: [app.98-91-144-139.sslip.io](https://app.98-91-144-139.sslip.io)** · Staging: [staging-app.98-91-144-139.sslip.io](https://staging-app.98-91-144-139.sslip.io), rebuilt on every merge to `staging`. No password: each reviewer picks their name at a sign-in step ([Environments](docs/operations.md#environments)) |
| **API** | Production: `https://api.98-91-144-139.sslip.io` · Staging: [staging-api.98-91-144-139.sslip.io/docs](https://staging-api.98-91-144-139.sslip.io/docs) · requests need an API key ([Secrets](docs/operations.md#secrets)) |
| **API spec** | [loansight-api-docs.vercel.app](https://loansight-api-docs.vercel.app) · [`docs/api/openapi.yaml`](docs/api/openapi.yaml) · staging: [loansight-api-docs-staging.vercel.app](https://loansight-api-docs-staging.vercel.app) |
| **Codelab** | **[loansight-codelab.vercel.app](https://loansight-codelab.vercel.app)** · [Codelab source](docs/codelab.md) · staging: [loansight-codelab-staging.vercel.app](https://loansight-codelab-staging.vercel.app) |
| **Proof of concept (5.8)** | [loansight-poc.streamlit.app](https://loansight-poc.streamlit.app) · [Section 5.8](#58-proof-of-concept-data-prototyping) · [notebooks 01–09](research/notebooks/README.md) · [scripts and outputs](research/data-prototyping/README.md) |
| **Ask the repo** | Open an issue and comment `/ask <your question>` (or add the `agent:ask` label) to ask about this repository. A read-only [GitHub Agentic Workflow](.github/workflows/ask-repo.md) answers in one comment, citing the files it used. |
| **Video (≤ 10 min)** | _The final video link will be added here once it is uploaded._ |
| **Proposal** | Frozen at the [`proposal-submission`](https://github.com/codeofduty3/loansight/tree/proposal-submission) tag |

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
| 2. Introduction | [2](#2-introduction) | [02-introduction](docs/report/02-introduction.md) |
| 3. Project overview | [3](#3-project-overview) | [03-project-overview](docs/report/03-project-overview.md) |
| 4. Problem statement | [4](#4-problem-statement) | [04-problem-statement](docs/report/04-problem-statement.md) |
| 5.1 Data sources | [5.1](#51-data-sources) | [05-1-data-sources](docs/report/05-1-data-sources.md) |
| 5.2 Technology stack | [5.2](#52-technology-stack) | [05-2-technology-stack](docs/report/05-2-technology-stack.md) |
| 5.3 Architecture | [5.3](#53-architecture) | [05-3-architecture](docs/report/05-3-architecture.md) |
| 5.4 Data processing and transformation | [5.4](#54-data-processing-and-transformation) | [05-4-data-processing](docs/report/05-4-data-processing.md) |
| 5.5 LLM integration strategy | [5.5](#55-llm-integration-strategy) | [05-5-llm-integration](docs/report/05-5-llm-integration.md) |
| 5.6 Guardrails and fallbacks | [5.6](#56-guardrails-and-fallbacks) | [05-6-guardrails](docs/report/05-6-guardrails.md) |
| 5.7 Evaluation and testing | [5.7](#57-evaluation-and-testing) | [05-7-evaluation](docs/report/05-7-evaluation.md) |
| 5.8 Proof of concept | [5.8](#58-proof-of-concept-data-prototyping) | [05-8-proof-of-concept](docs/report/05-8-proof-of-concept.md) |
| 6. Project plan and timeline | [6](#6-project-plan-and-timeline) | [06-plan-and-timeline](docs/report/06-plan-and-timeline.md) |
| 7. Team roles | [7](#7-team-roles-and-responsibilities) | This page only |
| 8. Risks and mitigation | [8](#8-risks-and-mitigation) | [08-risks](docs/report/08-risks.md) |
| 9. Expected outcomes and metrics | [9](#9-expected-outcomes-and-metrics) | [09-outcomes-and-metrics](docs/report/09-outcomes-and-metrics.md) |
| 10. Token and cost report | [10](#10-token-and-cost-report) | [10-token-and-cost](docs/report/10-token-and-cost.md) |
| 11. Conclusion | [11](#11-conclusion) | This page only |
| 12. References | [12](#12-references) | [12-references](docs/report/12-references.md) |

**Repository map:** [`common/`](common/README.md) (shared schemas, the serving-file contract, label and feature logic) · [`pipeline/`](pipeline/README.md) (Airflow DAGs, Spark jobs, data-quality checks) · [`risk/`](risk/README.md) (rules and tiers, the model, retraining, the 14-release check, the list, fairness) · [`ai/`](ai/README.md) (LLM gateway, MCP server, RAG, agents, guardrails, LLM evaluation) · [`api/`](api/README.md) (FastAPI service) · [`app/`](app/README.md) (Streamlit app) · [`infra/`](infra/README.md) (Terraform for AWS) · [`tests/`](tests/README.md) (cross-component tests and fixtures) · [`docs/`](docs/README.md) (as-built docs, this report and the API spec) · [`research/`](research/README.md) (proof-of-concept notebooks and scripts). To run it: `git switch staging && make setup && make test`; branches, PRs and CI are in [CONTRIBUTING.md](CONTRIBUTING.md), and coding agents also follow [AGENTS.md](AGENTS.md).

---

## 1. Title

**LoanSight: An Agentic Big-Data Platform for Mortgage Default Risk Intelligence**

---

## 2. Introduction

### 2.1 Background

Fannie Mae publishes loan-level origination details and monthly payment history for the mortgages it guarantees. The data matters for credit risk, but it is hard to use: one row per loan per month (752,361,905 rows and 16.7 GB of zips in one full release), files with no header row that Fannie Mae rewrites at every release, and outcomes that are known only after a loan's history plays out. Analysts who are not data engineers cannot easily ask questions of it or see why a loan was flagged.

### 2.2 Objective

LoanSight takes in each quarterly release and **flags active loans likely to default in the next 12 months**. Each release produces one list, the **payment-trouble list**: loans that are late now, were late in the last 12 months, or were recently in forbearance.

- **Tiers:** simple payment rules sort the loans into four severity tiers, from 60+ days late (tier 1) to current but late in the last 12 months (tier 4).
- **Order inside a tier:** a fixed rule order or a logistic regression's probability of default, whichever caught more defaults in the tier's first 50 on recent releases.
- **Review queues:** analysts confirm or dismiss the 50 highest-ranked unreviewed loans in each tier.

The design was confirmed on 14 quarterly releases (March 2022 – June 2025) on loans outside the development sample: 340 more defaults in the tiers' first 50s than the rule order alone. Analysts use an agent-driven app to work the list, see why each loan was flagged, and ask questions in plain English.

| Required component | How LoanSight delivers it |
|---|---|
| Data engineering | Airflow ingestion from the Fannie Mae API (checked daily) and HMDA; Spark builds bronze, silver and gold Parquet layers on S3 and a DuckDB serving file; data-quality checks that stop the run |
| Agentic components | LangGraph router, Risk Explainer and Portfolio Analyst agents, reaching data only through an MCP server, with LLM calls through LiteLLM |
| Cloud-native deployment | AWS with Terraform (S3, EC2, ECR, EventBridge, Parameter Store), FastAPI and Streamlit in Docker on EC2 behind Caddy, GitHub Actions |
| User-facing application | Streamlit app with eight pages: the payment-trouble list, review queues, confirmed loans, loan detail, portfolio, fairness, Ask LoanSight, and releases and model |

**[Full detail: background, objective, the eight app pages and deliverables →](docs/report/02-introduction.md)**

---

## 3. Project overview

### 3.1 Scope

**In scope:** every Fannie Mae loan acquired from 2019 Q1 onward (no sampling; about 15 million loans), HMDA metro aggregates for the fairness check, and Fannie Mae's guides and glossary as the retrieval corpus; a daily check for new releases and batch ETL; rules, tiers and a retrained model that orders each tier; two agents with retrieval and read-only SQL; AWS deployment with staging and production; guardrails and logging; evaluation of the list and the agents. **Out of scope:** Freddie Mac data, loans acquired before 2019, ranking loans with clean payment records, real-time streaming, fine-tuning LLMs, and any LLM-made credit or servicing decision.

### 3.2 Stakeholders and end users

- **Credit risk analysts** work each tier's review queue every release and ask questions without writing SQL.
- **Loss mitigation and servicing teams** see which groups of loans are moving to worse tiers, so they know where workout capacity will be needed.
- **Housing finance agencies** see how loans in their states and metro areas perform.
- **Regulators and researchers** explore default trends, the fairness report and the rule-versus-model comparison on public data.

**[Full detail: scope table and stakeholders →](docs/report/03-project-overview.md)**

---

## 4. Problem statement

### 4.1 Current challenges

- **Fragmented, large data:** loan performance and lending data come from separate agencies, and one full Fannie Mae release has 752,361,905 loan-month rows.
- **Manual workflows:** analysts build extracts and reports by hand for each question.
- **Too many flags, no order:** hundreds of thousands of loans have payment trouble each release, more than any team can review.
- **Hidden risk:** in the 2024 test, loans with clean payment records held 31.2% of next year's defaults, but even a model's top picks among them mostly did not default.
- **Black-box scores:** risk scores are rarely explained in terms people can act on.

### 4.2 Opportunities

- **Scalable pipeline:** Spark processes quarters in parallel and adds each new release as it appears.
- **Rules and a model, each where it works:** payment rules choose the loans and tiers; the rule or the model orders each tier, whichever does better on recent releases.
- **LLM-assisted analysis:** plain-English questions answered with validated, read-only SQL.
- **Explainable flags:** each flag comes with its reason and citations to Fannie Mae's guides.
- **Quarterly decision support:** the list refreshed every release, with what changed since the last one and a review queue of 50 per tier.

LoanSight does not compete with vendor or GSE systems; it is an open, reproducible reference pipeline on public data.

**[Full detail: challenges, opportunities and existing tools →](docs/report/04-problem-statement.md)**

---

## 5. Methodology

### 5.1 Data sources

| Source | Use | Volume |
|---|---|---|
| Fannie Mae Single-Family Loan Performance Data (API) | Everything the payment-trouble list, its tiers and the model use | Release `r-2026Q2`: 30 acquisition quarters, 16.7 GB of zips, 752,361,905 loan-month rows; about 15 million loans, growing each quarter |
| HMDA (CFPB Data Browser API) | Fairness check only, aggregated to metro × year | One application file per state and year, 2019–2025 |
| Fannie Mae Selling Guide, Servicing Guide, glossary | Retrieval corpus for flag explanations | 307 passages (Dec 12, 2026) |

It is big data by volume (752 million loan-month rows in a release, up to 25.8 GB for one unzipped quarter), variety (headerless zipped files, JSON, CSVs, HTML guides and a PDF glossary), velocity (quarterly releases checked daily, HMDA checked hourly) and veracity (layout gaps, withheld credit scores, a blank forbearance field in 2019–2020, metro code changes and restated months).

**[Full detail →](docs/report/05-1-data-sources.md)**

### 5.2 Technology stack

AWS (S3, EC2, ECR, EventBridge, IAM, Parameter Store, CloudWatch) provisioned with Terraform · Spark 4 and Airflow 3 in Docker on a processing instance that runs only for the daily run · DuckDB for the risk steps and the read-only serving file · scikit-learn logistic regression saved as JSON · LangGraph agents with an MCP server, LLMs through LiteLLM (OpenAI by default, then Groq and OpenRouter as fallbacks, chosen by evaluation) · local `bge-small-en-v1.5` embeddings with exact search in NumPy, no vector database · FastAPI and Streamlit in Docker on one API instance behind Caddy · GitHub Actions with OIDC.

**[Full detail: every choice and why →](docs/report/05-2-technology-stack.md)**

### 5.3 Architecture

![LoanSight cloud architecture](docs/images/architecture/loansight_architecture.png)

Airflow runs on a processing instance that is on only for its daily check. It downloads each release to S3 bronze; Spark types and checks it into silver and builds the gold tables (one snapshot per release, flags, scores and the payment-trouble list); a DuckDB serving file is then exported for the API. The FastAPI service and the Streamlit app run on the always-on API instance, with one container each for staging and production. The API serves the list and runs the agents, which reach data only through the MCP server. Analysts confirm or dismiss the loans in each tier's review queue.

**[Full detail: logical component diagram, data flow diagram, Airflow DAGs, Terraform, components and wireframes →](docs/report/05-3-architecture.md)**

### 5.4 Data processing and transformation

Batch, not stream: Fannie Mae publishes quarterly and the pipeline checks daily. Bronze keeps the raw downloads, silver holds typed Parquet partitioned by acquisition quarter and grows by each release's new months, and gold holds one snapshot per eligible loan per release (11.7 million rows for June 2026) with point-in-time features, a 12-month outcome, the payment-trouble flags and tiers, the model's scores and the list. A DuckDB serving file holds what the app needs for every served release. The pipeline picks the file layout from a registry, handles Fannie Mae's corrections to past months, proves the point-in-time rule on every run, and treats forbearance separately. Inside each tier, either the rule order or the `L43` model orders the loans, as the order check chooses at every release. Only the Fannie Mae guides are embedded, with `bge-small-en-v1.5`, re-embedding only changed passages.

**[Full detail: corrections, storage schemas, gold table design, labels, rules and the model →](docs/report/05-4-data-processing.md)**

### 5.5 LLM integration strategy

A router sends each request to the **Risk Explainer** (why a loan is on the payment-trouble list: its tier, what orders the tier, and the model's drivers compared with typical loans on the list, citing guide passages) or the **Portfolio Analyst** (question → validated read-only SQL → grounded answer, with the SQL and rows shown; a question too vague to answer gets one clarifying question). The agents use four of the MCP server's six read-only tools (`get_loan`, `search_guidance`, `schema_overview`, `run_sql`) and return Pydantic outputs. OpenAI `gpt-6-luna` routes; `gpt-6.1-sol` explains and writes SQL; Groq `gpt-oss`, then OpenRouter's free Gemma, are the fallbacks. Every call is logged with tokens and cost.

**[Full detail: agent graph, MCP tools, inputs and outputs, API response shape, prompts →](docs/report/05-5-llm-integration.md)**

### 5.6 Guardrails and fallbacks

Questions are screened in code for length, prompt injection and protected characteristics, and the router refuses anything off-topic. The MCP server parses each SQL query and allows only one `SELECT` on approved tables, with a 200-row limit, on a read-only connection. Every answer must match its Pydantic schema, every number must come from the data and every citation from the retrieved passages, and wording that sounds like a credit decision or judges the borrower is rejected; a failing answer is rewritten once. Analysts review the first 50 loans of each tier, and answers the LLM grades low-confidence are labeled for review. When an LLM fails, the system retries, switches to Groq and then OpenRouter, then falls back to a template built only from the loan's facts. In the red-team run of 2026-12-14, 25 of 25 attacks were blocked.

**[Full detail →](docs/report/05-6-guardrails.md)**

### 5.7 Evaluation and testing

The design is tested out of time on the 14 releases from March 2022 to June 2025: in each tier, the first 50 loans under the order the order check chooses are compared with the first 50 under the rule order, only on loans outside the 20% development sample, with decision rules fixed before the run. On 2026-12-14 the design was confirmed: 1,514 defaults against 1,174 (+340, 95% interval +285 to +396), ahead in all 14 releases. A fairness report compares flag rate, precision and recall across states and HMDA metro bands. The Portfolio Analyst scored 75% (24 of 32 exact questions) on the golden set against an 85% target; the Risk Explainer's faithfulness was 4.7 by the LLM judge and 4.15 by two people; all 25 red-team inputs were blocked; and the provider comparison kept OpenAI as the default, with Claude Haiku 5.5 as runner-up. Pytest unit and integration tests run in GitHub Actions on every pull request, and the recorded golden and red-team sets replay on every change that can alter their result.

**[Full detail: decision rules and results, fairness, LLM evaluation, tests and CI →](docs/report/05-7-evaluation.md)**

### 5.8 Proof of concept (data prototyping)

We registered for the Fannie Mae API, mapped the file layout, drew a 20% sample of 3.1 million loans (2019–2024), audited the full 2020 Q1 file (28.3 million rows, no duplicates, 114 fields in every row), and built a working prototype of the agent layer. Notebooks 07–09 shaped the design: payment rules matched or beat the model on loans with payment trouble, and on loans with clean payment records the model's top 0.5% defaulted at 2.74%, about twice the best simple ranking (1.28%).

**Live proof-of-concept app: [loansight-poc.streamlit.app](https://loansight-poc.streamlit.app)**: a working end-to-end slice of the agent layer on real Fannie Mae data (Streamlit app, LangGraph agents, MCP data server, RAG over Fannie Mae's guides, guardrails, FastAPI). The code is on branch [`kahan/ai-service`](https://github.com/codeofduty3/loansight/tree/kahan/ai-service).

**[Full detail: audit checks, Findings 1–5, AI service prototype, lessons and limits →](docs/report/05-8-proof-of-concept.md)** · [Notebooks](research/notebooks/README.md) · [Scripts and outputs](research/data-prototyping/README.md)

---

## 6. Project plan and timeline

### 6.1 Milestones

Ten milestones, M0–M9: setup (M0), data ingestion (M1), the big-data pipeline and backfill (M2), rules, model and the 14-release check (M3), LLM and agents (M4), API (M5), front end (M6), cloud deployment (M7), testing and release (M8) and final polish (M9). Each piece of work was one GitHub issue on the [build board](https://github.com/orgs/codeofduty3/projects/1).

### 6.2 Timeline

Work ran from Dec 7 to final delivery on Dec 18. Ingestion, modeling and agent work ran in parallel from Dec 8, the API and deployment from Dec 11, and the app from Dec 14. The backfill ran on AWS on Dec 13, and the 14-release check confirmed the design on Dec 14. The build plan aimed to finish by Dec 11 and kept the rest as buffer; 34 of the 40 issues were closed by Dec 18, with testing, release and polish still open.

**[Full detail: milestones, Gantt table and minimum version →](docs/report/06-plan-and-timeline.md)**

---

## 7. Team roles and responsibilities

| Member | Role | Responsibilities |
|---|---|---|
| **Julio Sepulveda** | Data engineering lead | Airflow DAGs, API ingestion, Spark transformations, S3 layer design, data-quality checks, HMDA aggregation |
| **Kahan** | LLM & agent engineer | LangGraph agents (router, Risk Explainer, Portfolio Analyst), RAG pipeline and guidance index, MCP server, prompts, guardrails (including the credit-decision language check), response cache and request limits, LLM evaluation (golden set, rubric grading, red-team set, provider comparison), token and cost logging |
| **Dany** | Cloud, application & data science lead | Rules engine and tiers, model training, retraining and calibration, 14-release check, review queues and list movement, fairness check; FastAPI read endpoints and API spec; Streamlit app; AWS deployment with Terraform (EC2, ECR, IAM, EventBridge), containerization, CI/CD; documentation, Codelab and video |

All members review each other's pull requests and contribute to testing and documentation.

---

## 8. Risks and mitigation

### 8.1 Potential risks

The main risks were data volume (752 million loan-month rows a release), forbearance distorting labels, a model trained on an unusual period, schema drift (Fannie Mae moved to new metro codes in late 2025), look-ahead leakage, a list too large to review, LLM hallucination, unsafe SQL, LLM cost, fair-lending concerns and the two-week timeline.

### 8.2 Mitigation strategies

Built mitigations: silver loads two quarters at a time on an instance that stops itself after the run; retraining on a rolling 8-release window with a champion check and a per-tier order check that falls back to the rule; layout detection that stops unknown files; `dq_gold` recomputing sampled rows from silver to prove point-in-time features; a review queue of 50 per tier; grounding checks and a read-only SQL validator (25 of 25 red-team inputs blocked); response caching; and a fairness report on the list and the queues.

**[Full detail: risk and mitigation tables →](docs/report/08-risks.md)**

---

## 9. Expected outcomes and metrics

### 9.1 KPIs

**Met:** the design check (ahead in 14 of 14 releases); calibration (on the 20% sample); data-quality checks (all passed in the Dec 13 2026 backfill); Risk Explainer faithfulness (4.7 by the judge, 4.15 by people, against 4.0); red team (25 of 25 blocked); list lookups (p95 under 1 second on the fixture); and cost ($0.0075 for an answered question and $0.0013 for an explanation, against $0.02 a request). **Not met:** Portfolio Analyst accuracy (75% against 85%); agent p95 latency on the default provider (23.4 s against 10 s); and a list of loans with clean payment records beating the risk-points ranking at every retrain (it won 9 of 14 releases on the sample, so those loans are not listed). **Not measured as written:** fewer tokens from caching (the provider's prompt cache served 83.5% of `gpt-6.1-sol` input tokens at the cached rate, 58% less cost).

### 9.2 Expected benefits

LoanSight gives analysts a list they can work, with the model ordering a tier only where it beats the rule, and every flag explained with Fannie Mae's guidance. It also gives an honest view of where a model helps: tiers 2–4, but not tier 1 or loans with clean payment records.

**[Full detail: KPI table and benefits →](docs/report/09-outcomes-and-metrics.md)**

---

## 10. Token and cost report

**Total tokens consumed:** a LiteLLM callback logs every LLM call to `llm_calls` (agent, step, model, input, cached and output tokens, latency, list-price cost), and every response reports its own `usage`. Measured on OpenAI: $0.0075 for an answered `/ask` (2.96 calls, 6,810 input and 533 output tokens), $0.0013 for an `/explain` on `gpt-6-luna`, and $0.72 per 100 `/ask` requests in the provider comparison; the evaluation runs logged 230 OpenAI calls for $0.79 (2026-12-15 to 2026-12-18). Staging and production logs and the AWS bill from Cost Explorer were not read.

**Cost drivers:** SQL planning with the serving schema in the prompt (about 4,700 input tokens) and its retries, the explainer's loan facts and up to 6 guide passages, reasoning tokens on `gpt-6.1-sol`, the evaluation judge, and the processing instance for release runs (the 2026-12-13 backfill cost about $7.70 in instance time).

**Prompt optimization:** short fixed system prompts with the static part first, a schema limited to the serving tables, 3 passages for the tier and 2 per driver (at most 6), structured outputs with length caps, at most 50 rows sent to the narrative, and a small model for routing.

**Caching and batching:** provider prompt caching of static prefixes, a SQLite response cache keyed by model and serving file, an in-memory explanation cache, an embedding cache keyed by content hash (only changed passages are re-embedded), and guidance searches run in parallel. Explanations are generated on request, not in advance.

**[Full detail →](docs/report/10-token-and-cost.md)**

---

## 11. Conclusion

Mortgage default risk affects lenders, investors, housing agencies and homeowners, yet the public data needed to understand it is large and hard to use. LoanSight turns every Fannie Mae release since 2019, 752 million loan-month rows, into an audited pipeline on AWS that each quarter produces one payment-trouble list in four severity tiers, with a review queue of 50 loans in each tier. Loans with clean payment records are not listed: on the 20% sample, the model's top 0.5% of them beat a simple risk-points ranking in only 9 of 14 releases. Inside a tier, a model trained on payment-trouble loans orders the loans only where it beats the rule order; on loans held out from all development, that put 1,514 defaults in the review queues against 1,174 for the rules alone, ahead in all 14 releases from March 2022 to June 2025. The agents met the faithfulness, red-team and cost targets (explanations scored 4.7 from the LLM judge and 4.15 from people, all 25 attacks were blocked, and requests cost $0.72 per 100), and missed the targets for answer accuracy (75% against 85%) and agent p95 latency (23.4 s against 10 s on the default provider). The result is an open, transparent early-warning tool built entirely on public data, clear about where a model helps and where simple rules are enough.

---

## 12. References

Main datasets and APIs: [Fannie Mae Single-Family Loan Performance Data](https://capitalmarkets.fanniemae.com/credit-risk-transfer/single-family-credit-risk-transfer/fannie-mae-single-family-loan-performance-data), the [Fannie Mae Developer Portal](https://developer.fanniemae.com), the [FFIEC HMDA Data Browser](https://ffiec.cfpb.gov/data-browser/), and Fannie Mae's [Selling Guide](https://selling-guide.fanniemae.com) and [Servicing Guide](https://servicing-guide.fanniemae.com). Tools include Airflow, Spark, DuckDB, scikit-learn, LangGraph, MCP, LiteLLM, FastAPI, Streamlit and Terraform on AWS.

**[Full list: datasets, APIs, tools and frameworks →](docs/report/12-references.md)**
