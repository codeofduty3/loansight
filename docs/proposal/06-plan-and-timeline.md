[LoanSight proposal](../../README.md) › [Contents](README.md) › 6. Project plan and timeline

# 6. Project plan and timeline

## 6.1 Milestones

| Milestone | Focus | Owner |
|---|---|---|
| **M1** | Data ingestion: Fannie Mae API DAG, HMDA DAG; bronze layer in S3; manifests and checksums | Julio |
| **M2** | Big-data pipeline: first, measure one full release on the processing instance (time, disk, serving file size against the 5 GB limit in Section 5.5, lookup time for a loan on neither list) and confirm the instance sizes; layout detection and parsing, silver and gold Parquet, the per-release loan table (`loan_snapshots`) with 12-month outcomes, data-quality checks that stop the run; the backfill's load and its snapshots and outcomes for the 29 past releases (Section 5.3, Backfill, steps 1–2), ready by Dec 11 for the 14-release check; export of the serving file with `loan_index` | Julio |
| **M3** | Rules and model: rules engine and tiers; hidden-risk model with quarterly retraining, calibration and champion check; the 14-release check (Section 5.7); the backfill's rules, retraining and scores for every replay release (steps 3–4); review queue and list movement (`build_watchlist`); fairness check | Dany |
| **M4** | LLM and agents, starting from Kahan's prototype (Section 5.8): move model calls to LiteLLM; drop `score_loan` and `/score` (scores come from the pipeline); add the Servicing Guide and glossary to the guidance index; the shared response shape for `/ask` and `/explain` with the template explanation as fallback; MCP server, prompts, guardrails (including the credit-decision language check), response cache and request limits; LLM evaluation | Kahan |
| **M5** | Backend API (FastAPI): the read endpoints over the serving file and the `/ask` and `/explain` endpoints, as specified in [`docs/api/openapi.yaml`](../api/openapi.yaml) (spec done and published at https://loansight-api-docs.vercel.app); release switching from `serving/current.json` | Dany / Kahan |
| **M6** | Front end and application (Streamlit), following the [wireframes](../wireframes/): Find a loan on every page; summary-first payment-trouble page (tier totals, movement since the previous release, groups, download); hidden-risk page with the 50-loan review queue; loan detail; portfolio dashboard; fairness view; Ask LoanSight; Releases and model page | Dany |
| **M7** | Cloud deployment: Terraform for EC2 (processing and API), S3, IAM, ECR and EventBridge; Streamlit Community Cloud; secrets | Dany / Julio |
| **M8** | Testing and evaluation: unit and integration tests, CI, golden sets, red-team tests | All |
| **M9** | Final polish: update and redeploy the Codelab, video, README, token and cost report | All |

## 6.2 Timeline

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

← [5.8 Proof of concept (data prototyping)](05-8-proof-of-concept.md) · [Contents](README.md) · [8. Risks and mitigation](08-risks.md) →
