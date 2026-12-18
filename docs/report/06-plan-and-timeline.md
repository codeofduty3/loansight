[LoanSight report](../../README.md) › [Contents](README.md) › 6. Project plan and timeline

# 6. Project plan and timeline

## 6.1 Milestones

Each milestone is a GitHub milestone, and each piece of work in it was one issue of type Task (#8–#46, plus #119), created on Dec 7 from the [build plan](../project-plan.md). "Closed" is the date the issue closed; dates are Eastern time, from GitHub.

| Milestone | Focus | Owner |
|---|---|---|
| **M0** | Setup: repo layout, CI baseline and branch protection (S1, S3, S5, closed Dec 7); the existing pipeline and AI prototype moved into `pipeline/` and `ai/` (S4) and the serving-file contract with its fixture (S2), both closed Dec 10 | Dany, Julio |
| **M1** | Data ingestion: the Fannie Mae API DAG to the final design, with bronze zips, manifests and checksums (D1, closed Dec 8) | Julio |
| **M2** | Big-data pipeline: one full release measured (D2, Dec 8: 30 quarters, 16.7 GB of zips, 752,361,905 rows); layout gate, silver, `reconcile_months` and `dq_silver` (D3, closed Dec 9); `loan_snapshots`, `loan_outcomes` and `dq_gold` (D4); the backfill's load and its gold for every quarter-end from March 2019 (D5, merged Dec 12, run on AWS Dec 13); the HMDA DAG and `hmda_context` (D6); the risk tasks and `export_serving` in `fannie_release`, `daily_run`, `risk_backfill` and `fannie_backfill` (D7, closed Dec 15) | Julio |
| **M3** | Rules and model: rules engine, tiers and the r2 order (R1, closed Dec 11), with the move to one payment-trouble list on Dec 11; retraining, calibration, champion and order checks, scoring (R2); the 14-release check, with the dry run (R3) merged into R4 and run on Dec 14; the list, list movement and fairness report (R5); all closed Dec 13–14 | Dany |
| **M4** | LLM and agents, from Kahan's prototype: model calls through LiteLLM, `score_loan` and `/score` dropped (A1, closed Dec 9); the MCP server on the serving contract (A2); the shared response shape with the template fallback (A3); the Servicing Guide and glossary in the guidance index (A4); guardrails, response cache and request limits (A5), all closed Dec 12; golden and red-team sets with `llm-eval.yml` (A6, closed Dec 14); the Risk Explainer rubric with an LLM judge (A7) and the provider comparison (A8), closed Dec 18 | Kahan |
| **M5** | Backend API (FastAPI): health and release switching (P1, closed Dec 12); the read endpoints, reviews in SQLite and their S3 backups (P2, closed Dec 14); `/ask` and `/explain` in the API (P3, closed Dec 17); every operation in [`docs/api/openapi.yaml`](../api/openapi.yaml) implemented | Dany / Kahan |
| **M6** | Front end (Streamlit), following the [wireframes](../images/wireframes/): the payment-trouble list, its review queues, confirmed loans and loan detail (U1, closed Dec 14); portfolio, fairness, Ask LoanSight and releases and model (U2, closed Dec 15) | Dany |
| **M7** | Cloud deployment: Terraform for S3, IAM, ECR, both instances, OIDC, logs and budget (I1, closed Dec 13); `deploy.yml` for staging and production (I3) and the Streamlit app on the API instance (I4, #119), both closed Dec 14; the daily EventBridge schedule, on since Dec 15, and the pipeline on AWS (I2, closed Dec 16) | Dany / Julio |
| **M8** | Testing and release: the end-to-end test on staging (T1) and the promotion of `staging` to `main` (T2). After the setup releases of Dec 7, `staging` was promoted to `main` on Dec 15 (PR #168) and twice on Dec 17 (PRs #210 and #213); both issues were still open on Dec 18 | Dany |
| **M9** | Final polish: token and cost report (Z1), final docs, README and Codelab (Z2), video (Z3) and final report (Z4), in progress on Dec 18 | Kahan (Z1), Dany (Z2–Z4) |

Unit and integration tests, CI and the LLM evaluation were built inside each milestone, with the code they test: CI ran on every PR from M0 (S3), and the golden and red-team sets are part of M4 (A6).

## 6.2 Timeline

Each bar marks a period in which the milestone's work landed: pull requests merged into `staging` (into `main` for M8's promotions), M3's dry run on Dec 10, and, for M9, work still open on Dec 18.

| Task | Dec 7 | Dec 8–10 | Dec 11–13 | Dec 14–16 | Dec 17–18 |
|---|:-:|:-:|:-:|:-:|:-:|
| Revised proposal (PR #4, merged Dec 7) | ██ | | | | |
| M0 Setup | ██ | ██ | | | |
| M1 Data ingestion | | ██ | | | |
| M2 Big-data pipeline, per-release loan table and backfill | | ██ | ██ | ██ | |
| M3 Rules, model, 14-release check and fairness | | ██ | ██ | ██ | |
| M4 LLM, agents, RAG, MCP and guardrails | | ██ | ██ | ██ | ██ |
| M5 Backend API | | | ██ | ██ | ██ |
| M6 Front end | | | | ██ | ██ |
| M7 Cloud deployment | | | ██ | ██ | ██ |
| M8 Testing and release | | | | ██ | ██ |
| M9 Final polish and delivery | | | | | ██ |

The [build plan](../project-plan.md) set every milestone due between Dec 8 and Dec 11, with Dec 12–18 kept as buffer. Nine of the 40 issues closed by Dec 11; the rest of the build used the buffer, and 34 were closed by Dec 18.

**The 14-release check came as early as the data allowed,** because the rest of the design depended on it. It needed snapshots and outcomes for all loans from March 2019 onward, which came from the M2 backfill. So M3 ran in two steps:

- **Dec 10–11:** the dry run on the 20% sample already used in the notebooks. On loans with clean payment records the model's top 0.5% beat risk points in only 9 of 14 releases, so on Dec 11 the hidden-risk list was dropped: LoanSight serves one payment-trouble list, and a model trained on payment-trouble loans orders a tier when its order check beats the rule order ([Model: What this spec covers](../model.md#1-what-this-spec-covers)).
- **Dec 14:** with the backfill's gold in S3 (Dec 13), the check ran on every payment-trouble loan outside the 20% sample. It confirmed the design: each tier's first 50 by the chosen order held 1,514 defaults against 1,174 for the r2 rule order (+340, 95% interval +285 to +396), ahead in all 14 releases. The same run kept `L43` as the model ([Evaluation: Design check](../evaluation.md#design-check-14-releases)). The scores for the replay came from `risk_backfill` on Dec 15, which wrote the first real serving file: 18 releases, March 2022 to June 2026.

**The minimum version** was the rules engine, tiers and r2 order for every release, with a review queue of 50 per tier, and the live June 2026 release; then the model and the order check, with rule 0's confirmation ([Model: Minimum version](../model.md#11-minimum-version-if-time-is-short)). All of it was built. The stretch goals (XGBoost, economic features) were not.

Work is tracked in GitHub Projects: the [LoanSight build board](https://github.com/orgs/codeofduty3/projects/1), with one [task issue](https://github.com/codeofduty3/loansight/issues?q=is%3Aissue+type%3ATask) per piece of work.

---

← [5.8 Proof of concept (data prototyping)](05-8-proof-of-concept.md) · [Contents](README.md) · [8. Risks and mitigation](08-risks.md) →
