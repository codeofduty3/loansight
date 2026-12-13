# Architecture

**Owner:** Dany · **Written in issues:** D7, I1, I2, I3 · **Status:** AWS resources written (I1), with the daily schedule and Airflow remote logging (I2); the other sections are filled in as their issues land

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

Every AWS resource LoanSight uses is defined in Terraform in [`infra/`](../infra/), in `us-east-1`, except the bucket: LoanSight keeps everything under `loansight/` in the course team's existing bucket, `damg7245-codeofduty3`, and every role is limited to that prefix. The state is kept there too, under `loansight/tfstate/`. An admin applies changes from a laptop after the PR merges; CI only checks formatting and validity. How to apply, and the first apply in a new account, are in [`infra/README.md`](../infra/README.md).

Both instances run Ubuntu 24.04 in the public subnet of LoanSight's own VPC (`us-east-1a`; the account has no default VPC), require IMDSv2 and have no SSH port or key pair: the team connects with Session Manager. Neither instance can write `loansight/tfstate/` or `loansight/dvc/`.

| Resource | Name | Purpose | Terraform file |
|---|---|---|---|
| S3 prefix (not created) | `loansight/` in `damg7245-codeofduty3` (`data_bucket`, `data_prefix`) | `bronze/`, `silver/`, `gold/`, `serving/`, `rag/`, `models/`, `manifests/`, `logs/`, `backups/`, `dvc/`, `tfstate/`. Terraform looks the bucket up; it sets no bucket-wide settings except the lifecycle rules below | [`infra/s3.tf`](../infra/s3.tf) |
| S3 lifecycle rules | on `damg7245-codeofduty3`, all under `loansight/` | `loansight/bronze/fannie_mae/zip/` deleted after 100 days, `loansight/backups/` after 30 days, unfinished uploads under `loansight/` after 7 days. Terraform owns the bucket's whole lifecycle configuration (it had no rules when this was added, Dec 12 2026), so a rule for another folder goes in `s3.tf` too | [`infra/s3.tf`](../infra/s3.tf) |
| VPC, subnet, internet gateway, route table | `loansight`, `loansight-public` | `10.20.0.0/16` with one public subnet `10.20.1.0/24` in `us-east-1a`, routed to the internet | [`infra/network.tf`](../infra/network.tf) |
| ECR repository | `loansight-api` | The API image, pushed by `deploy.yml`; keeps the last 10 images, scans on push | [`infra/ecr.tf`](../infra/ecr.tf) |
| ECR repository | `loansight-pipeline` | The pipeline image: Airflow, Spark, the pipeline code and its Compose file. Pushed by [`pipeline-image.yml`](../.github/workflows/pipeline-image.yml) as `staging`, `main` and `sha-<commit>`, or by `make pipeline-image`; keeps the last 10 images | [`infra/ecr.tf`](../infra/ecr.tf) |
| EC2 instance | `loansight-api` | t3.medium, 30 GB gp3. Caddy and two API containers, production and staging, from `/opt/loansight/compose.yaml`; always on | [`infra/api.tf`](../infra/api.tf), [`infra/templates/api-cloud-init.sh.tftpl`](../infra/templates/api-cloud-init.sh.tftpl) |
| Elastic IP | `loansight-api` | Fixed address for the API. The hostnames are `api.<ip>.sslip.io` and `staging-api.<ip>.sslip.io` (output `api_urls`), or `api.` and `staging-api.` under `api_domain` when it is set | [`infra/api.tf`](../infra/api.tf) |
| Security group | `loansight-api` | In: 80 (certificate challenge, redirect) and 443. Out: 80 and 443 | [`infra/api.tf`](../infra/api.tf) |
| IAM role and instance profile | `loansight-api` | Read `loansight/serving/`, `rag/` and `gold/` but not `gold/hmda_context/`; read and write `loansight/backups/`; list the bucket (`/health` calls `HeadBucket`, which needs it with no prefix); pull `loansight-api` from ECR; Session Manager | [`infra/api.tf`](../infra/api.tf) |
| EC2 instance | `loansight-processing` | r6i.2xlarge, 150 GB gp3 (`processing_disk_gb`). Holds no code: on every boot the `loansight-pipeline` service pulls the image tag in `/opt/loansight/pipeline/image-tag` (`staging` at first) and starts the Compose stack inside it. Powers off after its first boot and stops, not terminates, when shut down from inside | [`infra/processing.tf`](../infra/processing.tf), [`infra/templates/processing-cloud-init.sh.tftpl`](../infra/templates/processing-cloud-init.sh.tftpl) |
| Security group | `loansight-processing` | No inbound. Out: 80 and 443 | [`infra/processing.tf`](../infra/processing.tf) |
| IAM role and instance profile | `loansight-processing` | Read and write `loansight/` (except `tfstate/` and `dvc/`); list the bucket (the pipeline's `check_bucket` calls `HeadBucket`); pull `loansight-pipeline`; stop its own instance; Session Manager | [`infra/processing.tf`](../infra/processing.tf) |
| OIDC identity provider | `token.actions.githubusercontent.com` | Lets GitHub Actions sign in to AWS without keys | [`infra/github_oidc.tf`](../infra/github_oidc.tf) |
| IAM role | `loansight-ci-dvc-read` | CI reads the test fixture under `loansight/dvc/`; any workflow in `codeofduty3/loansight` can assume it (repo variable `AWS_CI_ROLE_ARN`) | [`infra/github_oidc.tf`](../infra/github_oidc.tf) |
| IAM role | `loansight-ci-pipeline-push` | `pipeline-image.yml` pushes `loansight-pipeline`; only workflows on `staging` or `main` can assume it (repo variable `AWS_PIPELINE_PUSH_ROLE_ARN`) | [`infra/github_oidc.tf`](../infra/github_oidc.tf) |
| IAM role | `loansight-github-deploy` | `deploy.yml` (I3) pushes the API image and restarts the containers through SSM `AWS-RunShellScript` on the API instance; only jobs in the `staging` or `production` GitHub environment can assume it | [`infra/github_oidc.tf`](../infra/github_oidc.tf) |
| IAM policy and group | `LoansightDvcPush`, `loansight-dvc-writers` | List, read and write (no delete) under `loansight/dvc/` | [`infra/iam.tf`](../infra/iam.tf) |
| IAM policy and group | `LoansightDevelopers`, `loansight-developers` | List, read and write under `loansight/` (no writes to `tfstate/`, no deletes in `dvc/`); start, stop and Session Manager (shell or port forward) on the processing instance; push `loansight-pipeline` to test a branch | [`infra/iam.tf`](../infra/iam.tf) |
| Group memberships | `kahanjash15`, `jsepulveda1818` (`developer_users`) | Kahan and Julio, in both groups. The IAM users themselves aren't managed here | [`infra/iam.tf`](../infra/iam.tf) |
| CloudWatch log groups | `/loansight/api`, `/loansight/processing` | Every container's output on each instance, one stream per container (`api-production`, `caddy`, `airflow-scheduler`, …). Docker's `awslogs` driver sends it (`/etc/docker/daemon.json`, written on first boot) and keeps only a small capped local copy, so logs can't fill a disk. Kept `log_retention_days` (30) | [`infra/logs.tf`](../infra/logs.tf) |
| CloudWatch log group | `/loansight/airflow-tasks` | Airflow task logs, one stream per task try, readable while the processing instance is off. Airflow writes them itself through remote logging | [`infra/logs.tf`](../infra/logs.tf) |
| IAM policies | `LoansightApiLogs`, `LoansightProcessingLogs`, `LoansightDevelopersLogs` | The API role writes `/loansight/api`; the processing role writes `/loansight/processing` and `/loansight/airflow-tasks`; `loansight-developers` reads all three | [`infra/logs.tf`](../infra/logs.tf) |
| SSM parameters | `/loansight/pipeline/*` | The pipeline's settings and secrets, one per `.env` variable. Set by the team, not by Terraform, so the values stay out of its state | [`docs/operations.md`](operations.md#pipeline-settings) |
| SSM parameters | `/loansight/pipeline/AIRFLOW__LOGGING__REMOTE_LOGGING`, `…REMOTE_BASE_LOG_FOLDER`, `…REMOTE_LOG_CONN_ID`, `AIRFLOW_CONN_AWS_DEFAULT` | The one set Terraform writes: plain settings, no secrets. They turn on Airflow's remote logging to `/loansight/airflow-tasks` with the instance role (`aws_default` has no keys) | [`infra/logs.tf`](../infra/logs.tf) |
| IAM policies | `LoansightProcessingParameters`, `LoansightDevelopersParameters` | The processing role reads `/loansight/pipeline/*` to write `.env` on every start; `loansight-developers` reads and writes it | [`infra/parameters.tf`](../infra/parameters.tf) |
| Budget | `loansight-monthly` | Email to `alert_email` when actual monthly cost passes 80% of `budget_limit_usd` ($60, so $48) | [`infra/budget.tf`](../infra/budget.tf) |
| EventBridge schedule | `loansight-processing-daily` | `cron(0 6 * * ? *)` in UTC, no flexible window; calls EC2 `StartInstances` on the processing instance, retried up to 3 times within an hour. Off until D7's `daily_run` stops the instance (`processing_schedule_enabled`) | [`infra/schedule.tf`](../infra/schedule.tf) |
| IAM role | `loansight-scheduler` | EventBridge Scheduler assumes it (only from this account) to start the processing instance and nothing else | [`infra/schedule.tf`](../infra/schedule.tf) |

| Proposal | As built | Why |
|---|---|---|
| One API environment on the API instance | Production and staging containers on the same instance, one hostname each | Staging needs its own API, and two containers fit in 4 GiB: the API and MCP server used about 570 MB together on prototype data ([AI spec 10](https://github.com/codeofduty3/loansight/blob/8132fe8fd59ac97a362255f683764db284078b58/docs/ai_technical_specification.md#10-deployment)), and each container is capped at 1.5 GB; a second instance would double the cost |
| A DNS name for the API | `<ip>.sslip.io` hostnames by default | No domain is registered; sslip.io resolves to the Elastic IP, so Caddy gets real certificates with no DNS setup. `api_domain` switches to a real domain |
| Outbound HTTPS only | Outbound 80 and 443 | The Ubuntu package mirror serves over HTTP |
| Processing instance and its role in I2 | In I1 | Julio needed the pipeline on AWS for D2 (#14) before I2; I2 keeps the schedule and the end-to-end run |
| Docker Compose with Airflow and Spark on the processing instance; the prototype ran it from a copy of the code | It runs a released image: CI builds `loansight-pipeline` with the code inside, and the instance pulls a tag | Each run is tied to one commit (`sha-<commit>`), the instance needs no git or build, and rolling back is changing the tag |
| Processing disk 200 GB gp3 | 150 GB gp3 | Estimated peak about 75 GB before Spark's temporary files (unmeasured): OS and image about 8 GB, all 30 zips 16.7 GB and the two largest quarters unzipped about 50 GB (D2, Dec 8 2026). A disk can grow but never shrink, so it starts below 200 and grows if a run needs it |
| Weekly EventBridge schedule (Mondays) | Daily at 06:00 UTC, created off (`processing_schedule_enabled`) | The team moved to a daily check for a new Fannie Mae release. Off until D7's `daily_run` stops the instance, so no scheduled start leaves it running all day |
| Airflow task logs to S3 (`logs/airflow/`); container output not planned | Airflow task logs and every container's output on both instances go to CloudWatch | One place to read and search every log (console, `aws logs tail`, Logs Insights), readable while the processing instance is off, and Docker no longer keeps uncapped log files that could fill a disk |
| Pipeline credentials as environment variables on the instance | Parameter Store parameters under `/loansight/pipeline/`; the instance writes `.env` from them on every start | Secrets are kept encrypted (`SecureString`, free on the standard tier), the team changes a setting without opening a shell on the instance, and a rebuilt instance gets its settings back without anyone copying a file |
| Team access not listed | `loansight-developers` group | Kahan and Julio work on the bucket and the processing instance without admin rights |
| DVC access created by `infra/bootstrap/dvc_access.sh` | Imported into `github_oidc.tf` and `iam.tf`; script deleted | One place defines all access |
| A new data bucket, with public access blocked and SSE-S3 | `loansight/` in the existing course bucket; Terraform sets only its lifecycle rules, all under `loansight/` | The team already keeps its data there. Public access, encryption and the bucket policy are bucket-wide and the bucket also holds another project's public `lantern/` folder, so Terraform leaves them alone (the bucket's default SSE-S3 encryption still applies). The bucket had no lifecycle rules, so Terraform could take that configuration over without removing anything |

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

