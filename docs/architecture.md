# Architecture

**Owner:** Dany · **Written in issues:** D7, I1, I2, I3 · **Status:** stub, filled in as the work lands

How the parts of LoanSight fit together and where each one runs.

> Design reference: [proposal 05-3-architecture](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-3-architecture.md) (frozen at the `proposal-submission` tag). Write this page as built: describe what the code does, and say where and why it differs from the proposal.

## System diagram

_TODO (Z2, #44): The architecture diagram as built, then one row per component. Replace the example row with real rows. Format: [Writing a docs section](README.md#writing-a-docs-section)._

| Component | Runs on | Does | Talks to |
|---|---|---|---|
| _[API]_ | _[API EC2 instance (Docker)]_ | _[Serves the app from the serving file]_ | _[S3, SQLite, LLM providers]_ |

## Data flow

_TODO (D7, #19): How data moves from bronze to the serving file, task by task. Replace the example row with real rows. Format: [Writing a docs section](README.md#writing-a-docs-section)._

| Step | Task | Reads | Writes |
|---|---|---|---|
| _[1]_ | _[`build_snapshot`]_ | _[`silver/fannie_performance`]_ | _[`gold/loan_snapshots/release=YYYY-MM/`]_ |

## Pipeline orchestration (Airflow DAGs)

_TODO (D7, #19): Each DAG, what starts it and its tasks in order. Replace the example row with real rows. Format: [Writing a docs section](README.md#writing-a-docs-section)._

| DAG | Trigger | Tasks, in order | Runs on |
|---|---|---|---|
| _[`fannie_release`]_ | _[New Fannie Mae release in bronze]_ | _[`gate_layout` → … → `export_serving`]_ | _[Processing EC2 instance]_ |

## AWS resources (Terraform)

_TODO (I1, #38): Every AWS resource Terraform creates. Replace the example row with real rows. Format: [Writing a docs section](README.md#writing-a-docs-section)._

| Resource | Name | Purpose | Terraform file |
|---|---|---|---|
| _[S3 bucket]_ | _[the data bucket]_ | _[Bronze, silver, gold, serving]_ | _[`infra/main.tf`]_ |

## Environments: staging and production

_TODO (I3, #40): What differs between staging and production. Replace the example row with real rows. Format: [Writing a docs section](README.md#writing-a-docs-section)._

| Part | Staging | Production |
|---|---|---|
| _[App URL]_ | _[the `loansight-staging` Streamlit app]_ | _[the production Streamlit app]_ |

## Repository layout

_TODO (Z2, #44): The top-level folders as built. Replace the example row with real rows. Format: [Writing a docs section](README.md#writing-a-docs-section)._

| Folder | What it holds | Owner |
|---|---|---|
| _[`pipeline/`]_ | _[Airflow DAGs and Spark jobs]_ | _[Julio]_ |

