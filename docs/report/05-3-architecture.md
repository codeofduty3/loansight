[LoanSight report](../../README.md) › [Contents](README.md) › 5.3 Architecture

# 5.3 Architecture

## System architecture

**Cloud deployment.** Where each part runs on AWS and outside it. Source: [`docs/images/architecture/loansight_architecture.drawio`](../images/architecture/loansight_architecture.drawio) (open in draw.io); [SVG version](../images/architecture/loansight_architecture.svg). The full component table is in [Architecture: System diagram](../architecture.md#system-diagram).

![LoanSight cloud architecture](../images/architecture/loansight_architecture.png)

**Logical components.** How data and requests move between the parts:

```mermaid
flowchart LR
    subgraph Sources
        FNMA["Fannie Mae API<br/>Loan Performance"]
        HMDA["FFIEC HMDA<br/>Data Browser"]
        DOCS["Selling & Servicing<br/>Guides, glossary"]
    end

    AF["Apache Airflow"]

    subgraph Lake["AWS S3 (Parquet)"]
        BR["Bronze<br/>zips per release"]
        SL["Silver<br/>typed, all loans"]
        GD["Gold<br/>loan_snapshots, flags,<br/>scores, watchlist"]
    end

    SP["Spark in Docker<br/>processing EC2"]
    ML["Rules engine +<br/>model retrain and scoring"]
    EMB["rag_refresh"]
    SV[("Serving file<br/>DuckDB per release")]

    subgraph AI["Agent layer (LangGraph)"]
        RT["Router"]
        RE["Risk Explainer"]
        PA["Portfolio Analyst"]
        GR["Guardrails"]
        MCP["MCP server loansight-data<br/>get_loan · search_guidance · run_sql<br/>list_tables · describe_table · schema_overview"]
        VS["Guidance index"]
    end

    subgraph Serving
        API["FastAPI<br/>API EC2"]
        UI["Streamlit app<br/>API EC2"]
        HITL["Review queues<br/>50 per tier"]
    end

    FNMA & HMDA --> AF
    AF --> BR --> SP --> SL --> SP --> GD
    GD --> ML --> MR[("Model files in S3<br/>+ model_registry")]
    ML --> GD
    GD --> SV
    DOCS --> EMB --> VS
    UI <--> API
    API --> SV
    API <--> RT
    RT --> RE & PA
    RE & PA --> MCP
    MCP --> SV
    MCP --> VS
    RE & PA --> GR --> API
    API --> HITL
```

## Data flow diagram

```mermaid
flowchart TD
    A["Fannie Mae API<br/>request signed link per quarter"] --> B["Download zip to S3 bronze<br/>+ checksum, size, row count"]
    B --> C["Spark: detect layout version, parse,<br/>cast types, keep Fannie Mae codes"]
    C --> QC{"Data-quality checks"}
    QC -->|fail| STOP["Stop run, alert,<br/>keep serving last good data"]
    QC -->|pass| D["Split: origination<br/>1 row per loan"]
    QC -->|pass| E["Split: performance<br/>1 row per loan-month"]
    E --> F["Point-in-time features per release<br/>payment history, forbearance, status"]
    E --> F2["Gold: loan_outcomes<br/>default in the next 12 months,<br/>filled in as windows close"]
    D & F --> G["Gold: loan_snapshots<br/>1 row per loan per release"]
    F2 --> TR
    G --> RU["Rules engine: payment-trouble flag<br/>and severity tier"]
    G --> TR["Retrain model on payment-trouble loans<br/>of the 8 releases before the held-out one; calibrate"]
    RU --> L1["Payment-trouble list<br/>ordered by tier"]
    RU -->|"payment-trouble loans"| SC["Score with model"]
    TR --> SC
    SC -->|"order inside a tier,<br/>where the order check picks the model"| L1
    L1 --> WK["Totals by tier, movement<br/>and group; loans on request"]
    L1 --> Q["Review queue: 50 highest-ranked loans<br/>with no review, in each tier"]
    Q --> M{"Human review"}
    M -->|confirm| N["Confirmed loans"]
    M -->|dismiss| O["Dismissed + optional note logged"]
    H["HMDA API"] --> I["Aggregate to metro × year<br/>hmda_context"]
    I & L1 --> FR["Fairness check<br/>flag rates, precision and recall by group"]
    L1 --> P["Portfolio Analyst agent<br/>read-only SQL"]
    L1 --> RX["Risk Explainer agent<br/>rule and drivers + retrieved guidance"]
    P & RX & FR --> R["Streamlit app"]
```

## Pipeline orchestration (Airflow)

**How new data gets in.** Fannie Mae publishes a release each quarter, but not on a fixed date, so the pipeline checks daily. Each release re-issues the file for **every** acquisition quarter, each with the loans' full monthly history up to the release's data-as-of month. A new release therefore means re-downloading every acquisition quarter in scope (2019 Q1 onward) and keeping only the months that are new. The quarter endpoints expose no version field, so a release is labeled `r-{yyyyQq}` after the newest acquisition quarter the API offers ([Operations: Sizing](../operations.md#sizing)).

**Where Airflow runs.** Airflow 3 and Spark 4 run in Docker Compose on the processing EC2 instance `loansight-processing` (r6i.2xlarge: 8 vCPU, 64 GiB memory, 150 GB gp3 disk). The instance holds no code: on every boot it pulls the `loansight-pipeline` image tag it is set to (`staging` at first), which CI builds with the code and the Compose file inside ([Architecture: AWS resources](../architecture.md#aws-resources-terraform)).

- **Containers:** Airflow API server, scheduler and DAG processor with the LocalExecutor; a Postgres container for Airflow's metadata, on the instance's disk so run history survives a stop; and a Spark standalone master and worker.
- **Logs:** Airflow task logs go to CloudWatch Logs (`/loansight/airflow-tasks`), so they can be read while the instance is off; every container's output goes to `/loansight/processing`.
- **Credentials:** the pipeline's settings and secrets are Parameter Store parameters under `/loansight/pipeline/`; the instance writes `.env` from them on every start. S3 and EC2 access come from the instance's IAM role, so there are no AWS keys on the machine.

**Run lifecycle.**

```mermaid
sequenceDiagram
    participant EB as EventBridge Scheduler
    participant EC2 as Processing EC2
    participant AF as Airflow (Docker)
    participant FM as Fannie Mae API
    participant S3 as Amazon S3
    participant API as API EC2
    EB->>EC2: StartInstances (daily 06:00 UTC)
    EC2->>AF: boot: pull the pipeline image, docker compose up, then daily_run
    AF->>FM: request token, then the list of quarterly files
    FM-->>AF: token and file list (newest acquisition quarter)
    alt no new release
        AF->>EC2: StopInstances
    else new release
        AF->>FM: request link for each acquisition quarter
        FM-->>AF: signed link (expires in about an hour)
        AF->>FM: GET the signed link
        FM-->>AF: zip file (streamed to disk)
        AF->>S3: bronze zip, silver, gold, serving/, manifest
        API->>S3: read serving/staging.json (every 15 minutes, or on POST /serving/reload)
        S3-->>API: new release's DuckDB file
        AF->>EC2: StopInstances
    end
```

Production's API reads `serving/production.json`, which changes only when someone runs `promote_serving` for a release that checks out on staging ([Operations: Promote a release to production](../operations.md#promote-a-release-to-production)).

**DAGs.** One controller DAG starts the release run and the guidance refresh, waits for them, and always stops the instance at the end, even after a failure.

```mermaid
flowchart LR
    T["Instance boot<br/>daily_run runs"] --> W
    subgraph W["DAG daily_run"]
        direction LR
        A["run_fannie_release<br/>trigger fannie_release,<br/>wait for completion"] --> D["stop_instance<br/>trigger rule: all_done"]
        C["rag_refresh<br/>re-embed changed passages"] --> D
    end
```

| DAG | What it does | Usually |
|---|---|---|
| `daily_run` | Controller. Runs `run_fannie_release` (triggers `fannie_release` and waits) and the `rag_refresh` task side by side, then `stop_instance` (`all_done`): it waits up to 60 minutes for other work to go quiet, then stops the instance (`ec2:StopInstances` on itself) whatever the result. `dagrun_timeout` of 8 hours, so a hung task cannot keep the instance running. | Every day, when EventBridge starts the instance |
| `fannie_release` | Detects a new Fannie Mae release; if there is one, runs ingestion through the serving file (below). With the `release` param set, it skips download and silver and builds only that release's gold tables. | Stops at `detect_release` about 12 weeks in 13 |
| `fannie_backfill` | The one-time backfill from one trigger: `load_silver`, then one `release_<t>` task per quarter-end from 2019-03, oldest first, then `risk_steps` (triggers `risk_backfill`), then `stop_instance` | By hand, once per full load |
| `risk_backfill` | Runs the five risk tasks for each release from `start_release` (default 2022-03) to `end_release`, oldest first, skipping a release whose fairness report exists; then one `export_serving` | After the gold replay, or by hand for reruns |
| `promote_serving` | Copies a built release's gold, silver and serving file to production's copy under `loansight/production/`, writes `serving/production.json` last and asks production's API to reload | By hand, after a build checks out on staging |
| `hmda_bronze` | An hourly sensor checks the CFPB HMDA Data Browser API for a revised 2019–2025 dataset, a new year, or a year whose `hmda_context` is missing or stale; then downloads to `bronze/hmda/`, cleans to `silver/hmda_clean` and aggregates to `gold/hmda_context` (metro × year) | On its own `@daily` schedule; the sensor finds nothing except when the CFPB publishes |
| `rag_refresh` (task in `daily_run`) | Downloads the Selling Guide and Servicing Guide sections again, re-chunks, re-embeds only changed passages and writes the guidance index to `rag/{corpus_version}/`, then `rag/current.json`. A new glossary edition is uploaded to `rag/raw/glossary.pdf` by hand, because the glossary's site answers scripts with HTTP 403 | Embeds nothing |

Review decisions, LLM call logs and the response cache are stored in a SQLite file per environment on the API instance, the one that is always on (`/opt/loansight/data/<environment>/loansight.sqlite`). The API copies that file to S3 as `backups/<environment>/app-{timestamp}.sqlite` right after every review decision is saved, so a lost instance loses no reviews; a lifecycle rule deletes backups older than 30 days (Infrastructure, below). A task in each API makes one more copy every night at 03:00 UTC, which also covers the LLM call logs written since the last review. Each copy uses SQLite's backup command, so it is consistent even while the app is writing. S3 is read only to restore: when the API container starts and finds no SQLite file on the disk (a new or rebuilt instance), it downloads the newest copy and uses it. If that restore fails, the API makes no copies until it restarts, so a nearly empty file never becomes the newest copy. While the app runs, it only ever reads and writes the local file. This is not an Airflow task, because Airflow's instance is off most of the day ([Operations: Backups and restore](../operations.md#backups-and-restore)).

**DAG `fannie_release`.**

```mermaid
flowchart TD
    D1{"detect_release<br/>ShortCircuitOperator"} -->|no new release| X["skip all downstream"]
    D1 -->|new release| L["list_quarters<br/>2019Q1 … newest acquisition quarter"]
    L --> G
    subgraph G["per acquisition quarter (dynamic task mapping, 2 at a time)"]
        direction TB
        Q1["download_zip<br/>token → signed link → stream to EBS<br/>→ upload to bronze, SHA-256"] --> Q2{"gate_layout<br/>field count matches a<br/>layout in layouts.yaml?"}
        Q2 -->|no| F1["fail: new layout,<br/>map it in layouts.yaml"]
        Q2 -->|yes| Q3["spark_to_silver<br/>parse, type, keep codes (all loans)"]
        Q3 --> Q4{"reconcile_months<br/>past months vs silver:<br/>row counts and fingerprints;<br/>new months as expected;<br/>no loans vanished"}
        Q4 -->|all match| Q5["append new months only"]
        Q4 -->|"past months differ<br/>(≤ 1% of rows)"| Q6["rewrite this quarter's partition<br/>(Fannie Mae correction)"]
        Q4 -->|"missing or extra months,<br/>vanished loans, or > 1% changed"| F4["stop for review"]
        Q5 & Q6 --> Q7{"dq_silver<br/>row count matches the file,<br/>unique loan-month, nulls, ranges"}
        Q7 -->|fail| F2["fail: keep serving last release"]
        Q7 -->|pass| Q8["cleanup_local<br/>delete zips and unzipped files"]
    end
    G --> MF["write_manifest<br/>manifests/{release}.json, then latest.json"]
    MF --> S1["build_gold_auto<br/>gold.loan_snapshots for month t,<br/>outcomes for the 4 releases before t"]
    S1 --> DQ{"dq_gold<br/>point-in-time check, one row<br/>per loan per release"}
    DQ -->|fail| F3["fail"]
    DQ -->|pass| R1["rules_and_tiers<br/>gold.loan_flags"]
    R1 --> M1["retrain_model<br/>8 releases, calibrate on held-out"]
    M1 --> M2{"champion check<br/>inside retrain_model"}
    M2 -->|refit wins| M3["promote refit"]
    M2 -->|refit loses| M4["keep current model"]
    M3 & M4 --> M6["score_trouble_loans<br/>gold.loan_scores"]
    M6 --> W1["build_watchlist<br/>the list, each tier by rule or model;<br/>list_movement"]
    W1 --> FR["fairness_report"]
    FR --> SV["export_serving<br/>DuckDB file → serving/{release}/,<br/>then serving/staging.json"]
```

| Task | Operator | Reads | Writes | On failure |
|---|---|---|---|---|
| `choose_mode` | `@task.branch` | The `release` param | Nothing: sends the run to `detect_release` (param empty) or `build_gold` (param set) | Fails the run |
| `detect_release` | `@task.short_circuit` | Fannie Mae API (token, file list), `manifests/latest.json` | XCom: release ID | Retries 3× with exponential backoff, then fails. Nothing downstream runs. |
| `list_quarters` | `@task` | XCom | XCom: acquisition quarters in order | Fails the run on a missing quarter |
| `download_zip` | `@task` (mapped, 2 at a time) | Fannie Mae API | Local file; `bronze/fannie_mae/zip/{release}/{yyyyQq}.zip`; size, SHA-256, row count | Retries 3×. Each try asks for a new signed link, because links expire in about an hour. |
| `gate_layout` | `@task` (mapped) | The zip's first lines, `layouts.yaml` | Layout version in the Spark job's arguments | Fails the quarter with "new layout: map it in layouts.yaml". Nothing is loaded until a person adds the new layout. |
| `spark_to_silver` | `SparkSubmitOperator` (mapped, 2 at a time) | Local file | `silver/fannie_performance`, `silver/fannie_origination` (partition `acq_quarter=…`), `silver/_state/fannie_mae/{quarter}.json` | Retries once. Writes go to a temporary path and are moved into place only after `dq_silver` passes. |
| `reconcile_months` | part of the Spark job | Silver's row count and fingerprint per reporting month (a sum of `xxhash64` over each typed row, independent of row order), the loans active in the last loaded month | Only the new months; `mode=rewrite` for a corrected quarter; new fingerprints in `silver/_state/` | Small corrections (≤ 1% of a quarter's past rows) rewrite that quarter. Stops the run (exit 4) if a past month is missing, if an active loan disappears without a zero-balance code, or if more than 1% of past rows changed. |
| `dq_silver` | part of the Spark job | New silver partition | Check results in the manifest: row count matches the file, one row per loan-month, nulls under their limits, values in range | Fails the run (exit 5). Silver is not replaced. |
| `write_manifest` | `@task` | Each quarter's silver metrics | `manifests/{release}.json`: files, sizes, checksums, row counts, check results; then `manifests/latest.json` | Fails the run if any quarter's checks failed |
| `cleanup_local` | `@task` (mapped) | none | Deletes the zip and unzipped files | Always runs (`all_done`) so the disk does not fill up |
| `gold_release_month` | `@task` | XCom | The release's quarter-end month (2026Q2 → `2026-06`) | Fails the run |
| `build_gold_auto` (`build_gold` on a param run) | `SparkSubmitOperator` | Silver | `gold/loan_snapshots/release=t`; `gold/loan_outcomes` for the 4 releases before _t_, plus any release named as corrected. Its `dq_gold` step checks for duplicate loans and recomputes a 200-loan sample with the `common/` functions from months up to _t_ only | Retries once. Writes go to `gold/_tmp/{t}/` and move into place only after `dq_gold` passes. |
| `record_gold_auto` (`record_gold`) | `@task` | The gold job's metrics | Logs snapshot and outcome counts | Fails the run unless `status` is `ok` |
| `rules_and_tiers` | `@task` (DuckDB) | Snapshot | `gold/loan_flags/release=t` | Retries once, then fails the run |
| `retrain_model` | `@task` (scikit-learn) | Payment-trouble snapshots and outcomes for the 8 training releases and the held-out release; the model in use | A `gold/model_registry` row (refit, champion check, order check) and `models/{version}/model.json` | Retries once, then fails. The current model is untouched. |
| `score_trouble_loans` | `@task` | Snapshot, the model in use | `gold/loan_scores/release=t` | Retries once, then fails the run |
| `build_watchlist` | `@task` | Flags, scores, each tier's order source, previous release's list | `gold/watchlist/release=t`, `gold/list_movement/release=t` | Retries once, then fails the run |
| `fairness_report` | `@task` | Watchlist, outcomes, `hmda_context` | `gold/fairness_report/release=t`, and again for the 4 releases before _t_, whose outcomes gold just refreshed | Retries once, then fails the run |
| `export_serving` | `@task` (DuckDB) | Every served release's gold tables; silver for `loan_history` and `loan_index` | `serving/{release}/loansight.duckdb` (checked against `SERVING_TABLES` first): the list, rows for listed loans only and summary tables, 1.52 GB for 18 releases on Dec 15 2026; then `serving/{release}/pointer.json` and `serving/staging.json` last, and a record under `bronze/_manifests/serving/`; then `POST /serving/reload` on staging's API | Retries once, then fails. The pointer is written last, so the API keeps the previous release. A failed reload only leaves the switch to the API's 15-minute timer. |

**Rules that hold across every task.**

- **Idempotent.** Rerunning a task overwrites its own output and nothing else. Gold, serving and manifests are written to paths keyed by release. Silver is keyed by acquisition quarter; a quarter rewritten for a correction is written to a temporary path and swapped in whole.
- **Serving is all-or-nothing.** Each API reads only the serving file its pointer names (`serving/staging.json` or `serving/production.json`), after checking its size, SHA-256 and served releases. A failed run leaves the app on the last good release, and partly written gold partitions are never read ([Data: Serving pointers](../data.md#serving-pointers)).
- **One run at a time.** Every DAG has `max_active_runs=1`, so two runs never write the same silver partition or race to update a pointer.
- **Throttled.** Every release re-delivers every acquisition quarter, so each run downloads all of them: 30 for release `r-2026Q2`, 16.7 GB of zips, and one more each quarter. At most two download and process at once. The largest unzipped quarter (2020Q4) is 25.8 GB, so this keeps the 150 GB disk from filling, with room for Spark's temporary files. Only the new months are written to silver (`reconcile_months`).
- **Backfill (first run only).** Fannie Mae's API offers only its latest release, but that release holds every month of history, so past releases are rebuilt from it rather than downloaded. One trigger of `fannie_backfill` runs all four steps ([Operations: Backfill](../operations.md#backfill)):
  1. **Load.** `load_silver` triggers `fannie_release` with no param, which downloads every acquisition quarter from 2019 Q1 onward once (two at a time, as above). With silver empty, every month counts as new.
  2. **Snapshots and outcomes for every quarter-end** from March 2019 to the latest release: one `release_<t>` task per month, each triggering `fannie_release` with `{"release": t}`, oldest first, so each run finds the outcome windows it refreshes. The releases before March 2022 are never shown in the app; they are needed because the model for March 2022 trains on releases back to March 2019. Each snapshot uses only months up to its release.
  3. **Rules, retrain and scores, oldest release first,** from March 2022 to the latest release, in `risk_backfill`. The order matters: each release's champion check compares the new model with the one promoted at the previous release, so every past list is ranked by the model that would have been in use then.
  4. **One `export_serving`** at the end, writing the serving file with every served release.

  Past releases are rebuilt from today's data, which includes any corrections Fannie Mae made after the original release, so the replay is slightly cleaner than a live run would have been. On the processing instance on Dec 13 2026, step 1 took 4 h 48 min and step 2 took 5 h 41 min for 30 releases ([backfill run report](../backfill-aws-report.md)); steps 3 and 4 (`risk-backfill-4`, Dec 15 2026) took 51 minutes for 18 releases. Those runs were triggered step by step; `fannie_backfill`, which chains them, has not run on AWS yet.

## Infrastructure (Terraform)

Every AWS resource is defined in Terraform ([`infra/`](../../infra/README.md)), so the whole setup can be created, changed or deleted with `terraform apply` and `terraform destroy`. Region `us-east-1`. LoanSight keeps everything under the `loansight/` prefix in the course team's existing bucket, and Terraform state is kept there under `loansight/tfstate/`. An admin applies changes from a laptop after the PR merges; CI runs `terraform fmt -check`, `terraform validate` and `terraform test`. The full table, with one row per resource, is in [Architecture: AWS resources](../architecture.md#aws-resources-terraform).

| Resource | Terraform type | Settings |
|---|---|---|
| **Data prefix** | `aws_s3_bucket` (data source: looked up, not created) | `loansight/` in the course bucket: `bronze/`, `silver/`, `gold/`, `serving/`, `rag/`, `models/`, `manifests/`, `logs/`, `backups/`, `dvc/`, `tfstate/`, and `production/` for production's own copy. Terraform sets no bucket-wide settings (the bucket's default SSE-S3 encryption applies); every role is limited to the prefix. |
| **Lifecycle rules** | `aws_s3_bucket_lifecycle_configuration` | `loansight/bronze/fannie_mae/zip/`: delete after 100 days. `loansight/backups/`: delete after 30 days. Unfinished uploads under `loansight/`: delete after 7 days. |
| **Network** | `aws_vpc`, `aws_subnet`, `aws_internet_gateway`, `aws_route_table` | LoanSight's own VPC with one public subnet in `us-east-1a`, routed to the internet. |
| **Container registries** | `aws_ecr_repository` + `aws_ecr_lifecycle_policy` | `loansight-api` and `loansight-app`, pushed by `deploy.yml`; `loansight-pipeline`, pushed by `pipeline-image.yml` as `staging`, `main` and `sha-<commit>`. Each keeps the last 10 images. |
| **Processing instance** | `aws_instance` | `loansight-processing`: r6i.2xlarge (8 vCPU, 64 GiB), 150 GB gp3 disk (`processing_disk_gb`), Ubuntu 24.04, IMDSv2. Pulls the pipeline image and starts the Compose stack on every boot. Stopped except during runs. |
| **API instance** | `aws_instance` + `aws_eip` + `aws_eip_association` | `loansight-api`: t3.medium (2 vCPU, 4 GiB), 30 GB gp3 disk, Ubuntu 24.04, IMDSv2. Caddy and four containers: the API (capped at 1.5 GB) and the Streamlit app (capped at 512 MB), each for production and staging. Always on, with a fixed public IP (Elastic IP) and `sslip.io` hostnames, so Caddy gets HTTPS certificates with no DNS setup. |
| **Firewall rules** | `aws_security_group` + `aws_vpc_security_group_ingress_rule` / `egress_rule` | API instance: inbound 80 and 443 only. Processing instance: no inbound. Both: outbound 80 and 443. No SSH port or key pair: the team connects with AWS Systems Manager Session Manager. |
| **Processing role** | `aws_iam_role` + `aws_iam_role_policy` + instance profile | Read and write `loansight/` (except `tfstate/` and `dvc/`); pull `loansight-pipeline`; stop its own instance; read `/loansight/pipeline/*` in Parameter Store; write its log groups; Session Manager access. |
| **API role** | `aws_iam_role` + `aws_iam_role_policy` + instance profile | Read `serving/`, `rag/`, `gold/` (except `gold/hmda_context/`) and `silver/fannie_performance/`; read and write `backups/` (write after each review, read to restore on startup); pull the API and app images from ECR; read `/loansight/api/` and `/loansight/app/` in Parameter Store; Session Manager access. No access to `bronze/`. |
| **GitHub Actions access** | `aws_iam_openid_connect_provider` + `aws_iam_role` | OIDC, no AWS keys: `loansight-ci-dvc-read` (CI reads the test fixture), `loansight-ci-pipeline-push` (only `staging` or `main`), `loansight-github-deploy` (only the `staging` or `production` GitHub environment; pushes images and runs `start.sh` on the API instance through SSM). |
| **Team access** | `aws_iam_group`, `aws_iam_policy`, `aws_iam_user_group_membership` | `loansight-developers` (bucket prefix, start and stop the processing instance, Session Manager on both instances) and `loansight-dvc-writers`. |
| **Logs** | `aws_cloudwatch_log_group`, `aws_ssm_parameter`, `aws_ssm_association` | `/loansight/api`, `/loansight/processing` (every container's output, through Docker's `awslogs` driver) and `/loansight/airflow-tasks` (Airflow remote logging), kept 30 days (`log_retention_days`). A CloudWatch agent on each instance, kept installed by Systems Manager associations, sends the start logs. |
| **Daily start** | `aws_scheduler_schedule` + `aws_iam_role` | `loansight-processing-daily`: `cron(0 6 * * ? *)` in UTC, calls `ec2:StartInstances` on the processing instance only, retried up to 3 times within an hour. On since Dec 15 2026 (`processing_schedule_enabled`). |
| **Cost alert** | `aws_budgets_budget` | `loansight-monthly`: email to `alert_email` when actual monthly cost passes 80% of `budget_limit_usd` ($60, so $48). |

Not in Terraform: the bucket itself (it belongs to the course team), the IAM users (only their group memberships are managed), and the secret values: the API key, the LLM provider keys and the Fannie Mae and CFPB settings are Parameter Store parameters set with `aws ssm put-parameter`, never in the Terraform files, its state or the repository. [`infra/parameters.tf`](../../infra/parameters.tf) lists every expected parameter and warns on each plan about one that is missing ([Operations: Secrets](../operations.md#secrets)). The API spec site and the Codelab are deployed to Vercel by `deploy.yml`.

## Components

Each component in one line, with the page that documents it. The API endpoints and front-end pages are listed here in full.

1. **Data ingestion.** Airflow gets an OAuth client-credentials token, requests a fresh signed link per acquisition quarter from the Fannie Mae API, downloads each zip to bronze, and records size, checksum and row count in the manifest; `hmda_bronze` loads HMDA when the CFPB publishes or revises a year. See [Pipeline orchestration](#pipeline-orchestration-airflow).
2. **Cleaning and preprocessing.** Spark detects the layout from the field count (`layouts.yaml`), types every field, turns values that fail their type into NULL and `MMYYYY` into dates, and writes silver directly, keeping Fannie Mae's category codes (text labels come from `code_labels`). See [Data: Silver](../data.md#silver).
3. **Data-quality checks.** Written into the Spark jobs and run on every release; a failed check stops the run and the app keeps the last good release. See `reconcile_months`, `dq_silver` and `dq_gold` above and [Data: Data-quality checks](../data.md#data-quality-checks).
4. **Transformation.** Spark builds silver (partitioned by acquisition quarter, sorted by loan ID) and the per-release gold tables `loan_snapshots` and `loan_outcomes`, from the label and feature definitions in `common/`. See [Data: Gold tables](../data.md#gold-tables).
5. **Rules engine and model.** Payment-trouble flag and severity tier (1–4) for every active loan; a logistic regression (`L43`) trained on payment-trouble loans, retrained and calibrated each release, with a champion check; an order check that picks the rule order (r2) or the model's probability for each tier. See [Model: The list](../model.md#6-the-list).
6. **Guidance search (RAG).** Passages from the Selling Guide, the Servicing Guide and the loan performance glossary (307 chunks on Dec 12 2026, from 19 guide sections and 118 glossary fields), embedded with fastembed (`BAAI/bge-small-en-v1.5`) and stored as `chunks.parquet` and `embeddings.npy` in `rag/{corpus_version}/`; exact cosine search, no vector database. Agents reach it through the `search_guidance` MCP tool. See [Agents: Guidance index](../agents.md#guidance-index-rag).
7. **LLM workflows.** A LangGraph router sends each `/ask` question to the Risk Explainer or the Portfolio Analyst, which read data only through the `loansight-data` MCP server and its six read-only tools. Every LLM call goes through one LiteLLM Router: OpenAI by default, Groq then OpenRouter as fallbacks. See [Agents: MCP tools](../agents.md#mcp-tools) and [Model configuration](../agents.md#model-configuration-litellm).
8. **Guardrails.** Input checks (length, prompt injection, protected characteristics) before the router, the sqlglot validator and a read-only DuckDB connection for `run_sql`, and Pydantic, grounding, citation and credit-decision-language checks before any answer is returned. See [Agents: Guardrails](../agents.md#guardrails).
9. **Human review.** Each release, analysts confirm or dismiss loans from a review queue in each tier: the 50 highest-ranked loans with no review yet (`review_queue_size`), refilled as loans are reviewed. Either decision can carry an optional note, which is read when the model is retrained. A review records the analyst's judgment and does not change the loan, its score or the list. Reviews are stored in SQLite, which the agents cannot read. Low-confidence agent answers are labeled (`needs_review`).
10. **REST API.** Specified in OpenAPI 3.1: [`docs/api/openapi.yaml`](../api/openapi.yaml) (version 0.2.0), browsable at **[loansight-api-docs.vercel.app](https://loansight-api-docs.vercel.app)** (staging: [loansight-api-docs-staging.vercel.app](https://loansight-api-docs-staging.vercel.app)). It covers 17 operations with their parameters, request and response schemas, and error codes: loan lookup (`/loans/{loan_id}`), the list (`/watchlist`, `/watchlist/summary`, `/watchlist/movement`), the review queues and reviews (`/review-queue`, `/watchlist/{loan_id}/review`, `/reviews`), the agents (`/explain`, `/ask`), portfolio and fairness summaries (`/portfolio/summary`, `/fairness`), releases and the model (`/releases`, `/model/registry`, `/model/design-check`, `/model/queue-results`), `/serving/reload` and `/health`. Every call except `/health` needs the `X-API-Key` header. FastAPI serves the same contract as interactive Swagger UI at `/docs`, and `tests/test_contract.py` fails if the app has a route the spec doesn't, or a different `operationId`. See [`api/README.md`](../../api/README.md).

11. **Front-end application (Streamlit).** Two containers on the API instance (production and staging), behind Caddy, calling the API inside the instance, so the API key never leaves it. No password: each reviewer picks their name at a sign-in step, which the browser remembers. See [`app/README.md`](../../app/README.md#how-it-is-built). Wireframes for the pages are below the list.
    - **Release selector:** at the top of Home and in the sidebar on every other page; any served release from March 2022 to June 2025 (outcomes complete), September 2025 to March 2026 (outcomes so far), or June 2026 (live)
    - **Servicer filter:** one sidebar choice that narrows the portfolio, the list and the review queues to one servicer
    - **Home:** the service's health
    - **Payment-trouble list:** a card per tier with its count and whether the rule or the model orders it; what changed since the previous release (new, worse tier, better tier, recovered, defaulted, paid off or left), with the full from/to table; the loans, 100 per page with CSV for all, filtered by tier, group (state, acquisition year, servicer, channel, purpose or metro), change and loan ID, and for past releases a **What happened** column
    - **Review queues:** one queue per tier with a progress bar; one loan at a time with an optional note, Confirm and Dismiss; the next loan comes up after each decision
    - **Confirmed loans:** every reviewed loan with its decision, reviewer and time, its tier and probability then and at the live release, and its outcome so far; CSV download
    - **Loan detail:** a search box that opens any loan, listed or not; why the loan is flagged, its origination details, the 36-month payment chart, its tier across releases, the Risk Explainer's explanation and, for past releases, what happened; Confirm and Dismiss while the loan is in its tier's queue
    - **Portfolio:** active loans and balance, loans on the list, the 12-month default rate and the median probability; default rate by acquisition year, list loans by year and tier, and the share of active loans on the list over time; a table by acquisition year, state, metro or servicer
    - **Fairness:** flag rate, precision and recall of the list or the review queues by state, with an all-loans row, and the limits of the data stated on the page
    - **Ask LoanSight:** chat with the agents, showing who answered, the grounding check, the rows with CSV download, the SQL and each data-tool call behind each answer
    - **Releases and model:** every served release with its outcome status, the model that scored it, the champion check and each tier's order; every retrain; the 14-release design check (rule 0) and the queue results per release and tier

    **Wireframes.** Layout and content, not visual design. Blue tags name the API endpoint behind each part; dashed boxes are other states of the same page; values in [brackets] are placeholders the pipeline fills in.

    <details><summary>Payment-trouble list</summary>

    ![Payment-trouble list wireframe](../images/wireframes/payment-trouble.png)

    </details>

    <details><summary>Loan detail</summary>

    ![Loan detail wireframe](../images/wireframes/loan-detail.png)

    </details>

    <details><summary>Portfolio dashboard</summary>

    ![Portfolio dashboard wireframe](../images/wireframes/portfolio.png)

    </details>

    <details><summary>Fairness view</summary>

    ![Fairness view wireframe](../images/wireframes/fairness.png)

    </details>

    <details><summary>Ask LoanSight</summary>

    ![Ask LoanSight wireframe](../images/wireframes/ask-loansight.png)

    </details>

    <details><summary>Releases and model</summary>

    ![Releases and model wireframe](../images/wireframes/releases-and-model.png)

    The built page on the serving fixture: the rule-0 card and the queue results.

    ![The rule-0 card on the Releases and model page](../images/screenshots/releases-and-model-rule0.png)

    ![The queue results on the Releases and model page](../images/screenshots/releases-and-model-queue-results.png)

    </details>

---

← [5.2 Technology stack](05-2-technology-stack.md) · [Contents](README.md) · [5.4 Data processing and transformation](05-4-data-processing.md) →
