# LoanSight

[![CI](https://github.com/codeofduty3/loansight/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/codeofduty3/loansight/actions/workflows/ci.yml)

**Mortgage default early warning on public Fannie Mae data.** Each quarterly Fannie Mae release, LoanSight flags the active loans most likely to default in the next 12 months. It produces one list, the **payment-trouble list**: loans that are late now, were late in the last 12 months, or were recently in forbearance.

- **Tiers:** simple payment rules pick the loans and sort them into four severity tiers, from 60+ days late (tier 1) to current but late in the last 12 months (tier 4).
- **Order inside a tier:** either a fixed rule order or a model's probability of default, whichever caught more defaults in that tier's first 50 loans on recent releases.
- **Review queues:** analysts review the 50 highest-ranked loans in each tier.

Analysts work the list in a Streamlit app. They can see why each loan was flagged and ask questions in plain English; agents answer with read-only SQL and cite Fannie Mae's guides.

> **Status:** in development; everything is planned to be done by Friday, December 11, 2026 (the deadline is December 18). Work is tracked on the [LoanSight build board](https://github.com/orgs/codeofduty3/projects/1), with one [task issue](https://github.com/codeofduty3/loansight/issues?q=is%3Aissue+type%3ATask) per piece of work and the overview in [`docs/project-plan.md`](docs/project-plan.md).

| | |
|---|---|
| **App** | Staging: [staging-app.98-91-144-139.sslip.io](https://staging-app.98-91-144-139.sslip.io), rebuilt on every merge to `staging`. Production: [app.98-91-144-139.sslip.io](https://app.98-91-144-139.sslip.io), deployed on the first merge to `main` (not yet released). No password: anyone with the link can open them, and each reviewer picks their name at a sign-in step before the app opens, which the browser then remembers ([Environments](docs/operations.md#environments)) |
| **API** | Staging: [staging-api.98-91-144-139.sslip.io/docs](https://staging-api.98-91-144-139.sslip.io/docs) · Production: `https://api.98-91-144-139.sslip.io`, from the first merge to `main` · requests need an API key ([Secrets](docs/operations.md#secrets)) |
| **API spec** | [loansight-api-docs-staging.vercel.app](https://loansight-api-docs-staging.vercel.app) · [`docs/api/openapi.yaml`](docs/api/openapi.yaml) · **This is the staging spec, the contract we are building against. It switches to the production link after release.** |
| **Codelab** | [loansight-codelab-staging.vercel.app](https://loansight-codelab-staging.vercel.app) · [`docs/codelab.md`](docs/codelab.md) · **This is the staging Codelab, rebuilt from `docs/codelab.md` on every merge to `staging`. It switches to the production link after release.** |
| **Docs** | [`docs/`](docs/README.md): architecture, data, model, agents, evaluation, operations |
| **Proof of concept** | [loansight-poc.streamlit.app](https://loansight-poc.streamlit.app) · [`research/`](research/README.md) |
| **Ask the repo** | Open an issue and comment `/ask <question>` (or add the `agent:ask` label); a read-only [agentic workflow](.github/workflows/ask-repo.md) on OpenAI (Codex) answers in one comment, citing the files it used |
| **Proposal** | Frozen at the [`proposal-submission`](https://github.com/codeofduty3/loansight/tree/proposal-submission) tag · [Codelab](https://loansight-codelab.vercel.app) · [video](https://youtu.be/y3k826GQ7TU) |

## How it works

![LoanSight architecture](docs/images/architecture/loansight_architecture.png)

Airflow downloads each release to S3. Spark builds typed silver tables and per-release gold tables (snapshots, outcomes, flags, scores, the list), then exports a read-only DuckDB serving file. A FastAPI service serves the lists and runs the LangGraph agents. The agents reach data only through an MCP server. Everything runs on AWS, provisioned with Terraform. More in [`docs/architecture.md`](docs/architecture.md).

## Repository

| Folder | What | Owner |
|---|---|---|
| [`common/`](common/README.md) | Shared schemas, the serving-file contract, label and feature logic | Dany, Julio |
| `pipeline/` | Airflow DAGs, Spark jobs, data-quality checks | Julio |
| [`risk/`](risk/README.md) | Rules and tiers, the model, retraining, the 14-release check, lists, fairness | Dany |
| `ai/` | LLM gateway, MCP server, RAG, agents, guardrails, LLM evaluation | Kahan |
| [`api/`](api/README.md) | FastAPI service | Dany, Kahan |
| [`app/`](app/README.md) | Streamlit app | Dany |
| [`infra/`](infra/README.md) | Terraform for AWS | Dany, Julio |
| [`tests/`](tests/README.md) | Cross-component tests and shared fixtures | All |
| [`docs/`](docs/README.md) | As-built documentation and the API spec | All |
| [`research/`](research/README.md) | Proof-of-concept notebooks and scripts behind the design | |

## Getting started

```bash
git switch staging
make setup
make test
```

Branches, PRs, CI and the repo rules are in [CONTRIBUTING.md](CONTRIBUTING.md); coding agents also follow [AGENTS.md](AGENTS.md). In short: branch from `staging`, open a PR back into `staging`, and merge it yourself once **CI passed** is green (no approval needed). `staging` is promoted to `main` for releases.

## Team

DAMG 7245 – Big Data and Intelligent Analytics, Fall 2026.

| Member | Role |
|---|---|
| Julio Sepulveda | Data engineering lead |
| Kahan | LLM and agent engineer |
| Dany | Cloud, application and data science lead |

**WE ATTEST THAT WE HAVEN'T USED ANY OTHER STUDENTS' WORK IN OUR ASSIGNMENT AND ABIDE BY THE POLICIES LISTED IN THE STUDENT HANDBOOK.**
