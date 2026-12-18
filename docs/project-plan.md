# LoanSight build plan: done and submitted Friday, Dec 11

Everything, including the docs, video and final report, is finished and submitted on **Friday, Dec 11**. Dec 12–18 is buffer for fixes before the Dec 18 deadline, not planned work.

Each `### ` section below is one GitHub issue of type **Task**, with its owner, milestone, labels and the documents to read before starting. The issues ([#8–#46](https://github.com/codeofduty3/loansight/issues?q=is%3Aissue+type%3ATask)), labels and milestones were created from this file. From now on **the issues are the source of truth**. Track them on the Project board, and update the issue rather than this file.

People: **Dany** (`@danysigha`), **Julio** (`@jcesar1989`), **Kahan** (`@kahan15`).

## How we work

Read [CONTRIBUTING.md](https://github.com/codeofduty3/loansight/blob/staging/CONTRIBUTING.md) before your first PR. In short:

| Branch | What it is | Merges in by | Deploys to (issue I3) |
|---|---|---|---|
| `main` | Released work | PR from `staging` (or `hotfix/*`), merge commit | production API and Streamlit app (`api-production`, `app-production` on the API instance) |
| `staging` | Integration; every feature PR targets it | PR from a feature branch, squash merge | staging API and Streamlit app (`api-staging`, `app-staging` on the API instance) |
| `<name>/<issue#>-<slug>` | One branch per issue, e.g. `julio/14-backfill` | none | none |

- **Both branches are protected.** Every change arrives by a PR that passes **CI passed**. Into `staging`, its author merges it with no review. Into `main`, the PR must come from `staging` (or `hotfix/*`), review conversations must be resolved, and it needs Dany's approval; Dany, the only admin, can merge it without a review. On both: no direct pushes, no force-pushes or deletion, and the rules apply to admins too. Branches are deleted after merge.
- **CI** (`.github/workflows/ci.yml`) runs on every PR:
  - ruff lint and format, the Markdown link check, repo tests and the gitleaks secret scan
  - pytest for each component whose files changed
  - the API Docker build, and Terraform fmt and validate
  - the rule that only `staging` or `hotfix/*` can open PRs into `main`
  - **LLM eval** (`.github/workflows/llm-eval.yml`, issue A6) replays the golden and red-team sets' recorded LLM replies when a PR changes the prompts, agents, guardrails or the eval
- **Every PR** links its issue (`Closes #N`), stays small (aim for under 400 lines), and gets reviewed within 4 hours during the day.
- **Daily 10-minute check-in at 10:00, plus 5 minutes at 18:00:** what merged, what's blocked. Move your card on the board when its state changes.
- **Nobody waits on the backfill.** From Tuesday, API, app and agent work runs against the fixture serving file (issue S2), which has the real schema and sample data.

**Where the design lives**

| Document | Use it for |
|---|---|
| [Proposal, frozen at `proposal-submission`](https://github.com/codeofduty3/loansight/tree/proposal-submission/docs/proposal) | The full design: architecture, DAGs, gold tables, agents, guardrails, evaluation, KPIs |
| [`docs/model.md`](https://github.com/codeofduty3/loansight/blob/staging/docs/model.md) | The label, timing rules, inputs, the payment-trouble list and its order, retraining, decision rules |
| [`docs/api/openapi.yaml`](https://github.com/codeofduty3/loansight/blob/staging/docs/api/openapi.yaml) ([browsable, staging](https://loansight-api-docs-staging.vercel.app)) | The API contract |
| [Wireframes](https://github.com/codeofduty3/loansight/tree/staging/docs/images/wireframes) | The app's pages |
| [AI technical spec (Kahan's prototype)](https://github.com/codeofduty3/loansight/blob/8132fe8fd59ac97a362255f683764db284078b58/docs/ai_technical_specification.md) | MCP server, agents, RAG, guardrails, as built in the prototype |
| [Ingestion README (Julio's pipeline)](https://github.com/codeofduty3/loansight/blob/dcb8318d71677b0d5ee0d0e5a1de8859f21864b6/code/ingestion/README.md) | The current Airflow and Spark ingestion |
| [`research/`](https://github.com/codeofduty3/loansight/tree/staging/research) | Notebooks 01–09 behind the design |

Links to the two prototype branches are pinned to their current commits, so they keep working after the branches are merged or deleted.

## Repo layout

Done in issue S5; each folder's README names its owner.

```
common/    shared schemas, serving-file contract, label + feature logic   (Dany, Julio)
pipeline/  Airflow DAGs, Spark jobs, data-quality checks                   (Julio)   arrives in S4
risk/      rules, model, retraining, 14-release check, lists, fairness     (Dany)
ai/        LLM gateway, MCP server, RAG, agents, guardrails, LLM eval      (Kahan)   arrives in S4
api/       FastAPI service                                                 (Dany, Kahan)
app/       Streamlit app                                                   (Dany)
infra/     Terraform                                                       (Dany, Julio)
tests/     cross-component tests and fixtures
docs/      as-built docs: architecture, data, model, agents, evaluation, operations, cost report; API spec; images
research/  notebooks and prototyping scripts (not linted or tested)
```

## Schedule

| Day | Julio | Kahan | Dany |
|---|---|---|---|
| Mon Dec 7 (tonight) | Move `data-engineering` in as `pipeline/` (S4) | Move `kahan/ai-service` in as `ai/` (S4) | ~~Repo, CI, protection (S1, S3, S5)~~ done · board (S1) |
| Tue Dec 8 | Ingestion to the final design (D1) · measure one release (D2) | LiteLLM, drop `/score` (A1) · response shape and fallback (A3) | Serving contract and fixture (S2) · rules engine (R1) |
| Wed Dec 9 | Layout gate, silver, reconcile (D3) · snapshots, outcomes, `dq_gold` (D4) · **start the backfill overnight** (D5) | MCP on the fixture (A2) · corpus (A4) · guardrails, cache, limits (A5) | Retrain, champion (R2) · ~~14-release dry run (R3)~~ merged into R4 · API skeleton (P1) · Terraform (I1) |
| Thu Dec 10 | **Backfill done by noon** (D5) · HMDA (D6) · risk tasks in the DAG, `export_serving` (D7) | Golden and red-team sets, `llm-eval.yml` (A6) · `/ask` and `/explain` (P3) | **14-release check on all loans** (R4) · lists, fairness (R5) · read endpoints (P2) · pages 1–4 (U1) · `deploy.yml` (I3) |
| Fri Dec 11 morning | Pipeline on AWS, daily schedule (I2) | Rubric judge (A7) · provider comparison (A8) | Pages 4–7 (U2) |
| Fri Dec 11 noon | **Feature freeze** | | |
| Fri Dec 11 afternoon | End-to-end on staging and bug bash (T1, everyone) · promote to `main` (T2) · cost report (Z1, Kahan) · docs and README (Z2) · video (Z3) · final report (Z4) · **submit** | | |
| Dec 12–18 | Buffer only | | |

**Critical path:** D2 → D3 → D4 → D5 (backfill) → R4 (14-release check) → D7 (export) → T1. The backfill must run overnight on Wednesday. **Thursday noon is the cut-off:** if D5 isn't done by then, R4 runs on the releases that are ready, and we ship the [minimum version](https://github.com/codeofduty3/loansight/blob/staging/docs/model.md#11-minimum-version-if-time-is-short) (rules and tiers for every release, the check on the releases we have, the live release). Stretch goals (XGBoost, economic features) are out of scope this week.

**Every evening:** each owner merges what's done into `staging`, so the next day starts from working code.

## Milestones and labels

**Milestones (due dates):**

| Milestone | Due |
|---|---|
| `M0 Setup` | Dec 8 |
| `M1 Ingestion` | Dec 8 |
| `M2 Pipeline + backfill` | Dec 10 |
| `M3 Rules, model, check` | Dec 10 |
| `M4 Agents` | Dec 11 |
| `M5 API` | Dec 10 |
| `M6 App` | Dec 11 |
| `M7 Deployment` | Dec 11 |
| `M8 Testing and release` | Dec 11 |
| `M9 Polish` | Dec 11 |

**Labels:**
- Area: `area:data` `area:risk` `area:ai` `area:api` `area:app` `area:infra` `area:ci` `area:docs`
- Priority: `P0` (critical path) `P1` `P2`
- State: `blocked`
- Kept from before: `bug`, `documentation`, `enhancement`

---

## M0 Setup

### S1 Repo cleanup, branch protection and Project board ([#8](https://github.com/codeofduty3/loansight/issues/8))
**Owner:** Dany · **Due:** Dec 8 · **Milestone:** M0 Setup · **Labels:** P0, area:ci

**Goal:** a clean `main`, protected `main` and `staging`, and a board the team works from.

**Read first**
- [CONTRIBUTING.md](https://github.com/codeofduty3/loansight/blob/staging/CONTRIBUTING.md)
- [Proposal 6.1 Milestones](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/06-plan-and-timeline.md#61-milestones)

**Checklist**
- [x] Proposal merged and frozen at the `proposal-submission` tag; proposal pages removed from `main` (PR #6)
- [x] Delete the merged remote branches `add-codelab` and `update-readme`
- [x] Create `staging`; protect `main` and `staging` (PR and **CI passed** required for everyone; no force-push or deletion; `main` also needs one approval, which only the admin can bypass); delete branches after merge; rebase merging off
- [x] GitHub Project board ([LoanSight build](https://github.com/orgs/codeofduty3/projects/1)) with the columns Backlog / Today / In progress / In review / Done, a Due date field, every issue added, and the link in the README
- [ ] Close the test issue #5; close #4 (merged through #6)
- [ ] Delete old local branches once their work is on a remote

**Done when:** every issue is on the board and the README links to it.

### S3 CI baseline ([#9](https://github.com/codeofduty3/loansight/issues/9))
**Owner:** Dany · **Due:** Dec 7 · **Milestone:** M0 Setup · **Labels:** P0, area:ci · **Status:** done

**Goal:** CI that blocks broken or unsafe PRs.

**Read first**
- [`.github/workflows/ci.yml`](https://github.com/codeofduty3/loansight/blob/staging/.github/workflows/ci.yml)
- [CONTRIBUTING.md: What CI checks](https://github.com/codeofduty3/loansight/blob/staging/CONTRIBUTING.md#what-ci-checks)

**Checklist**
- [x] `ci.yml`: ruff lint and format, link check, repo tests, gitleaks, per-component pytest chosen by changed paths, the API Docker build, Terraform fmt and validate, the PR-target guard for `main`, and a single **CI passed** check
- [x] Root `ruff.toml`, `.pre-commit-config.yaml`, `Makefile`, `CONTRIBUTING.md`
- [x] **CI passed** required on `main` and `staging`

**Done when:** CI is green on `main` (run on the merge of PR #6). Done.

### S5 Repo layout and doc skeleton ([#10](https://github.com/codeofduty3/loansight/issues/10))
**Owner:** Dany · **Due:** Dec 7 · **Milestone:** M0 Setup · **Labels:** P0, area:docs · **Status:** done

**Goal:** a folder for every component and a page for every doc, so everyone knows where their work goes.

**Read first**
- [README: Repository](https://github.com/codeofduty3/loansight/blob/staging/README.md#repository)
- [docs/README.md](https://github.com/codeofduty3/loansight/blob/staging/docs/README.md)

**Checklist**
- [x] `common/`, `risk/`, `api/`, `app/`, `infra/`, `tests/`, each with a README and tests
- [x] `research/` (notebooks and prototyping scripts); diagrams moved to `docs/images/`; the model spec moved to `docs/model.md`
- [x] Doc stubs: `architecture.md`, `data.md`, `agents.md`, `evaluation.md`, `operations.md`, `cost-report.md`
- [x] `Makefile`, `CODEOWNERS`, PR and issue templates

**Done when:** `make test` runs everything from the root. Done.

### S4 Bring the existing pipeline and AI code into staging ([#11](https://github.com/codeofduty3/loansight/issues/11))
**Owner:** Julio, Kahan · **Due:** Dec 8 (morning) · **Milestone:** M0 Setup · **Labels:** P0, area:data, area:ai

**Goal:** the prototype code under the new layout, passing CI, so D- and A- issues start from it.

**Read first**
- [CONTRIBUTING.md](https://github.com/codeofduty3/loansight/blob/staging/CONTRIBUTING.md), especially "Adding a component"
- [`scripts/ci/test_component.sh`](https://github.com/codeofduty3/loansight/blob/staging/scripts/ci/test_component.sh): how CI installs and tests a component
- [`ruff.toml`](https://github.com/codeofduty3/loansight/blob/staging/ruff.toml)

**Checklist**
- [ ] Julio: branch from `staging`, bring in `code/ingestion/` from `data-engineering` as `pipeline/` (`git checkout origin/data-engineering -- code/ingestion && git mv code/ingestion pipeline`); fix paths in `docker-compose.yaml`, the Dockerfile and the README
- [ ] Julio: add `pipeline/requirements-dev.txt` (or a `pyproject.toml` with a `dev` extra) so `make test-pipeline` runs the unit tests without Docker
- [ ] Kahan: same for `code/ai/` from `kahan/ai-service` as `ai/`; move `docs/ai_technical_specification.md` to `ai/SPEC.md`; bring `.devcontainer/` if you use it
- [ ] Kahan: **don't bring `code/app/` (the PoC demo).** It holds data files, and `loansight-poc.streamlit.app` runs from that branch. Keep `kahan/ai-service` until the PoC app is retired
- [ ] Both: `make format` then `make lint`. Fix real issues; add narrow `per-file-ignores` in `ruff.toml` only where a rule doesn't fit. Don't turn rules off globally
- [ ] Both: no data files, `.env` files or model binaries in the diff (the repo tests fail on them)
- [ ] Julio: once merged, delete `data-engineering`

**Done when:** both PRs are merged into `staging`, and CI runs and passes the `pipeline` and `ai` test jobs.

### S2 Serving-file contract and fixture ([#12](https://github.com/codeofduty3/loansight/issues/12))
**Owner:** Dany · **Due:** Dec 8 · **Milestone:** M0 Setup · **Labels:** P0, area:data, area:api · **Depends on:** S4

**Goal:** one definition of every gold and serving table, plus a small serving file built from it, so the API, agents and app can be built before the backfill finishes.

**Read first**
- [Proposal 5.4 Gold table design](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-4-data-processing.md#gold-table-design)
- [`docs/model.md` 5. Snapshot table](https://github.com/codeofduty3/loansight/blob/staging/docs/model.md#5-snapshot-table)
- [Proposal 5.5 What data the agents can see](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-5-llm-integration.md#what-data-the-agents-can-see)
- [AI spec 3. Data contracts](https://github.com/codeofduty3/loansight/blob/8132fe8fd59ac97a362255f683764db284078b58/docs/ai_technical_specification.md#3-data-contracts)
- [`docs/api/openapi.yaml`](https://github.com/codeofduty3/loansight/blob/staging/docs/api/openapi.yaml)
- [`tests/fixtures/README.md`](https://github.com/codeofduty3/loansight/blob/staging/tests/fixtures/README.md)
- [`docs/data.md` Serving file](https://github.com/codeofduty3/loansight/blob/staging/docs/data.md#serving-file): every serving table, one column per row with type and meaning, and what changed since the proposal

**Checklist**
- [ ] `common/loansight_common/schemas.py`: column names and types for every gold and serving table, and the `serving/current.json` format
- [ ] `make fixture`: a script that builds `tests/fixtures/loansight_fixture.duckdb` (a few thousand loans, 3 releases) and `tests/fixtures/serving/current.json`, under 5 MB. The fixture is built from real loans in the 20% sample, and this repo is public, so the `.duckdb` and its inputs aren't committed: DVC keeps them in the private remote `s3://damg7245-codeofduty3/loansight/dvc/`, and Git has only the `.dvc` pointer files and `current.json`. `make fixture-pull` downloads the fixture; Kahan and Julio have access through the IAM group `loansight-dvc-writers`
- [ ] CI pulls the fixture with DVC before the `common` tests, signing in through GitHub OIDC as the read-only role `loansight-ci-dvc-read` (repo variable `AWS_CI_ROLE_ARN`, created by `infra/bootstrap/dvc_access.sh`). Without the file, the fixture tests skip locally and fail in CI
- [ ] `fairness_report` HMDA bands come from real HMDA 2024 and 2025 metro counts (`make fixture-hmda`). Fannie Mae's `msa` moved to the 2023 OMB delineations in the second half of 2025, so a release before the change needs old metro codes mapped to new ones before it joins `hmda_context`; the fixture builds that map from the sample. Recorded in the HMDA context section of `docs/data.md`
- [ ] `fairness_report.group_type`: `state`, `hmda_minority`, `hmda_age62` (bands from D6); update `docs/api/openapi.yaml` to match
- [ ] `fairness_report.recall` (decimal, null until outcomes are complete): share of the group's defaults that were flagged. It isn't in proposal 5.4's column list but is in `FairnessReport` in `docs/api/openapi.yaml` and in `docs/evaluation.md`
- [ ] `watchlist` has no `in_review_queue` or `queue_rank` columns ([#67](https://github.com/codeofduty3/loansight/issues/67)): the API builds the review queue per request from `list = hidden`, `change_since_previous` in (`new`, `switched_list`) and `rank`, minus loans reviewed in SQLite, so the queue can backfill. `in_review_queue` stays in the API responses, computed per request
- [ ] Contract test: the fixture, and later the real serving file, pass the same schema check
- [ ] Julio reviews the schemas; Kahan confirms the agents' tables are covered
- [ ] One entry per column in `schemas.py`, each with its own type and description. Proposal 5.4 lists some columns together in one row with their types in order (for example `previous_list`, `previous_rank` | string, int is two columns, not one holding two values). Split them all: every table's `loan_id`, `release_month` keys; `watchlist` `previous_list`, `previous_rank`; `model_registry` `train_rows`, `train_loans`, `calib_a`, `calib_b`, `calib_mean_pred`, `calib_actual`, plus the new `calib_mean_pred_raw` ([#69](https://github.com/codeofduty3/loansight/issues/69)); `hmda_context` `msa`, `hmda_year`, `applications`, `originations`, `denials`; `fairness_report` `release_month`, `list`, `active_loans`, `flagged_loans`, `mean_pd`, `actual_rate`
- [ ] Docs: keep the [Serving file](https://github.com/codeofduty3/loansight/blob/staging/docs/data.md#serving-file) section of `docs/data.md` in step with `schemas.py`: the same tables, columns, types and meanings.

**Done when:** Kahan and Dany can build the API, the agents and the app against the fixture alone. This unblocks P1, P2, A2 and U1.

## M1–M2 Data (Julio)

### D1 Fannie Mae ingestion to the final design ([#13](https://github.com/codeofduty3/loansight/issues/13))
**Owner:** Julio · **Due:** Dec 8 · **Milestone:** M1 Ingestion · **Labels:** P0, area:data · **Depends on:** S4

**Goal:** the download DAG covers every acquisition quarter and records what it downloaded.

**Read first**
- [Proposal 5.3 Pipeline orchestration (Airflow)](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-3-architecture.md#pipeline-orchestration-airflow): the `fannie_release` DAG and its task table
- [Proposal 5.1 Data sources](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-1-data-sources.md)
- [Ingestion README: Fannie Mae access](https://github.com/codeofduty3/loansight/blob/dcb8318d71677b0d5ee0d0e5a1de8859f21864b6/code/ingestion/README.md#fannie-mae-access-api-mode-or-drop-folder)
- [Notebook 01: ingestion and sampling](https://github.com/codeofduty3/loansight/blob/staging/research/notebooks/01_ingestion_and_sampling.ipynb)

**Checklist**
- [ ] Scope 2019 Q1 → the newest acquisition quarter (the prototype stops at 2021 Q4)
- [ ] `detect_release` short circuit; a fresh signed link on every retry; at most two quarters at a time; SHA-256, size and row count in the manifest
- [ ] Bronze path `bronze/fannie_mae/zip/{release}/{yyyyQq}.zip`
- [ ] Unit tests with the API mocked

**Done when:** a mocked run lists every quarter, downloads two at a time, and writes a manifest.

### D2 Measure one full release on the processing instance ([#14](https://github.com/codeofduty3/loansight/issues/14))
**Owner:** Julio · **Due:** Dec 8 · **Milestone:** M2 Pipeline + backfill · **Labels:** P0, area:data, area:infra

**Goal:** real numbers to size the instance and plan the backfill.

**Read first**
- [Proposal 6.1 Milestones (M2)](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/06-plan-and-timeline.md#61-milestones)
- [Proposal 5.3 Infrastructure (Terraform)](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-3-architecture.md#infrastructure-terraform)
- [Ingestion README: Sizing notes](https://github.com/codeofduty3/loansight/blob/dcb8318d71677b0d5ee0d0e5a1de8859f21864b6/code/ingestion/README.md#sizing-notes)
- [EC2 setup (prototype)](https://github.com/codeofduty3/loansight/blob/dcb8318d71677b0d5ee0d0e5a1de8859f21864b6/code/ingestion/deploy/ec2/README.md)

**Checklist**
- [ ] Time, disk, memory, serving file size (against the 5 GB limit), lookup time for a loan not on the list
- [ ] Confirm r6i.2xlarge with 200 GB, or change it; post the numbers in this issue and in `docs/operations.md`

**Done when:** the numbers are posted and D5's runtime estimate follows from them.

### D3 Layout gate, silver, reconcile_months, dq_silver ([#15](https://github.com/codeofduty3/loansight/issues/15))
**Owner:** Julio · **Due:** Dec 9 · **Milestone:** M2 Pipeline + backfill · **Labels:** P0, area:data · **Depends on:** D1

**Goal:** typed silver tables that only change when the checks pass.

**Read first**
- [Proposal 5.3: the `fannie_release` DAG and task table](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-3-architecture.md#pipeline-orchestration-airflow), the rows for `gate_layout`, `spark_to_silver`, `reconcile_months` and `dq_silver`
- [Proposal 5.4 Data processing](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-4-data-processing.md)
- [Notebook 02: schema and data quality](https://github.com/codeofduty3/loansight/blob/staging/research/notebooks/02_schema_and_data_quality.ipynb)

**Checklist**
- [ ] `layouts.yaml` with field-count detection; an unknown layout stops the run
- [ ] Silver partitioned by `acq_quarter`, written to a temporary path and moved into place after the checks pass
- [ ] `reconcile_months`: fingerprints; a correction under 1% rewrites the quarter; anything else stops the run
- [ ] Integration test on `tests/fixtures/fannie_sample/`, including a corrupted file the checks must stop

**Done when:** the integration test passes in CI, and a corrupted file stops the run without touching silver.

### D4 Snapshots, outcomes, dq_gold ([#16](https://github.com/codeofduty3/loansight/issues/16))
**Owner:** Julio · **Due:** Dec 9 · **Milestone:** M2 Pipeline + backfill · **Labels:** P0, area:data · **Depends on:** D3, S2

**Goal:** one point-in-time snapshot per loan per release, and the 12-month outcomes.

**Read first**
- [`docs/model.md` 2. The prediction](https://github.com/codeofduty3/loansight/blob/staging/docs/model.md#2-the-prediction-dependent-variable), [3. Data timing rules](https://github.com/codeofduty3/loansight/blob/staging/docs/model.md#3-data-timing-rules), [4. Inputs](https://github.com/codeofduty3/loansight/blob/staging/docs/model.md#4-inputs-independent-variables), [5. Snapshot table](https://github.com/codeofduty3/loansight/blob/staging/docs/model.md#5-snapshot-table)
- [Proposal 5.4 Gold table design](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-4-data-processing.md#gold-table-design)
- [Notebook 03: default label](https://github.com/codeofduty3/loansight/blob/staging/research/notebooks/03_default_label.ipynb)
- [`common/README.md`](https://github.com/codeofduty3/loansight/blob/staging/common/README.md): labels and features go in `common/`

**Checklist**
- [ ] `common/loansight_common/labels.py` and `features.py`, matching notebooks 03 and 07–09
- [ ] `gold/loan_snapshots/release=t` and `gold/loan_outcomes` (`so_far` / `complete`)
- [x] Added Dec 11, 2026 (one-list design): five new `gold/loan_snapshots` columns for `L_trouble_v2`, listed in the [`gold/loan_snapshots` table in `docs/data.md`](https://github.com/codeofduty3/loansight/blob/staging/docs/data.md#goldloan_snapshots): `consec_late`, `worst_dq_12m`, `cures_36m`, `forb_months_12m`, `servicer`; in `features.py`, `schemas.py` and the Spark job, and the fixture rebuilt. R2 needs them to train in the pipeline. `servicer` also needed field 6 in silver (`servicer_name`), so silver is rebuilt once (D5's backfill, both steps)
- [ ] `dq_gold`: rebuild a sample with later months blanked, and the features must match; one row per loan per release
- [ ] Unit tests for the forbearance, prepayment and cured-loan edge cases
- [ ] Docs: [`docs/data.md`](https://github.com/codeofduty3/loansight/blob/staging/docs/data.md) (sources, layers, gold tables, checks)

**Done when:** on the sample, the label and features match notebook 09's numbers, and the point-in-time test passes.

### D5 Backfill steps 1–2 ([#17](https://github.com/codeofduty3/loansight/issues/17))
**Owner:** Julio · **Due:** Dec 10 (noon) · **Milestone:** M2 Pipeline + backfill · **Labels:** P0, area:data · **Depends on:** D4, D2

**Goal:** snapshots and outcomes for every quarter-end since March 2019, so R4 can run.

**Read first**
- [Proposal 5.3: "Backfill (first run only)"](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-3-architecture.md#pipeline-orchestration-airflow), under "Rules that hold across every task"
- [Proposal 6.2 Timeline](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/06-plan-and-timeline.md#62-timeline)

**Checklist**
- [ ] Load every quarter once; snapshots and outcomes for the 29 quarter-ends from March 2019
- [ ] `fannie_release` triggered with a `release` parameter (skips download and silver)
- [ ] Start it Wednesday evening so it runs overnight; tell Dany as soon as March 2019 – June 2025 are ready (for R4). If it isn't done by Thursday noon, say so in this issue: R4 switches to the minimum version
- [ ] Docs: the backfill section of [`docs/operations.md`](https://github.com/codeofduty3/loansight/blob/staging/docs/operations.md) (how to run it, how long it took, what it cost)

**Done when:** `gold/loan_snapshots` and `gold/loan_outcomes` exist for every release, and the counts are posted here.

### D6 HMDA annual DAG and hmda_context ([#18](https://github.com/codeofduty3/loansight/issues/18))
**Owner:** Julio · **Due:** Dec 10 · **Milestone:** M2 Pipeline + backfill · **Labels:** P1, area:data · **Depends on:** S4

**Goal:** metro-level HMDA context for the fairness check.

**Read first**
- [Proposal 5.3 DAG table (`hmda_annual`)](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-3-architecture.md#pipeline-orchestration-airflow)
- [Proposal 5.4 Gold table design (`hmda_context`)](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-4-data-processing.md#gold-table-design)
- [Notebook 04: context sources](https://github.com/codeofduty3/loansight/blob/staging/research/notebooks/04_context_sources.ipynb)

**Checklist**
- [ ] `hmda_annual` → `silver/hmda_clean` → `gold/hmda_context` (metro × year: `denial_rate`; `minority_share` and `minority_band`; `age_known`, `age62_share` and `age62_band`; bands are `low` / `middle` / `high`, thirds of metros in that year; keep `applicant_age_above_62` in silver)
- [ ] Never joined to a loan row; tests for the aggregation, including `age62_share` and leaving out applications with no age (`8888`)
- [ ] Replace the S2 stopgap: S2 ([#12](https://github.com/codeofduty3/loansight/issues/12)) built a minimal version of this aggregation, `tests/fixtures/pull_hmda.py` (`make fixture-hmda`, HMDA 2024 and 2025 only), to feed the fixture's `fairness_report` bands. Once `gold/hmda_context` exists, make `tests/fixtures/build_fixture.py` read it, then delete `pull_hmda.py` and the `fixture-hmda` target, so the fixture and production use one definition. What S2 found about the source: the CFPB CSV endpoint takes at most two filters (filter `action_taken` after download); Python `urllib` gets a 403 where `curl` works, and repeated queries redirect to cached files on files.ffiec.cfpb.gov; a year is about 2.5 GB, so pull state by state and save each state's counts so a rerun resumes. Fannie Mae's `msa` moved to the 2023 OMB delineations during the second half of 2025 (53 codes changed, 5 became `00000`), and HMDA 2024 onward uses the new codes, so releases before the switch need an old-to-new map before R5 joins `hmda_context`; see the HMDA context section of `docs/data.md`
- [ ] Docs: in the `hmda_context` table in [`docs/data.md`](https://github.com/codeofduty3/loansight/blob/staging/docs/data.md), give each column its own row and type. Split `msa`, `hmda_year` | string, int and `applications`, `originations`, `denials` | int, which read like one column holding several values.

**New columns in `hmda_context`** (added to proposal 5.4's design; one row per metro × HMDA year, as before)

| Column | Type | Meaning |
|---|---|---|
| `age_known` | int | Applications with a known age (`applicant_age_above_62` is `Yes` or `No`); same applications as the other counts (conventional home purchase and refinance) |
| `age62_share` | decimal | Applications with `applicant_age_above_62 = 'Yes'` / `age_known` |
| `age62_band` | string | `low`, `middle` or `high` (thirds of metros by `age62_share` in that year), like `minority_band` |

`applicant_age_above_62` comes from the full HMDA file; the aggregations endpoint the prototype used can't split by age. No denial-rate band: `denial_rate` stays an informational column.

**Done when:** `gold/hmda_context` covers 2019 onward, and R5 can join it to the list and the review queues by metro.

### D7 Wire the risk tasks into the DAG; export_serving and write_manifest ([#19](https://github.com/codeofduty3/loansight/issues/19))
**Owner:** Julio · **Due:** Dec 10 · **Milestone:** M2 Pipeline + backfill · **Labels:** P0, area:data · **Depends on:** D5, R2, R5

**Goal:** one DAG run goes from a new release to a new serving file. Pair with Dany on the risk tasks.

**Read first**
- [Proposal 5.3: the `fannie_release` DAG](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-3-architecture.md#pipeline-orchestration-airflow), the rows from `rules_and_tiers` through `write_manifest`, and the `weekly_run` controller (now `daily_run`: see the checklist)
- [`risk/README.md`](https://github.com/codeofduty3/loansight/blob/staging/risk/README.md): the functions to call
- [`docs/model.md` 7.2 Retraining each release](https://github.com/codeofduty3/loansight/blob/staging/docs/model.md#72-retraining-each-release-walk-forward)

**Checklist**
- [ ] Airflow tasks call the `risk/` functions: `rules_and_tiers`, `retrain_model`, `champion_check`, `score_trouble_loans`, `order_check`, `build_watchlist`, `fairness_report`
- [ ] `export_serving` writes `serving/{release}/loansight.duckdb`, then `current.json` last; the file passes S2's contract test
- [ ] `daily_run` with `stop_instance` (`all_done`), an 8-hour timeout, `rag_refresh` and `watch_glossary`. Daily, not weekly: the proposal's `weekly_run` became `daily_run` when the team moved to a daily check for a new Fannie Mae release. EventBridge starts the instance every day (I2, #39), so `stop_instance` must stop it after every run, including the runs that find no new release
- [ ] Backfill steps 3–4 (oldest release first), then one final export
- [ ] Docs: the "new release" and "rerun a failed task" sections of [`docs/operations.md`](https://github.com/codeofduty3/loansight/blob/staging/docs/operations.md); the DAG section of [`docs/architecture.md`](https://github.com/codeofduty3/loansight/blob/staging/docs/architecture.md)

**Done when:** a run on the latest release produces a serving file that the API on staging can read.

## M3 Rules and model (Dany)

### R1 Rules engine and tiers ([#20](https://github.com/codeofduty3/loansight/issues/20))
**Owner:** Dany · **Due:** Dec 8 · **Milestone:** M3 Rules, model, check · **Labels:** P0, area:risk

**Goal:** the payment-trouble flag and tier for every active loan.

**Read first**
- [`docs/model.md` 6.1 Payment-trouble list](https://github.com/codeofduty3/loansight/blob/staging/docs/model.md#61-payment-trouble-list)
- [Proposal 5.4 Labels, rules and the model](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-4-data-processing.md#labels-rules-and-the-model)
- Notebooks [07: simple rules](https://github.com/codeofduty3/loansight/blob/staging/research/notebooks/07_rules_baseline.ipynb) and [09: model vs rules after the pandemic](https://github.com/codeofduty3/loansight/blob/staging/research/notebooks/09_model_vs_rules_2024.ipynb)

**Checklist**
- [ ] R1–R4, R9 and tiers 1–4 in `risk/loansight_risk/rules.py`, with `rules_version` and the `tier_reason` text
- [ ] Order within a tier, per [`docs/model.md` 6.1](https://github.com/codeofduty3/loansight/blob/staging/docs/model.md#61-payment-trouble-list): tier 1 sorts by months behind first; tier 2 puts loans in forbearance first, then most late months in the last 12; tier 4 sorts by late months in the last 12 first; then most recent late payment and lowest credit score in every tier (r2, 6.1.2)
- [ ] The same order in `tests/fixtures/build_fixture.py` (rank), the `rank` description in `common/loansight_common/schemas.py` and and `docs/api/openapi.yaml`
- [ ] Unit tests for each rule and tier boundary

**Done when:** on the sample, the tier shares and default rates match notebook 09, and the defaults in the top 10% of tiers 2 and 4 match [`docs/model.md` 6.1.1](https://github.com/codeofduty3/loansight/blob/staging/docs/model.md#611-evidence-for-the-tiers-and-their-order).

### R2 Retrain, calibration, champion check, scoring ([#21](https://github.com/codeofduty3/loansight/issues/21))
**Owner:** Dany · **Due:** Dec 9 · **Milestone:** M3 Rules, model, check · **Labels:** P0, area:risk · **Depends on:** R1

**Goal:** the model that can order the tiers (`L_trouble_v2`), retrained each release on payment-trouble loans and kept only when it wins.

**Read first**
- [`docs/model.md` 4.2.1 The six `L_trouble_v2` changes](https://github.com/codeofduty3/loansight/blob/staging/docs/model.md#421-the-six-l_trouble_v2-changes), [6.2 Order inside a tier](https://github.com/codeofduty3/loansight/blob/staging/docs/model.md#62-order-inside-a-tier-the-rule-or-the-model), [7. How the model is trained](https://github.com/codeofduty3/loansight/blob/staging/docs/model.md#7-how-the-model-is-trained), [8. Evaluation and decision rules](https://github.com/codeofduty3/loansight/blob/staging/docs/model.md#8-evaluation-and-decision-rules-planned)
- [Proposal 5.7 Evaluation: decision rules 1–2](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-7-evaluation.md)
- [AI spec 4. Default-risk model](https://github.com/codeofduty3/loansight/blob/8132fe8fd59ac97a362255f683764db284078b58/docs/ai_technical_specification.md#4-default-risk-model): the JSON model format to reuse

**Checklist**
- [ ] Logistic regression on the payment-trouble (R9) loans of the 8 latest complete releases, with the inputs in model.md 4.2.1; calibrate on the held-out release's R9 loans; Brier score before and after
- [ ] Champion check under decision rule 1 (top 10% of tiers 1, 2 and 4); a `model_registry` row per retrain
- [ ] Order check under decision rule 2: each tier's first 50 by the model and by the rule on the held-out release (`order_defaults_model`, `order_defaults_rule`); a tier uses the model when the model's sum over the latest 4 checks is higher
- [ ] Model saved as JSON (no pickle); `score_trouble_loans` writes `loan_scores` (`rank_in_tier`)
- [ ] Docs: [`docs/model.md`](https://github.com/codeofduty3/loansight/blob/staging/docs/model.md), updated as built

**Done when:** a walk-forward retrain on the sample reproduces the defaults in each tier's first 50 in [`risk/analysis/queue_v2_r2/`](https://github.com/codeofduty3/loansight/blob/staging/risk/analysis/queue_v2_r2/README.md) within noise.

### R3 14-release check: code and a dry run on the 20% sample ([#22](https://github.com/codeofduty3/loansight/issues/22))
**Closed Dec 13, 2026; merged into R4.** The comparison it asked for was already run on the 20% sample ([`risk/analysis/queue_v2_r2/`](https://github.com/codeofduty3/loansight/blob/staging/risk/analysis/queue_v2_r2/README.md), [`docs/model.md` 6.2 and 7.3](https://github.com/codeofduty3/loansight/blob/staging/docs/model.md#62-order-inside-a-tier-the-rule-or-the-model)). What was left, the rule-0 code with its verdict and output and the dry run on the sample, is now the first two checklist items of R4.

### R4 14-release check on all loans ([#23](https://github.com/codeofduty3/loansight/issues/23))
**Owner:** Dany · **Due:** Dec 10 · **Milestone:** M3 Rules, model, check · **Labels:** P0, area:risk · **Depends on:** R2, D5

**Goal:** the reported result, on every loan, for March 2022 – June 2025.

**Read first**
- [Proposal 5.7 Evaluation and testing](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-7-evaluation.md)
- [Proposal 6.2 Timeline](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/06-plan-and-timeline.md#62-timeline) and [`docs/model.md` 11. Minimum version](https://github.com/codeofduty3/loansight/blob/staging/docs/model.md#11-minimum-version-if-time-is-short)

**Checklist**
- [ ] Code decision rule 0 ([`docs/model.md` 8](https://github.com/codeofduty3/loansight/blob/staging/docs/model.md#8-evaluation-and-decision-rules-planned)) on top of the walk-forward order check in `retrain.py`: for each tier, defaults in the first 50 under the order check's choice against the first 50 by the r2 rule order; 95% bootstrap interval resampling the loans in one queue but not the other, within each release; one table per release and by training period (with and without 2020); the verdict computed automatically; output to `gold/design_check` and a markdown report. Add tests
- [ ] Dry run on the 20% sample (first 10 per tier) before the real run: it must produce the per-release table and a verdict, and match the totals in `docs/model.md` 7.3. No change to the pass rule after this
- [ ] Run on all 14 releases on the loans **outside** the 20% development sample (decision rule 0 in [`docs/model.md` 8](https://github.com/codeofduty3/loansight/blob/staging/docs/model.md#8-evaluation-and-decision-rules-planned)); report each release and tier separately; record the design decision. If it fails, every tier uses the rule
- [ ] The same run writes the scores for the replay releases
- [ ] Docs: the design-check section of [`docs/evaluation.md`](https://github.com/codeofduty3/loansight/blob/staging/docs/evaluation.md), with the per-release table and the decision

**Done when:** the decision is written in `docs/evaluation.md` and shown on the app's Releases and model page.

### R5 Watchlist, review queue, list movement, fairness ([#24](https://github.com/codeofduty3/loansight/issues/24))
**Owner:** Dany · **Due:** Dec 10 · **Milestone:** M3 Rules, model, check · **Labels:** P1, area:risk · **Depends on:** R2, D6

**Goal:** the payment-trouble list with each tier in its order, the review queues, how loans moved since last release, and the fairness report.

**Read first**
- [`docs/model.md` 6. The list](https://github.com/codeofduty3/loansight/blob/staging/docs/model.md#6-the-list)
- [Proposal 5.4 Gold table design](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-4-data-processing.md#gold-table-design) (`watchlist`, `list_movement`, `fairness_report`)
- [Proposal 5.7: fairness check](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-7-evaluation.md)

**Checklist**
- [ ] `build_watchlist`: every payment-trouble loan with `rank`, `rank_in_tier`, `order_source` (each tier's order from the order check), `previous_tier`, `previous_rank` and `change_since_previous`, without `in_review_queue` or `queue_rank`. The API builds each tier's 50-loan review queue on each request in `rank_in_tier` order, leaving out reviewed loans and backfilling (P2)
- [ ] `list_movement` (from and to status)
- [ ] `fairness_report`: flag rate, precision and recall for the list and the review queues (`scope`), by state and by HMDA metro band (`minority_band` and `age62_band`, thirds of metros, from D6), saying that metro-level data can't show how any individual was treated
- [ ] Docs: the fairness section of [`docs/evaluation.md`](https://github.com/codeofduty3/loansight/blob/staging/docs/evaluation.md)

**Done when:** all three tables exist for the fixture's releases and pass S2's schema check.

## M4 Agents (Kahan)

### A1 Move model calls to LiteLLM; drop score_loan and /score ([#25](https://github.com/codeofduty3/loansight/issues/25))
**Owner:** Kahan · **Due:** Dec 8 · **Milestone:** M4 Agents · **Labels:** P0, area:ai · **Depends on:** S4

**Goal:** every LLM call goes through one logged gateway, and scores come only from the pipeline.

**Read first**
- [Proposal 5.5 LLM integration](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-5-llm-integration.md)
- [Proposal 10. Token and cost report](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/10-token-and-cost.md): what `llm_calls` must log
- [AI spec 11. Observability and cost](https://github.com/codeofduty3/loansight/blob/8132fe8fd59ac97a362255f683764db284078b58/docs/ai_technical_specification.md#11-observability-and-cost), [13. Roadmap](https://github.com/codeofduty3/loansight/blob/8132fe8fd59ac97a362255f683764db284078b58/docs/ai_technical_specification.md#13-roadmap-to-the-final-delivery)

**Checklist**
- [ ] `llm_config.yaml` (default and fallback); a callback that logs every call to `llm_calls` (agent, model, input, cached and output tokens, latency, cost)
- [ ] Remove `score_loan`, `/score` and `ai/loansight_ai/models/`; update the tests

**Done when:** no code calls a provider SDK directly, and every test call shows up in `llm_calls`.

### A2 MCP server on the serving contract ([#26](https://github.com/codeofduty3/loansight/issues/26))
**Owner:** Kahan · **Due:** Dec 9 · **Milestone:** M4 Agents · **Labels:** P0, area:ai · **Depends on:** S2, A1

**Goal:** the six MCP tools read the real table layout.

**Read first**
- [Proposal 5.5 MCP server tools](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-5-llm-integration.md#mcp-server-tools) and [What data the agents can see](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-5-llm-integration.md#what-data-the-agents-can-see)
- [AI spec 5. MCP server architecture](https://github.com/codeofduty3/loansight/blob/8132fe8fd59ac97a362255f683764db284078b58/docs/ai_technical_specification.md#5-mcp-server-architecture-)
- `common/loansight_common/schemas.py` (from S2)
- [`docs/data.md` Serving file](https://github.com/codeofduty3/loansight/blob/staging/docs/data.md#serving-file): every serving table, one column per row with type and meaning, and what changed since the proposal

**Checklist**
- [ ] `get_loan`, `search_guidance`, `run_sql`, `list_tables`, `describe_table`, `schema_overview`, over the S2 fixture
- [ ] The SQL allowlist uses the gold and serving table names from `common/`; the 28 attack tests still pass
- [ ] `watchlist` no longer has `in_review_queue` or `queue_rank` ([#67](https://github.com/codeofduty3/loansight/issues/67), S2): proposal 5.5 lists `in_review_queue` among the columns the agents can see, but the review queue is now built by the API per request from the reviews in SQLite, which agents can't read. `describe_table` and `schema_overview` should not mention these columns, and questions about the review queue are out of scope for `run_sql`
- [ ] Read `serving/current.json` with `ServingPointer` from `common/` (S2): it has no `data_version`, so use `sha256` (or `live_release` + `model_version`) to detect a new file and scope the cache; `path` is relative to the folder above `serving/` (`tests/fixtures/` for the fixture, the bucket root in S3), as `check_serving` resolves it. `build_snapshot.py`'s pointer format goes away
- [ ] Docs: the MCP tools section of [`docs/agents.md`](https://github.com/codeofduty3/loansight/blob/staging/docs/agents.md) (one row per tool: its inputs, what it returns, the tables it reads), written as you build it.

**Done when:** the agent tests pass against the fixture, with no table names hard-coded outside `common/`.

### A3 Shared response shape for /ask and /explain, with the template fallback ([#27](https://github.com/codeofduty3/loansight/issues/27))
**Owner:** Kahan · **Due:** Dec 8 · **Milestone:** M4 Agents · **Labels:** P0, area:ai, area:api · **Depends on:** A1

**Goal:** both agents return the response the API spec promises, even when the LLM fails.

**Read first**
- [Proposal 5.5 Agent inputs and outputs](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-5-llm-integration.md#agent-inputs-and-outputs)
- [`docs/api/openapi.yaml`](https://github.com/codeofduty3/loansight/blob/staging/docs/api/openapi.yaml): `/ask`, `/explain` and their schemas
- [Proposal 5.6 Guardrails and fallbacks](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-6-guardrails.md)

**Checklist**
- [ ] Pydantic models that match `openapi.yaml`
- [ ] The template explanation is built only from the loan's facts, and is used when the LLM and the fallback provider both fail

**Done when:** a test with the LLM forced to fail still returns a valid `/explain` response.

### A4 Guidance corpus: add the Servicing Guide and glossary ([#28](https://github.com/codeofduty3/loansight/issues/28))
**Owner:** Kahan · **Due:** Dec 9 · **Milestone:** M4 Agents · **Labels:** P1, area:ai · **Depends on:** S4

**Goal:** explanations can cite the Servicing Guide and glossary, and only changed passages are re-embedded.

**Read first**
- [AI spec 7. RAG architecture](https://github.com/codeofduty3/loansight/blob/8132fe8fd59ac97a362255f683764db284078b58/docs/ai_technical_specification.md#7-rag-architecture-)
- [Proposal 5.3 DAG table (`rag_refresh`)](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-3-architecture.md#pipeline-orchestration-airflow)

**Checklist**
- [ ] Content-hash embedding cache; re-embed only changed passages; output to `rag/{corpus_version}/`
- [ ] `rag_refresh` callable from Airflow (Julio wires it in D7)

**Done when:** a second run with no source changes re-embeds nothing.

### A5 Guardrails, response cache, request limits ([#29](https://github.com/codeofduty3/loansight/issues/29))
**Owner:** Kahan · **Due:** Dec 9 · **Milestone:** M4 Agents · **Labels:** P0, area:ai · **Depends on:** A3

**Goal:** unsafe questions and answers are stopped, and repeat requests are cheap.

**Read first**
- [Proposal 5.6 Guardrails and fallbacks](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-6-guardrails.md)
- [AI spec 8. Guardrails](https://github.com/codeofduty3/loansight/blob/8132fe8fd59ac97a362255f683764db284078b58/docs/ai_technical_specification.md#8-guardrails-)
- [`docs/model.md` 4.5 Not used: protected characteristics and proxies](https://github.com/codeofduty3/loansight/blob/staging/docs/model.md#45-not-used-protected-characteristics-and-proxies)

**Checklist**
- [ ] The credit-decision language check; the protected-characteristic refusal; the prompt-injection screen
- [ ] Response cache per loan and model version; prompt caching of static prefixes; per-key rate limits
- [ ] Docs: [`docs/agents.md`](https://github.com/codeofduty3/loansight/blob/staging/docs/agents.md) (router, agents, MCP tools, guardrails, fallbacks; start from `ai/SPEC.md`)

**Done when:** each guardrail has a test, and a repeated `/explain` is served from the cache.

### A6 Golden set (50), red-team set and llm-eval.yml ([#30](https://github.com/codeofduty3/loansight/issues/30))
**Owner:** Kahan · **Due:** Dec 10 · **Milestone:** M4 Agents · **Labels:** P0, area:ai, area:ci · **Depends on:** A2

**Goal:** a repeatable measure of agent accuracy and safety that runs in CI.

**Read first**
- [Proposal 5.7: LLM evaluation framework](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-7-evaluation.md)
- [AI spec 12. Testing and evaluation](https://github.com/codeofduty3/loansight/blob/8132fe8fd59ac97a362255f683764db284078b58/docs/ai_technical_specification.md#12-testing-and-evaluation)
- [Proposal 9.1 KPIs](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/09-outcomes-and-metrics.md#91-kpis): 85% accuracy, the faithfulness target

**Checklist**
- [ ] 50 Portfolio Analyst questions, with answers computed in SQL on the fixture (and later on the real file); measure execution accuracy and answer correctness
- [ ] Red-team set: injection, demographic inference, non-SELECT SQL; report the blocked count with the set size
- [ ] `.github/workflows/llm-eval.yml`: replay recorded responses on PRs that touch prompts, agents or guardrails; a live run on manual dispatch only (it uses secrets)

**Done when:** `llm-eval.yml` runs on a PR and reports accuracy and the blocked count.

### A7 Risk Explainer rubric with an LLM judge ([#31](https://github.com/codeofduty3/loansight/issues/31))
**Owner:** Kahan · **Due:** Dec 11 (morning) · **Milestone:** M4 Agents · **Labels:** P1, area:ai · **Depends on:** A6

**Goal:** a faithfulness score for explanations, checked against human grades.

**Read first**
- [Proposal 5.7: rubric grading for the Risk Explainer](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-7-evaluation.md)

**Checklist**
- [ ] Faithfulness, citations, clarity and prohibited content, each scored 1–5
- [ ] A 20% human spot-check: Dany and Julio each grade 10

**Done when:** the judge's scores and the human grades are within 0.5 on average.

### A8 Provider comparison ([#32](https://github.com/codeofduty3/loansight/issues/32))
**Owner:** Kahan · **Due:** Dec 11 (morning) · **Milestone:** M4 Agents · **Labels:** P1, area:ai · **Depends on:** A6, A7

**Goal:** choose the default and fallback LLM setups with evidence.

**Read first**
- [Proposal 5.7: provider comparison](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-7-evaluation.md)
- [Proposal 10. Token and cost report](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/10-token-and-cost.md)

**Checklist**
- [ ] Groq gpt-oss vs one Anthropic and one OpenAI model: correctness, schema and grounding pass rate, red-team blocked count, p95 latency, cost. _Run 2026-12-15 on OpenAI (the default since #160), Claude Haiku 5.5, Gemini 4 Hydrogen and Groq ([provider comparison](evaluation.md#provider-comparison))._
- [ ] The winner and runner-up go in `llm_config.yaml` _OpenAI, the winner, stays the default; the runner-up, Claude Haiku 5.5, is not added, because the API on AWS has no Anthropic key (2026-12-18)._
- [ ] Docs: the LLM section of [`docs/evaluation.md`](https://github.com/codeofduty3/loansight/blob/staging/docs/evaluation.md)

**Done when:** the comparison table is in `docs/evaluation.md` and `llm_config.yaml` matches it.

## M5 API

### P1 FastAPI skeleton: health, release switching, contract ([#33](https://github.com/codeofduty3/loansight/issues/33))
**Owner:** Dany · **Due:** Dec 9 · **Milestone:** M5 API · **Labels:** P0, area:api · **Depends on:** S2

**Goal:** the API reads the live release and reports its own health.

**Read first**
- [`api/README.md`](https://github.com/codeofduty3/loansight/blob/staging/api/README.md)
- [`docs/api/openapi.yaml`](https://github.com/codeofduty3/loansight/blob/staging/docs/api/openapi.yaml): `/health`, `/releases`, the description section
- [Proposal 5.3 Components (10. REST API)](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-3-architecture.md#components)

**Checklist**
- [ ] `/health` checks the serving file, S3, SQLite and the LLM
- [ ] Read `serving/current.json` every 15 minutes and switch releases without a restart
- [ ] `/releases` (with each tier's order, `tier_order`), `/model/registry` (with the order check)

**Done when:** pointing `current.json` at a new fixture release switches the API within one refresh.

### P2 Read endpoints, reviews and backups ([#34](https://github.com/codeofduty3/loansight/issues/34))
**Owner:** Dany · **Due:** Dec 10 · **Milestone:** M5 API · **Labels:** P0, area:api · **Depends on:** P1

**Goal:** every read endpoint in the spec, plus analyst reviews that survive a lost instance.

**Read first**
- [`docs/api/openapi.yaml`](https://github.com/codeofduty3/loansight/blob/staging/docs/api/openapi.yaml)
- [Proposal 5.3](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-3-architecture.md#pipeline-orchestration-airflow): the paragraph on the SQLite backups
- [Proposal 9.1 KPIs](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/09-outcomes-and-metrics.md#91-kpis): p95 under 1 second

**Checklist**
- [ ] `/loans/{loan_id}`, `/watchlist`, `/watchlist/summary`, `/watchlist/movement`, `/review-queue`, `/watchlist/{loan_id}/review`, `/reviews`, `/portfolio/summary`, `/fairness`
- [ ] Review queue, one per tier: in each tier, the 50 loans with the lowest `rank_in_tier` and no review for the release, computed per request; a confirmed or dismissed loan leaves and the next one fills in. Decisions are `confirm` / `dismiss` (renamed from `approve` / `reject`)
- [ ] `/reviews` for the confirmed-loans page: each reviewed loan at review time, at the live release, and its outcome so far from `loan_index`
- [ ] Reviews in SQLite; back up to S3 after each review and nightly; restore on startup
- [x] An API test for every endpoint; the `xfail` on `test_every_spec_operation_is_implemented` is removed now that P3 has landed
- [ ] Docs: keep `docs/api/openapi.yaml` the contract; any change goes in the same PR

**Done when:** every read endpoint passes its test on the fixture with p95 under 1 second.

### P3 /ask and /explain in the API ([#35](https://github.com/codeofduty3/loansight/issues/35))
**Owner:** Kahan · **Due:** Dec 10 · **Milestone:** M5 API · **Labels:** P0, area:api, area:ai · **Depends on:** P1, A3, A5

**Goal:** the agents behind the API, within the latency and cost targets.

**Read first**
- [`docs/api/openapi.yaml`](https://github.com/codeofduty3/loansight/blob/staging/docs/api/openapi.yaml): `/ask`, `/explain`
- [AI spec 9. API](https://github.com/codeofduty3/loansight/blob/8132fe8fd59ac97a362255f683764db284078b58/docs/ai_technical_specification.md#9-api-contract-c4-)
- [Proposal 5.5 Where the agents run](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-5-llm-integration.md#where-the-agents-run)

**Checklist**
- [ ] Wire the LangGraph agents into `api/` on the protected router; timeouts; confirmation for expensive queries; a label on low-confidence answers
- [ ] p95 under 10 seconds; tests with recorded LLM responses

**Done when:** the contract test passes with no `xfail`, and `/ask` works from the app on staging.

## M6 App (Dany)

### U1 App pages 1–4: the list and its review queues, confirmed loans and loan detail ([#36](https://github.com/codeofduty3/loansight/issues/36))
**Owner:** Dany · **Due:** Dec 10 · **Milestone:** M6 App · **Labels:** P0, area:app · **Depends on:** P1

**Goal:** analysts can work the payment-trouble list and its review queues and open any loan.

**Read first**
- Wireframes: [payment-trouble](https://github.com/codeofduty3/loansight/blob/staging/docs/images/wireframes/payment-trouble.png), [hidden-risk](https://github.com/codeofduty3/loansight/blob/staging/docs/images/wireframes/hidden-risk.png) (its review-queue layout, now one queue per tier), [loan-detail](https://github.com/codeofduty3/loansight/blob/staging/docs/images/wireframes/loan-detail.png)
- [Proposal 5.3 Components (11. Front end)](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-3-architecture.md#components)
- [`app/README.md`](https://github.com/codeofduty3/loansight/blob/staging/app/README.md)

**Checklist**
- [ ] Find a loan and the release selector on every page
- [ ] Payment-trouble list, showing which order each tier uses (rule or model); each tier's review queue (confirm or dismiss each flag, with an optional note on either; dismiss asks for confirmation; a reviewed loan leaves the queue and the next one appears); loan detail
- [ ] Confirmed-loans page (`GET /reviews`): every confirmed loan with when and by whom, its probability then, where it is at the live release, and whether it has defaulted since; filters for decision, release and reviewer; CSV download
- [ ] Talks only to the API

**Done when:** all four pages (the three above plus confirmed loans) work against the API on the fixture, with an AppTest for each.

### U2 App pages 5–8: portfolio, fairness, Ask, releases ([#37](https://github.com/codeofduty3/loansight/issues/37))
**Owner:** Dany · **Due:** Dec 11 (morning) · **Milestone:** M6 App · **Labels:** P1, area:app · **Depends on:** U1, P3, R4

**Goal:** the rest of the app, including the design-check result.

**Read first**
- Wireframes: [portfolio](https://github.com/codeofduty3/loansight/blob/staging/docs/images/wireframes/portfolio.png), [fairness](https://github.com/codeofduty3/loansight/blob/staging/docs/images/wireframes/fairness.png), [ask-loansight](https://github.com/codeofduty3/loansight/blob/staging/docs/images/wireframes/ask-loansight.png), [releases-and-model](https://github.com/codeofduty3/loansight/blob/staging/docs/images/wireframes/releases-and-model.png)
- [Proposal 5.3 Components (11. Front end)](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-3-architecture.md#components)

**Checklist**
- [ ] Portfolio dashboard; fairness view (with the limits of metro-level data stated; Group by: state, minority share, share of applicants 62+; columns: active loans, flag rate, precision, recall, gap vs all loans); Ask LoanSight (shows the SQL); releases and model (with the 14-release check, and each tier's order and order check per release); the fairness view shows the list and the review queues (`scope`)

**Done when:** all eight pages work on staging.

## M7 Deployment

### I1 Terraform: S3, IAM, ECR, API and processing instances, OIDC, budget ([#38](https://github.com/codeofduty3/loansight/issues/38))
**Owner:** Dany · **Due:** Dec 9 · **Milestone:** M7 Deployment · **Labels:** P0, area:infra

**Goal:** every AWS resource the API and the pipeline run on, in code, with team access to them, so the pipeline can be tested on AWS (D2) before I2 schedules it.

**Read first**
- [Proposal 5.3 Infrastructure (Terraform)](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-3-architecture.md#infrastructure-terraform)
- [`infra/README.md`](https://github.com/codeofduty3/loansight/blob/staging/infra/README.md) and [`infra/main.tf`](https://github.com/codeofduty3/loansight/blob/staging/infra/main.tf) (the file plan)
- [EC2 IAM policy (prototype)](https://github.com/codeofduty3/loansight/blob/dcb8318d71677b0d5ee0d0e5a1de8859f21864b6/code/ingestion/deploy/ec2/iam-policy.json)

**Checklist**
- [ ] `s3.tf`, `ecr.tf`, `api.tf`, `processing.tf`, `github_oidc.tf`, `budget.tf` as in the proposal's table, except the bucket: the data stays under `loansight/` in the existing course bucket `damg7245-codeofduty3`, which `s3.tf` looks up without changing its bucket-wide settings, and every role is limited to that prefix; state in `loansight/tfstate/`
- [ ] `processing.tf` (moved from I2 so D2 can run on AWS): r6i.2xlarge, 200 GB gp3, no inbound, Session Manager, a role that reads and writes the data bucket and can stop only its own instance; it is created stopped
- [ ] The processing instance runs a released image, not a copy of the code: ECR `loansight-pipeline` with the code and Compose file inside, pushed by `pipeline-image.yml` on merges to `staging` and `main` (and `make pipeline-image` for a branch); a service on the instance pulls the tag in `image-tag` and starts the stack on every boot
- [ ] The pipeline writes every key under `S3_ROOT=loansight` (manifests and gold were at the bucket's top level)
- [ ] CloudWatch: every container's output on both instances to `/loansight/api` and `/loansight/processing` (Docker's `awslogs` driver, capped local copy), and the group `/loansight/airflow-tasks` for I2; 30-day retention
- [ ] Parameter Store: the pipeline's settings and secrets under `/loansight/pipeline/` (one per `.env` variable), set by the team with `aws ssm put-parameter`; the processing instance writes `.env` from them on every start. Terraform grants the access (`parameters.tf`) but never holds the values
- [ ] Group `loansight-developers` (Kahan, Julio): read and write the data bucket; start, stop and Session Manager on the processing instance
- [ ] Caddy with HTTPS for the production and staging subdomains; Session Manager, no SSH
- [ ] Import the DVC access created by hand for S2 ([#12](https://github.com/codeofduty3/loansight/issues/12)) with [`infra/bootstrap/dvc_access.sh`](https://github.com/codeofduty3/loansight/blob/staging/infra/bootstrap/dvc_access.sh), listed under "Created by hand, to import" in `infra/README.md`: the GitHub OIDC provider and the role `loansight-ci-dvc-read` into `github_oidc.tf`, and the policy `LoansightDvcPush` and group `loansight-dvc-writers` into the IAM files; then delete the script. The bucket `damg7245-codeofduty3` also holds another project's public `lantern/` folder, so don't manage its bucket policy or any other bucket-wide setting
- [ ] Docs: the AWS resources section of [`docs/architecture.md`](https://github.com/codeofduty3/loansight/blob/staging/docs/architecture.md), and the start, connect and stop steps in the processing-instance section of [`docs/operations.md`](https://github.com/codeofduty3/loansight/blob/staging/docs/operations.md)

**Done when:** `terraform apply` creates everything from scratch, and `terraform plan` afterwards shows no changes.

### I2 EventBridge schedule; run the pipeline on AWS ([#39](https://github.com/codeofduty3/loansight/issues/39))
**Owner:** Julio · **Due:** Dec 11 (morning) · **Milestone:** M7 Deployment · **Labels:** P0, area:infra, area:data · **Depends on:** I1, D7

**Goal:** the daily pipeline runs on AWS by itself and stops itself.

**Read first**
- [Proposal 5.3 Pipeline orchestration (Airflow)](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-3-architecture.md#pipeline-orchestration-airflow): the run lifecycle and where Airflow runs
- [Proposal 5.3 Infrastructure (Terraform)](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-3-architecture.md#infrastructure-terraform)
- [Ingestion README: Running in AWS](https://github.com/codeofduty3/loansight/blob/dcb8318d71677b0d5ee0d0e5a1de8859f21864b6/code/ingestion/README.md#running-in-aws-required-for-the-project)

**Checklist**
- [ ] `schedule.tf`: a daily 06:00 UTC (1:00 AM EST) schedule (daily, not weekly as in the proposal: the team moved to a daily check for a new Fannie Mae release), with a role that can start only the processing instance; Airflow task logs to CloudWatch, not S3: set `AIRFLOW__LOGGING__REMOTE_LOGGING=True`, `AIRFLOW__LOGGING__REMOTE_BASE_LOG_FOLDER=cloudwatch://arn:aws:logs:us-east-1:910869613869:log-group:/loansight/airflow-tasks` and `AIRFLOW__LOGGING__REMOTE_LOG_CONN_ID=aws_default` (I1 creates the group and the permissions; the image already has the Amazon provider). The instance, its role and team access moved to I1 ([#38](https://github.com/codeofduty3/loansight/issues/38)) so D2 could run on AWS first; the instance runs the pipeline image I1 builds (see the processing-instance section of `docs/operations.md`). Stop it at the end of `daily_run` (D7, [#19](https://github.com/codeofduty3/loansight/issues/19)), every day, including the runs that find no new release
- [ ] One real `daily_run` end to end on AWS; the instance stops itself afterwards
- [ ] Docs: the processing-instance section of [`docs/operations.md`](https://github.com/codeofduty3/loansight/blob/staging/docs/operations.md): the daily schedule, the pipeline setup and the logs (I1 writes start, connect and stop)

**Done when:** a scheduled run completes and the instance is stopped afterwards.

### I3 deploy.yml and the Streamlit apps ([#40](https://github.com/codeofduty3/loansight/issues/40))
**Owner:** Dany · **Due:** Dec 10 · **Milestone:** M7 Deployment · **Labels:** P0, area:infra, area:ci · **Depends on:** I1

**Goal:** merging to `staging` or `main` deploys that environment.

**Read first**
- [Proposal 5.7 CI pipeline](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-7-evaluation.md)
- [AI spec 10. Deployment](https://github.com/codeofduty3/loansight/blob/8132fe8fd59ac97a362255f683764db284078b58/docs/ai_technical_specification.md#10-deployment)
- [`app/README.md`](https://github.com/codeofduty3/loansight/blob/staging/app/README.md): Streamlit Community Cloud settings

**Checklist**
- [ ] `.github/workflows/deploy.yml`: on push to `staging`, deploy the staging API and the `loansight-staging` app; on push to `main`, deploy production; AWS through OIDC
- [ ] API spec site in `deploy.yml`: when `docs/api/**` changes, push to `main` deploys `docs/api/` to [loansight-api-docs.vercel.app](https://loansight-api-docs.vercel.app) (`vercel deploy --prod`), and push to `staging` deploys a preview aliased to [loansight-api-docs-staging.vercel.app](https://loansight-api-docs-staging.vercel.app); secrets `VERCEL_API_DOCS_TOKEN` (a token scoped to the API docs project), `VERCEL_ORG_ID`, `VERCEL_PROJECT_ID`
- [ ] Codelab in `deploy.yml`: when `docs/codelab.md`, `docs/codelab/**` or `docs/images/**` changes, build with claat and deploy; push to `main` deploys [loansight-codelab.vercel.app](https://loansight-codelab.vercel.app), push to `staging` a preview aliased to [loansight-codelab-staging.vercel.app](https://loansight-codelab-staging.vercel.app); secrets `VERCEL_CODELAB_PROJECT_ID` and `VERCEL_CODELAB_TOKEN` (a token scoped to the codelab project), plus `VERCEL_ORG_ID`
- [ ] GitHub environments `staging` and `production` with their secrets; production needs a manual approval
- [ ] Production and staging URLs in the README
- [ ] Docs: the deploy, rollback (redeploy the previous image SHA) and secrets sections of [`docs/operations.md`](https://github.com/codeofduty3/loansight/blob/staging/docs/operations.md)

**Done when:** a merge to `staging` shows up on the staging app without manual steps.

### I4 Streamlit app on the API instance ([#119](https://github.com/codeofduty3/loansight/issues/119))
**Owner:** Dany · **Due:** Dec 16 · **Milestone:** M7 Deployment · **Labels:** P0, area:app, area:infra, area:ci · **Depends on:** I3

**Goal:** the Streamlit app runs on the API instance next to the API, one container per environment, behind HTTPS and a password, and deploys from `deploy.yml` like the API.

**Read first**
- [`docs/operations.md`: Environments, Deploy, Secrets](https://github.com/codeofduty3/loansight/blob/staging/docs/operations.md#environments)
- [`infra/templates/api-cloud-init.sh.tftpl`](https://github.com/codeofduty3/loansight/blob/staging/infra/templates/api-cloud-init.sh.tftpl): the instance's Compose stack, Caddyfile and `start.sh`
- [`.github/workflows/deploy.yml`](https://github.com/codeofduty3/loansight/blob/staging/.github/workflows/deploy.yml): the `api` job to mirror
- [AI spec 10. Deployment](https://github.com/codeofduty3/loansight/blob/8132fe8fd59ac97a362255f683764db284078b58/docs/ai_technical_specification.md#10-deployment): planned Streamlit Community Cloud

**Checklist**
- [ ] `app/Dockerfile`: installs from `app/requirements.txt`, no secrets in the image; `secrets.toml` written on the instance from Parameter Store at start and mounted read-only
- [ ] The app calls its environment's API over the instance's Docker network (`http://api-<environment>:8000`), so the API key never crosses the internet
- [ ] Caddy: HTTPS for `app.<ip>.sslip.io` and `staging-app.<ip>.sslip.io`, WebSocket through the proxy
- [ ] Access: the app opens on a sign-in step where the reviewer picks their name from the team list in Parameter Store (`access/reviewers`), remembered in the browser. Google sign-in (`st.login`) was dropped (#150 closed as not planned)
- [ ] `deploy.yml`: an `app` job that builds and pushes `loansight-app` to ECR and starts it through SSM when `app/` changes, with a health check (`/_stcore/health`) and rollback; production waits for the same approval as the API
- [ ] Terraform: ECR repository, IAM, Parameter Store record; `make tf-check` passes
- [ ] Memory: container limits; measure real use with `docker stats` on staging and record it with its date; if four containers don't fit in 4 GiB, propose the instance size
- [ ] Keep the Community Cloud apps until the new staging app is confirmed working; turning them off is Dany's call
- [ ] Docs: [`docs/operations.md`](https://github.com/codeofduty3/loansight/blob/staging/docs/operations.md#environments) Environments (with the measured memory), Deploy, Set up deploys, Rollback and Secrets; [`docs/architecture.md`](https://github.com/codeofduty3/loansight/blob/staging/docs/architecture.md#environments-staging-and-production) AWS resources and Environments; `app/README.md`; every other page that names Community Cloud. Format: [Writing a docs section](https://github.com/codeofduty3/loansight/blob/staging/docs/README.md#writing-a-docs-section).

**Done when:** on staging, the app is served over HTTPS from the instance behind a password, talks to the staging API internally, redeploys on merge to `staging` with a health check and rollback, memory is measured and recorded, and `make lint links test-repo tf-check` pass.

## M8 Testing and release

### T1 End-to-end test on staging ([#41](https://github.com/codeofduty3/loansight/issues/41))
**Owner:** Dany, Julio, Kahan · **Due:** Dec 11 (afternoon) · **Milestone:** M8 Testing and release · **Labels:** P0 · **Depends on:** D7, P3, U2, I2, I3

**Goal:** proof that the whole system works together before promotion.

**Read first**
- [Proposal 9.1 KPIs](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/09-outcomes-and-metrics.md#91-kpis)
- [Proposal 5.7 Testing](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-7-evaluation.md)

**Checklist**
- [ ] Fresh deploy from `staging`; every app page against the live serving file; the golden set against staging
- [ ] Bug bash: each person tests someone else's area for an hour and files `bug` issues
- [ ] Check every KPI and write the results in this issue

**Done when:** no open P0 bugs, and the KPI results are posted.

### T2 Promote staging to main ([#42](https://github.com/codeofduty3/loansight/issues/42))
**Owner:** Dany · **Due:** Dec 11 · **Milestone:** M8 Testing and release · **Labels:** P0 · **Depends on:** T1

**Goal:** release 1.0.

**Read first**
- [CONTRIBUTING.md: Branches](https://github.com/codeofduty3/loansight/blob/staging/CONTRIBUTING.md#branches)

**Checklist**
- [ ] PR `staging` → `main` with the change log (merge commit); production deploy; smoke test; tag `v1.0`

**Done when:** production serves the live release, and `v1.0` is tagged.

## M9 Polish (Friday afternoon, Dec 11)

### Z1 Token and cost report ([#43](https://github.com/codeofduty3/loansight/issues/43))
**Owner:** Kahan · **Due:** Dec 11 · **Milestone:** M9 Polish · **Labels:** P1, area:docs · **Depends on:** A8

**Goal:** the course's required token and cost report.

**Read first**
- [Proposal 10. Token and cost report](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/10-token-and-cost.md)

**Checklist**
- [ ] [`docs/cost-report.md`](https://github.com/codeofduty3/loansight/blob/staging/docs/cost-report.md): tokens by agent and model, cost per request type, cache hit rate, AWS costs from Cost Explorer

**Done when:** every number in the report comes from `llm_calls` or Cost Explorer.

### Z2 Final docs, README and Codelab ([#44](https://github.com/codeofduty3/loansight/issues/44))
**Owner:** Dany · **Due:** Dec 11 · **Milestone:** M9 Polish · **Labels:** P0, area:docs · **Depends on:** T2

**Goal:** `main` reads as the finished product. Everyone reviews.

**Read first**
- [docs/README.md](https://github.com/codeofduty3/loansight/blob/staging/docs/README.md)
- [Proposal README](https://github.com/codeofduty3/loansight/blob/proposal-submission/README.md): to say what changed since the proposal

**Checklist**
- [ ] Final pass over every `docs/*.md` page (as built, with what changed from the proposal and why); app screenshots in `docs/images/`
- [ ] Remove `docs/project-plan.md` (the board replaces it)
- [ ] README: live links, design-check results and KPIs
- [ ] Final Codelab built from the docs, rebuilt with claat and redeployed; the architecture diagram updated to as built
- [ ] Through `staging` like any other change; promote to `main` and tag `v1.1` (the final submission)

**Done when:** `v1.1` is tagged and every link in the repo works.

### Z3 Final video ([#45](https://github.com/codeofduty3/loansight/issues/45))
**Owner:** Dany, Julio, Kahan · **Due:** Dec 11 · **Milestone:** M9 Polish · **Labels:** P1, area:docs · **Depends on:** T2

**Goal:** a video of 10 minutes or less showing the working system.

**Read first**
- [README](https://github.com/codeofduty3/loansight/blob/staging/README.md)

**Checklist**
- [ ] Script, recording and upload; the link in the README

**Done when:** the video link is in the README.

### Z4 Final report ([#46](https://github.com/codeofduty3/loansight/issues/46))
**Owner:** Dany, Julio, Kahan · **Due:** Dec 11 (submit) · **Milestone:** M9 Polish · **Labels:** P0, area:docs · **Depends on:** Z1, Z2

**Goal:** the written results: design check, provider comparison, fairness, limits.

**Read first**
- [`docs/evaluation.md`](https://github.com/codeofduty3/loansight/blob/staging/docs/evaluation.md)
- [Proposal 9. Outcomes and metrics](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/09-outcomes-and-metrics.md)

**Checklist**
- [ ] Results against every KPI; what held and what didn't; limits

**Done when:** submitted.
