[LoanSight proposal](../../README.md) › [Contents](README.md) › 2. Introduction

# 2. Introduction

## 2.1 Background

Fannie Mae and Freddie Mac (the government-sponsored enterprises, or GSEs) guarantee a large share of U.S. home mortgages, so the credit performance of those loans matters to lenders, investors, housing finance agencies, regulators and, ultimately, homeowners. The 2008 financial crisis showed how quickly mortgage defaults can spread, and the 2020 pandemic showed how a sudden shock can push many borrowers into forbearance and delinquency at once.

Fannie Mae publishes its **Single-Family Loan Performance Data**: loan-level origination details and month-by-month payment history. The data is valuable for credit risk analysis but difficult to use:

- **Volume:** one row per loan per month. A single 2020 quarter is about 8.5 GiB uncompressed and 28 million loan-month rows.
- **Structure:** pipe-delimited files with no header row, coded fields, and a layout that has changed between releases. The current glossary (November 2026) defines 118 positions; the 2020 Q1 file contains 114 fields per row. The values themselves are clean (Section 5.8); the work is in turning monthly rows into something an analyst can use.
- **Outcome definitions:** a loan's default outcome is only known after its payment history plays out, and many loans prepay first. Labels must handle this carefully.
- **Accessibility:** risk analysts who are not data engineers cannot easily ask questions of the data or understand why a loan was flagged.

## 2.2 Objective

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

← [README](../../README.md) · [Contents](README.md) · [3. Project overview](03-project-overview.md) →
