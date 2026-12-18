# Architecture

**Owner:** Dany · **Written in issues:** D7, I1, I2, I3, I4 · **Status:** AWS resources written (I1), with the daily schedule and Airflow remote logging (I2); data flow and pipeline orchestration as built through the serving export, with the backfill controller `fannie_backfill` (D7, Dec 14 2026) and production's promotion `promote_serving` (#199, Dec 17 2026); environments as built (I3, Dec 13 2026), with the Streamlit app on the API instance (I4, Dec 14 2026); the other sections are filled in as their issues land

How the parts of LoanSight fit together and where each one runs.

> Design reference: [proposal 05-3-architecture](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-3-architecture.md) (frozen at the `proposal-submission` tag). Write this page as built: describe what the code does, and say where and why it differs from the proposal.

## System diagram

| Component | Runs on | Does | Talks to |
|---|---|---|---|
| Pipeline (Airflow and Spark, `pipeline/`) | Processing EC2 instance `loansight-processing` (r6i.2xlarge), started by `daily_run` and stopped when its run ends | Downloads each Fannie Mae release, builds silver and gold tables, runs the risk steps and exports the serving file | S3 `loansight/`, the Fannie Mae and CFPB sources |
| Risk (`risk/`) | Library called by the pipeline's risk tasks | Rules and tiers, model training and scoring, the watchlist and the fairness report | DuckDB reading gold and silver parquet from S3 |
| Serving file (`serving/{release}/loansight.duckdb`) | S3 under `loansight/serving/` | The read-only database the API serves for one release, with the pointers that say which release is staging and which is production | Written by `export_serving`; read by the API |
| API (FastAPI, `api/`) | API EC2 instance `loansight-api`, one container each for production and staging, behind Caddy | Serves each release from its serving file; reviews, lists, fairness, `/serving/reload`, and `/ask` and `/explain` through the AI service | The serving file on S3, the API key from Parameter Store, the LLM providers |
| AI service (`ai/`) | Inside the API container (`api/loansight_api/agents.py`) | Runs the `/ask` and `/explain` agents with their guardrails, and the RAG over the Fannie Mae guide | The API's data tools, `rag/` on S3, the LLM providers |
| App (Streamlit, `app/`) | Two containers on the API instance (production and staging), behind Caddy | The reviewer pages; calls the API inside the instance, so the API key never leaves it | The API, over the instance's Docker network |

## Data flow

How Fannie Mae data moves from the source to the serving file, task by task,
in one `fannie_release` run (every path is under `loansight/` in the bucket;
the DAG is [`pipeline/dags/fannie_release.py`](../pipeline/dags/fannie_release.py);
steps 6–8 call [`risk/loansight_risk`](../risk/README.md) through
[`loansight/risk_tasks.py`](../pipeline/src/loansight/risk_tasks.py), DuckDB
reading gold and silver parquet straight from S3).

| Step | Task | Reads | Writes |
|---|---|---|---|
| 1 | `detect_release` | The source API's file list; `manifests/latest.json` | Nothing; ends the run when the release is already ingested |
| 2 | `download_zip` (mapped per quarter, two at a time) | A fresh signed link per try | `bronze/fannie_mae/zip/{release}/{yyyyQq}.zip` |
| 3 | `gate_layout` → `spark_to_silver` (mapped per quarter, two at a time) | The local zip; `layouts.yaml` | `silver/fannie_performance/` and `silver/fannie_origination/` (partitioned by acquisition quarter), `silver/_state/fannie_mae/{quarter}.json` |
| 4 | `write_manifest` | Each quarter's silver metrics | `manifests/{release}.json`, then `manifests/latest.json` |
| 5 | `build_gold_auto` (after the manifest; `build_gold` on a param run) | Silver performance once, cached for every pass (snapshot, outcome refreshes, `dq_gold`); `silver/fannie_origination` | `gold/loan_snapshots/release={t}/`; refreshed `gold/loan_outcomes/release={t'}/` for the four releases before `t` |
| 6 | `rules_and_tiers` → `retrain_model` → `score_trouble_loans` | The release's snapshots; the training and held-out releases' snapshots and outcomes; the registry and the model in use | `gold/loan_flags/release={t}/`, a `gold/model_registry` row and `models/{version}/model.json`, `gold/loan_scores/release={t}/` |
| 7 | `build_watchlist` → `fairness_report` | The flags, scores and previous release's list; `gold/hmda_context` bands (old metro codes mapped) | `gold/watchlist/`, `gold/list_movement/`, `gold/fairness_report/` for the release; `fairness_report` again for the four releases before it, whose outcomes gold just refreshed |
| 8 | `export_serving` | Every served release's gold tables; silver performance for the listed loans' history and the loan index | `serving/{release}/loansight.duckdb` (checked against `SERVING_TABLES` first), then `serving/{release}/pointer.json` and `serving/staging.json` last; production's `serving/production.json` only on promotion (`promote_serving`); the record under `bronze/_manifests/serving/`; then `POST /serving/reload` on the API when `API_RELOAD_URL` is set (a failure only leaves the switch to the API's 15-minute timer) |
| 9 | `rag_refresh` (in `daily_run`, beside the release run) | The Fannie Mae guide pages; `rag/raw/glossary.pdf` and `rag/current.json` in S3 | `rag/{corpus_version}/`, then `rag/current.json` |

