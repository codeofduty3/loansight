[LoanSight report](../../README.md) › [Contents](README.md) › 2. Introduction

# 2. Introduction

## 2.1 Background

Fannie Mae and Freddie Mac (the government-sponsored enterprises, or GSEs) guarantee a large share of U.S. home mortgages, so the credit performance of those loans matters to lenders, investors, housing finance agencies, regulators and, ultimately, homeowners. The 2008 financial crisis showed how quickly mortgage defaults can spread, and the 2020 pandemic showed how a sudden shock can push many borrowers into forbearance and delinquency at once.

Fannie Mae publishes its **Single-Family Loan Performance Data**: loan-level origination details and month-by-month payment history. The data is valuable for credit risk analysis but difficult to use:

- **Volume:** one row per loan per month. A full release is 30 acquisition-quarter files, 16.7 GB of zips and 752,361,905 loan-month rows; the largest quarter, 2020 Q4, is 25.8 GB unzipped (release `r-2026Q2`, measured Dec 8 2026, [Sizing](../operations.md#sizing)).
- **Structure:** pipe-delimited files with no header row, coded fields, and a layout that can change between releases. The November 2026 glossary defines 118 positions; the files carry 114 fields per row. Fannie Mae rewrites every quarterly file at each release, so the pipeline must tell new months from corrections ([Corrections](../data.md#corrections-and-layout-changes)).
- **Outcome definitions:** a loan's default outcome is only known after its payment history plays out, and many loans prepay first. A release's 12-month outcome is complete only four quarterly releases later, so labels must handle this carefully.
- **Accessibility:** risk analysts who are not data engineers cannot easily ask questions of the data or understand why a loan was flagged.

## 2.2 Objective

LoanSight is a pipeline that takes in each new Fannie Mae loan performance release and **flags active loans that are likely to default in the next 12 months**, so analysts can review them. Fannie Mae publishes a release every quarter; with each one, LoanSight rebuilds its list from every loan that is still active. **Default** means 90 or more days behind on payments outside an approved forbearance (a temporary pause in payments), or a loan that ends in a foreclosure-related sale, a short sale or a similar loss ([model.md Section 2](../model.md#2-the-prediction-dependent-variable)).

Each release produces **one list**, the **payment-trouble list**: loans that are 30 or more days late now, were late in any of the last 12 months, or are in forbearance now or were in the last 6 months. With every loan this is hundreds of thousands of loans a release, so the list is built to be worked in order:

- **Tiers:** simple payment rules sort each loan into one of four severity tiers, from tier 1 (60+ days late now) to tier 4 (current now, late in the last 12 months). The list is always in tier order.
- **Order inside a tier:** either a fixed rule order or a logistic regression model's probability of default, whichever caught more defaults in that tier's first 50 loans over the latest four releases with known outcomes (the **order check**, [model.md 6.2](../model.md#62-order-inside-a-tier-the-rule-or-the-model)).
- **Review queues:** in each tier, analysts review the 50 highest-ranked loans with no review yet, confirming or dismissing each one. A reviewed loan leaves the queue and the next one takes its place.

Loans with clean payment records are not listed: a model's top 0.5% of them defaulted at only 0.78–3.57% across 14 test releases (20% sample, 2026-12-10), so nearly every loan reviewed there would be a false alarm ([model.md Section 1](../model.md#1-what-this-spec-covers)).

The design was confirmed on every quarterly release from March 2022 to June 2025 (the **14-release check**, [Section 5.7](05-7-evaluation.md)), on loans outside the 20% development sample. Each tier's first 50 under the orders the order check chose held 1,514 defaults, against 1,174 under the rule order alone (+340, 95% interval +285 to +396), and the chosen orders were ahead in all 14 releases ([Design check](../evaluation.md#design-check-14-releases)).

The model (`L43`, trained only on payment-trouble loans) is **retrained at every release on the 8 releases before its held-out release**, calibrated, and replaces the current model only if it does at least as well ([model.md 7.2](../model.md#72-retraining-each-release-walk-forward)). Every loan on the list gets a probability of default. Analysts can pick any of the 18 served releases, from March 2022 to the live June 2026 release, and for past releases see what happened to each flagged loan.

Analysts work from an agent-driven application where they review the list, see why each loan was flagged, and ask questions in plain English. HMDA data is used for one job: checking whether the list and its review queues flag some kinds of areas more than others ([Fairness](../evaluation.md#fairness)).

| Required component | How LoanSight delivers it |
|---|---|
| **Data engineering** | Airflow-orchestrated ingestion from the Fannie Mae API (checked daily) and HMDA (CFPB Data Browser); downloads landed in S3 bronze, then Spark transformation into silver and gold Parquet layers; for each quarterly release, a table with one row per active loan, built only from data available at that release, and 12-month outcomes refreshed as they complete; a read-only DuckDB serving file for the API; data-quality checks at every layer that stop the pipeline on failure ([Data](../data.md)) |
| **Agentic components** | LangGraph multi-agent system: a router, a **Risk Explainer agent** (explains why a loan is on the list, from its tier, payment record and the model's drivers, with retrieval over Fannie Mae's Selling Guide, Servicing Guide and glossary) and a **Portfolio Analyst agent** (answers questions through read-only SQL over the serving file), both reaching data only through the MCP server `loansight-data`, with every LLM call through LiteLLM ([Agents](../agents.md)) |
| **Deployed cloud-native architecture** | AWS, provisioned with Terraform: S3 for data; Airflow and Spark in Docker on a processing EC2 instance that EventBridge starts daily and that stops itself after the run; the FastAPI API and the Streamlit app, in staging and production containers behind Caddy, on an always-on API EC2 instance (images in Amazon ECR); secrets in Parameter Store; CI/CD via GitHub Actions ([Architecture](../architecture.md#aws-resources-terraform)) |
| **User-facing application** | A Streamlit web app. Each reviewer picks their name from the team list at a sign-in step, and reviews are recorded under it. A release selector picks the quarterly release: the live one (June 2026) by default, or any earlier one back to March 2022. After a Home page, the app has eight pages ([app/README.md](../../app/README.md)):<br>1. **Payment-trouble list:** a card per tier with its count and whether the rule or the model orders it; how loans moved since the previous release (new, worse or better tier, recovered, defaulted, paid off); then the loans, filtered by tier, state, servicer and other groups, and downloadable.<br>2. **Review queues:** one queue of 50 per tier, one loan at a time, with Confirm, Dismiss and an optional note.<br>3. **Confirmed loans:** every reviewed loan with its decision, reviewer, tier and probability, and whether it went on to default.<br>4. **Loan detail:** any loan, found by its ID: why it is flagged, its details, its last 36 months of payments, its tier across releases, and a plain-English explanation with sources from Fannie Mae's guides.<br>5. **Portfolio:** charts of default rates by acquisition year and of payment trouble over time, by state and area.<br>6. **Fairness:** flag rate, precision and recall of the list or the review queues by state.<br>7. **Ask LoanSight:** a chat where analysts ask questions about the data; each answer shows the query and rows behind it.<br>8. **Releases and model:** for each release, whether its outcomes are known yet, which model scored it and each tier's order; every retrain with its checks; and the 14-release check. |

**Deliverables:** the data pipeline with quarterly flagging, retraining and re-scoring; 18 served releases, March 2022 to June 2026; the rules engine and the model, with the 14-release check; the agent system and its evaluation; a FastAPI backend; the Streamlit app; the Terraform infrastructure; tests and CI; the Codelab; the video; and the token and cost report.

---

← [README](../../README.md) · [Contents](README.md) · [3. Project overview](03-project-overview.md) →