HMDA flows in its own DAG: `bronze/hmda/` → `silver/hmda_clean/` →
`gold/hmda_context/`, with a manifest per year ([data.md](data.md#hmda-context)).

## Pipeline orchestration (Airflow DAGs)

Six DAGs ([`pipeline/dags/`](../pipeline/dags/)). `daily_run` is the
controller (D7, #19): the instance is only on for the daily window it drives,
so it ends by stopping the instance, whatever happened before.
`fannie_backfill` is the backfill's controller: one trigger replays the whole
history and stops the instance at the end.

| DAG | Trigger | Tasks, in order | Runs on |
|---|---|---|---|
| `daily_run` | `@daily`; runs when the instance wakes (EventBridge daily at 06:00 UTC, on since Dec 15 2026; [operations: Daily schedule](operations.md#daily-schedule)) | `run_fannie_release` (trigger and wait) and `rag_refresh` side by side → `stop_instance` (`all_done`; waits for other work to go quiet, idle sensors don't count; off AWS it does nothing) | Processing instance |
| `fannie_backfill` | By hand, once per full load ([operations: Backfill](operations.md#backfill)); params `load_silver`, `from_month`, `to_month`, `risk_steps` | `load_silver` (triggers `fannie_release` with no param and waits) → `plan_months` → `release_2019_03` → `release_2019_06` → … one task per quarter-end, each triggering `fannie_release` with `{"release": t}` and waiting; a month outside the plan is skipped, a failed month stops the chain → `risk_steps` (triggers `risk_backfill` from 2022-03 to the last month and waits) → `stop_instance` (`all_done`) | Processing instance |
| `fannie_release` | Triggered by `daily_run`; by `fannie_backfill` with the `release` param for the backfill; by hand with the param for reruns | `choose_mode` → `detect_release` → `list_quarters` → `download_zip` → `gate_layout` → `spark_to_silver` → `write_manifest` → `gold_release_month` → `build_gold_auto` → `record_gold_auto` → `rules_and_tiers` → `retrain_model` → `score_trouble_loans` → `build_watchlist` → `fairness_report` → `export_serving` (and `cleanup_local`); the param path still ends at `record_gold`: risk reruns go through `risk_backfill` | Processing instance |
| `risk_backfill` | By `fannie_backfill` after the gold replay; by hand for reruns. Params `start_release`, `end_release`, `stop_instance` | `list_releases` → `run_risk_steps` (the five risk tasks per release, oldest first, skipping a release whose fairness report exists) → `export_serving` (the last release only) → `stop_instance` (`all_done`; skipped when `fannie_backfill` triggered the run) | Processing instance |
| `promote_serving` | By hand, with the `release` param (a quarter-end month that has a serving file, e.g. `2026-06`); nothing else writes production's pointer (#199) | `promote` ([`serving_promote.py`](../pipeline/src/loansight/serving_promote.py)): copies gold, silver and the release's serving file into `loansight/production/` (objects already there unchanged are skipped), writes `serving/production.json` there last, then `POST /serving/reload` on production's API (`API_RELOAD_PRODUCTION_URL`; a failure only leaves the switch to the 15-minute timer) | Processing instance |
| `hmda_bronze` | `@daily`, on its own: an hourly sensor inside the run checks the CFPB API, and the DAG retriggers itself after a load | `wait_for_new_hmda` → `download_state` → `spark_bronze` → `write_manifests` → `spark_silver` → `spark_gold` → `write_context_manifests` → `resume_watching` | Processing instance |

| Proposal | As built | Why |
|---|---|---|
| A `weekly_run` controller | `daily_run` | The team moved to a daily check for a new Fannie Mae release (PR #99) |
| The controller includes `watch_glossary` | Not built: a new glossary edition is uploaded to S3 by hand and `rag_refresh` picks it up | The glossary's site answers scripts with HTTP 403 ([agents.md](agents.md#guidance-index-rag)) |
| `rules_and_tiers` … `export_serving` in the release run | As planned, behind `record_gold_auto` in `fannie_release`; a separate `risk_backfill` DAG replays them over past releases | The risk chain sits inside `fannie_release` so `daily_run`'s wait covers it before `stop_instance`; the backfill is its own DAG because model versions must be built oldest release first, which the param path can't order |
| The backfill replays history one release at a time, by hand | One trigger of `fannie_backfill` runs silver, one `fannie_release` param run per release month oldest first, then `risk_backfill`, then stops the instance | The by-hand replay left the instance idle 4 h 26 min on Dec 13 2026 ([run report](backfill-aws-report.md)); each step now starts the moment the one before succeeds |

## AWS resources (Terraform)

Every AWS resource LoanSight uses is defined in Terraform in [`infra/`](../infra/), in `us-east-1`, except the bucket: LoanSight keeps everything under `loansight/` in the course team's existing bucket, `damg7245-codeofduty3`, and every role is limited to that prefix. The state is kept there too, under `loansight/tfstate/`. An admin applies changes from a laptop after the PR merges; CI only checks formatting and validity. How to apply, and the first apply in a new account, are in [`infra/README.md`](../infra/README.md).

Both instances run Ubuntu 24.04 in the public subnet of LoanSight's own VPC (`us-east-1a`; the account has no default VPC), require IMDSv2 and have no SSH port or key pair: the team connects with Session Manager. Neither instance can write `loansight/tfstate/` or `loansight/dvc/`.

| Resource | Name | Purpose | Terraform file |
|---|---|---|---|
| S3 prefix (not created) | `loansight/` in `damg7245-codeofduty3` (`data_bucket`, `data_prefix`) | `bronze/`, `silver/`, `gold/`, `serving/`, `rag/`, `models/`, `manifests/`, `logs/`, `backups/`, `dvc/`, `tfstate/`. Terraform looks the bucket up; it sets no bucket-wide settings except the lifecycle rules below | [`infra/s3.tf`](../infra/s3.tf) |
| S3 lifecycle rules | on `damg7245-codeofduty3`, all under `loansight/` | `loansight/bronze/fannie_mae/zip/` deleted after 100 days, `loansight/backups/` after 30 days, unfinished uploads under `loansight/` after 7 days. Terraform owns the bucket's whole lifecycle configuration (it had no rules when this was added, Dec 12 2026), so a rule for another folder goes in `s3.tf` too | [`infra/s3.tf`](../infra/s3.tf) |
| VPC, subnet, internet gateway, route table | `loansight`, `loansight-public` | `10.20.0.0/16` with one public subnet `10.20.1.0/24` in `us-east-1a`, routed to the internet | [`infra/network.tf`](../infra/network.tf) |
| ECR repository | `loansight-api` | The API image, pushed by `deploy.yml`; keeps the last 10 images, scans on push | [`infra/ecr.tf`](../infra/ecr.tf) |
| ECR repository | `loansight-app` | The Streamlit app image, pushed by `deploy.yml`; keeps the last 10 images, scans on push | [`infra/ecr.tf`](../infra/ecr.tf) |
| ECR repository | `loansight-pipeline` | The pipeline image: Airflow, Spark, the pipeline code and its Compose file. Pushed by [`pipeline-image.yml`](../.github/workflows/pipeline-image.yml) as `staging`, `main` and `sha-<commit>`, or by `make pipeline-image`; keeps the last 10 images | [`infra/ecr.tf`](../infra/ecr.tf) |
| EC2 instance | `loansight-api` | t3.medium, 30 GB gp3. Caddy and four containers from `/opt/loansight/compose.yaml`: the API and the Streamlit app, each for production and staging; always on. On every boot the `loansight-api` service runs `/opt/loansight/start.sh`, which writes each environment's secrets from Parameter Store (`/loansight/api/<environment>/`, `/loansight/app/<environment>/`) and starts the containers; `deploy.yml` runs the same script through SSM. Each app calls its API over the instance's Docker network (`http://api-<environment>:8000`), so the API key never leaves the instance | [`infra/api.tf`](../infra/api.tf), [`infra/templates/api-cloud-init.sh.tftpl`](../infra/templates/api-cloud-init.sh.tftpl) |
| Elastic IP | `loansight-api` | Fixed address for the API and the app. The hostnames are `api.<ip>.sslip.io` and `staging-api.<ip>.sslip.io` (output `api_urls`), `app.<ip>.sslip.io` and `staging-app.<ip>.sslip.io` (output `app_urls`), or the same names under `api_domain` when it is set | [`infra/api.tf`](../infra/api.tf) |
| Security group | `loansight-api` | In: 80 (certificate challenge, redirect) and 443. Out: 80 and 443 | [`infra/api.tf`](../infra/api.tf) |
| IAM role and instance profile | `loansight-api` | Read `loansight/serving/`, `rag/`, `gold/` (but not `gold/hmda_context/`) and `silver/fannie_performance/` (payment history for a loan off the list); read and write `loansight/backups/`; list the bucket (`/health` calls `HeadBucket`, which needs it with no prefix); pull `loansight-api` and `loansight-app` from ECR; read `/loansight/api/` and `/loansight/app/` in Parameter Store; Session Manager | [`infra/api.tf`](../infra/api.tf) |
| EC2 instance | `loansight-processing` | r6i.2xlarge, 150 GB gp3 (`processing_disk_gb`). Holds no code: on every boot the `loansight-pipeline` service pulls the image tag in `/opt/loansight/pipeline/image-tag` (`staging` at first) and starts the Compose stack inside it. Powers off after its first boot and stops, not terminates, when shut down from inside | [`infra/processing.tf`](../infra/processing.tf), [`infra/templates/processing-cloud-init.sh.tftpl`](../infra/templates/processing-cloud-init.sh.tftpl) |
| Security group | `loansight-processing` | No inbound. Out: 80 and 443 | [`infra/processing.tf`](../infra/processing.tf) |
| IAM role and instance profile | `loansight-processing` | Read and write `loansight/` (except `tfstate/` and `dvc/`); list the bucket (the pipeline's `check_bucket` calls `HeadBucket`); pull `loansight-pipeline`; stop its own instance; Session Manager | [`infra/processing.tf`](../infra/processing.tf) |
| OIDC identity provider | `token.actions.githubusercontent.com` | Lets GitHub Actions sign in to AWS without keys | [`infra/github_oidc.tf`](../infra/github_oidc.tf) |
| IAM role | `loansight-ci-dvc-read` | CI reads the test fixture under `loansight/dvc/`; any workflow in `codeofduty3/loansight` can assume it (repo variable `AWS_CI_ROLE_ARN`) | [`infra/github_oidc.tf`](../infra/github_oidc.tf) |
| IAM role | `loansight-ci-pipeline-push` | `pipeline-image.yml` pushes `loansight-pipeline`; only workflows on `staging` or `main` can assume it (repo variable `AWS_PIPELINE_PUSH_ROLE_ARN`) | [`infra/github_oidc.tf`](../infra/github_oidc.tf) |
| IAM role | `loansight-github-deploy` | `deploy.yml` pushes the API image and runs `start.sh` through SSM `AWS-RunShellScript` on the API instance; only jobs in the `staging` or `production` GitHub environment can assume it (repo variable `AWS_DEPLOY_ROLE_ARN`) | [`infra/github_oidc.tf`](../infra/github_oidc.tf) |
| IAM policy and group | `LoansightDvcPush`, `loansight-dvc-writers` | List, read and write (no delete) under `loansight/dvc/` | [`infra/iam.tf`](../infra/iam.tf) |
| IAM policy and group | `LoansightDevelopers`, `loansight-developers` | List, read and write under `loansight/` (no writes to `tfstate/`, no deletes in `dvc/`); start, stop and Session Manager (shell or port forward) on the processing instance; Session Manager on the API instance; push `loansight-pipeline` to test a branch | [`infra/iam.tf`](../infra/iam.tf) |
| Group memberships | `kahanjash15`, `jsepulveda1818` (`developer_users`) | Kahan and Julio, in both groups. The IAM users themselves aren't managed here | [`infra/iam.tf`](../infra/iam.tf) |
| CloudWatch log groups | `/loansight/api`, `/loansight/processing` | Every container's output on each instance, one stream per container (`api-production`, `caddy`, `airflow-scheduler`, …). Docker's `awslogs` driver sends it (`/etc/docker/daemon.json`, written on first boot) and keeps only a small capped local copy, so logs can't fill a disk. Kept `log_retention_days` (30) | [`infra/logs.tf`](../infra/logs.tf) |
| CloudWatch log group | `/loansight/airflow-tasks` | Airflow task logs, one stream per task try, readable while the processing instance is off. Airflow writes them itself through remote logging | [`infra/logs.tf`](../infra/logs.tf) |
| IAM policies | `LoansightApiLogs`, `LoansightProcessingLogs`, `LoansightDevelopersLogs` | The API role writes `/loansight/api`; the processing role writes `/loansight/processing` and `/loansight/airflow-tasks`; `loansight-developers` reads all three | [`infra/logs.tf`](../infra/logs.tf) |
| SSM parameters | `/loansight/pipeline/*` | The pipeline's settings and secrets, one per `.env` variable. Set by the team, not by Terraform, so the values stay out of its state | [`docs/operations.md`](operations.md#pipeline-settings) |
| SSM parameters | `/loansight/pipeline/AIRFLOW__LOGGING__REMOTE_LOGGING`, `…REMOTE_BASE_LOG_FOLDER`, `…REMOTE_LOG_CONN_ID`, `AIRFLOW_CONN_AWS_DEFAULT` | The one set Terraform writes: plain settings, no secrets. They turn on Airflow's remote logging to `/loansight/airflow-tasks` with the instance role (`aws_default` has no keys) | [`infra/logs.tf`](../infra/logs.tf) |
| IAM policies | `LoansightProcessingParameters`, `LoansightApiParameters`, `LoansightDevelopersParameters` | The processing role reads `/loansight/pipeline/*` to write `.env` on every start; the API role reads `/loansight/api/*` to write each environment's secrets file; `loansight-developers` reads and writes both. The same file lists every expected parameter, and its `parameters` check warns on each plan about one missing, unlisted or of the wrong type | [`infra/parameters.tf`](../infra/parameters.tf) |
| Budget | `loansight-monthly` | Email to `alert_email` when actual monthly cost passes 80% of `budget_limit_usd` ($60, so $48) | [`infra/budget.tf`](../infra/budget.tf) |
| EventBridge schedule | `loansight-processing-daily` | `cron(0 6 * * ? *)` in UTC, no flexible window; calls EC2 `StartInstances` on the processing instance, retried up to 3 times within an hour. Created off, on since Dec 15 2026 (`processing_schedule_enabled`, default `true`) now that D7's `daily_run` stops the instance | [`infra/schedule.tf`](../infra/schedule.tf) |
| IAM role | `loansight-scheduler` | EventBridge Scheduler assumes it (only from this account) to start the processing instance and nothing else | [`infra/schedule.tf`](../infra/schedule.tf) |

| Proposal | As built | Why |
|---|---|---|
| One API environment on the API instance | Production and staging containers on the same instance, one hostname each | Staging needs its own API, and two containers fit in 4 GiB: the API and MCP server used about 570 MB together on prototype data ([AI spec 10](https://github.com/codeofduty3/loansight/blob/8132fe8fd59ac97a362255f683764db284078b58/docs/ai_technical_specification.md#10-deployment)), and each container is capped at 1.5 GB; a second instance would double the cost. The two Streamlit app containers joined them later, capped at 512 MB each; their measured use is in [Operations: API instance memory](operations.md#api-instance-memory) |
| A DNS name for the API | `<ip>.sslip.io` hostnames by default | No domain is registered; sslip.io resolves to the Elastic IP, so Caddy gets real certificates with no DNS setup. `api_domain` switches to a real domain |
| Outbound HTTPS only | Outbound 80 and 443 | The Ubuntu package mirror serves over HTTP |
| Processing instance and its role in I2 | In I1 | Julio needed the pipeline on AWS for D2 (#14) before I2; I2 keeps the schedule and the end-to-end run |
| Docker Compose with Airflow and Spark on the processing instance; the prototype ran it from a copy of the code | It runs a released image: CI builds `loansight-pipeline` with the code inside, and the instance pulls a tag | Each run is tied to one commit (`sha-<commit>`), the instance needs no git or build, and rolling back is changing the tag |
| Processing disk 200 GB gp3 | 150 GB gp3 | Estimated peak about 75 GB before Spark's temporary files (unmeasured): OS and image about 8 GB, all 30 zips 16.7 GB and the two largest quarters unzipped about 50 GB (D2, Dec 8 2026). A disk can grow but never shrink, so it starts below 200 and grows if a run needs it |
| Weekly EventBridge schedule (Mondays) | Daily at 06:00 UTC, created off (`processing_schedule_enabled`) and on since Dec 15 2026 | The team moved to a daily check for a new Fannie Mae release. Off until D7's `daily_run` stopped the instance, so no scheduled start left it running all day |
| Airflow task logs to S3 (`logs/airflow/`); container output not planned | Airflow task logs and every container's output on both instances go to CloudWatch | One place to read and search every log (console, `aws logs tail`, Logs Insights), readable while the processing instance is off, and Docker no longer keeps uncapped log files that could fill a disk |
| Pipeline credentials as environment variables on the instance | Parameter Store parameters under `/loansight/pipeline/`; the instance writes `.env` from them on every start | Secrets are kept encrypted (`SecureString`, free on the standard tier), the team changes a setting without opening a shell on the instance, and a rebuilt instance gets its settings back without anyone copying a file |
| Team access not listed | `loansight-developers` group | Kahan and Julio work on the bucket and the processing instance without admin rights |
| DVC access created by `infra/bootstrap/dvc_access.sh` | Imported into `github_oidc.tf` and `iam.tf`; script deleted | One place defines all access |
| A new data bucket, with public access blocked and SSE-S3 | `loansight/` in the existing course bucket; Terraform sets only its lifecycle rules, all under `loansight/` | The team already keeps its data there. Public access, encryption and the bucket policy are bucket-wide and the bucket also holds another project's public `lantern/` folder, so Terraform leaves them alone (the bucket's default SSE-S3 encryption still applies). The bucket had no lifecycle rules, so Terraform could take that configuration over without removing anything |

## Environments: staging and production

Staging and production run the same code from different branches: a merge to `staging` deploys staging, a merge to `main` deploys production after an approval. Both APIs and both Streamlit apps run on the one API instance, as four containers behind Caddy. Staging serves every build; production serves only a release promoted with `promote_serving`, from its own copy of the data under `loansight/production/` (#199). The rest is kept apart: their image tags, secrets, SQLite files and apps ([`deploy.yml`](../.github/workflows/deploy.yml), [`infra/templates/api-cloud-init.sh.tftpl`](../infra/templates/api-cloud-init.sh.tftpl)). How to deploy, roll back and set secrets: [Operations: Environments](operations.md#environments).

| Part | Staging | Production |
|---|---|---|
| Branch | `staging` | `main` |
| Deploy | Every merge, no approval (GitHub environment `staging`) | Every merge, after an approval (GitHub environment `production`) |
| API URL | `https://staging-api.98-91-144-139.sslip.io` (`terraform output api_urls`) | `https://api.98-91-144-139.sslip.io` |
| API container | `api-staging` on `loansight-api`, capped at 1.5 GB | `api-production` on `loansight-api`, capped at 1.5 GB |
| API image | `loansight-api:staging-<commit>`, also tagged `staging`; built from `staging` | `loansight-api:production-<commit>`, also tagged `production`; built from `main`. A rollback only accepts `production-` images from commits on `main` |
| API secrets | Parameter Store `/loansight/api/staging/` | Parameter Store `/loansight/api/production/` |
| Settings that aren't secret | `/opt/loansight/staging.env` (`LOANSIGHT_ENV=staging`) | `/opt/loansight/production.env` (`LOANSIGHT_ENV=production`) |
| Reviews and LLM call log (SQLite) | `/opt/loansight/data/staging/loansight.sqlite` | `/opt/loansight/data/production/loansight.sqlite` |
| Serving file and guidance index | `loansight/serving/staging.json`, which `export_serving` writes for every build, over the shared gold and silver; `rag/current.json` (shared) | `loansight/production/serving/production.json`, which only `promote_serving` writes, over production's own copy of gold and silver; the same `rag/current.json` |
| Streamlit app URL | `https://staging-app.98-91-144-139.sslip.io` (`terraform output app_urls`), no password | `https://app.98-91-144-139.sslip.io`, no password |
| Streamlit app container | `app-staging` on `loansight-api`, capped at 512 MB; image `loansight-app:staging-<commit>` | `app-production` on `loansight-api`, capped at 512 MB; image `loansight-app:production-<commit>` |
| App secrets | `api_url` `http://api-staging:8000`, `api_key` from `/loansight/api/staging/LOANSIGHT_API_KEY`; reviewer list `/loansight/app/staging/access/reviewers` | The same under `production` |
| API spec site | [loansight-api-docs-staging.vercel.app](https://loansight-api-docs-staging.vercel.app) | [loansight-api-docs.vercel.app](https://loansight-api-docs.vercel.app) |
| Codelab | [loansight-codelab-2-staging.vercel.app](https://loansight-codelab-2-staging.vercel.app) | [loansight-codelab-2.vercel.app](https://loansight-codelab-2.vercel.app) |

| Proposal | As built | Why |
|---|---|---|
| Deploy on merge to `main` only ([proposal 5.7](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-7-evaluation.md)) | `staging` deploys staging, `main` deploys production | The team tests a change on staging before it reaches the production app |
| The API on a Render web service ([AI spec 10](https://github.com/codeofduty3/loansight/blob/8132fe8fd59ac97a362255f683764db284078b58/docs/ai_technical_specification.md#10-deployment)) | Two containers on the API instance (EC2), behind Caddy | One instance hosts both environments, reads S3 with its role and needs no Render plan with 1 GB or more |
| The Streamlit app on Streamlit Community Cloud, private to invited analysts ([AI spec 10](https://github.com/codeofduty3/loansight/blob/8132fe8fd59ac97a362255f683764db284078b58/docs/ai_technical_specification.md#10-deployment)) | Two app containers on the API instance, behind Caddy, with no password, deployed by `deploy.yml` | Everything deploys from one workflow with a health check and rollback, and the app calls the API inside the instance. A reviewer picks their name at a sign-in step (the team list in `[access] reviewers`), which the browser remembers; reviews are recorded under that email |
| Secrets as Render environment variables and GitHub Actions secrets | API secrets in Parameter Store; GitHub Actions signs in to AWS through OIDC, with no AWS keys | The same flow as the pipeline's settings: set once with `aws ssm put-parameter`, encrypted, read again on every start and deploy, and never in Terraform state or GitHub. Terraform lists which parameters should exist and checks them on every plan, without importing the values, which would put them in its state and be overwritten by the next apply |

## Repository layout

| Folder | What it holds | Owner |
|---|---|---|
| [`common/`](../common/README.md) | Shared schemas, the serving-file contract, label and feature logic | Dany, Julio |
| `pipeline/` | Airflow DAGs, Spark jobs, data-quality checks | Julio |
| [`risk/`](../risk/README.md) | Rules and tiers, the model, retraining, the 14-release check, lists, fairness | Dany |
| `ai/` | LLM gateway, MCP server, RAG, agents, guardrails, LLM evaluation | Kahan |
| [`api/`](../api/README.md) | FastAPI service | Dany, Kahan |
| [`app/`](../app/README.md) | Streamlit app | Dany |
| [`infra/`](../infra/README.md) | Terraform for AWS | Dany, Julio |
| [`tests/`](../tests/README.md) | Cross-component tests and shared fixtures | All |
| [`docs/`](README.md) | As-built documentation and the API spec | All |
| [`research/`](../research/README.md) | Proof-of-concept notebooks and scripts behind the design | — |
| `scripts/` | `check_links.py` (the link check in `make links`), `rehearse_risk.py`, and `ci/` | — (not in the README's owner table; needs an owner) |
