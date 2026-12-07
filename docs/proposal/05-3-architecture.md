[LoanSight proposal](../../README.md) › [Contents](README.md) › 5.3 Architecture

# 5.3 Architecture

## System architecture

**Cloud deployment.** Where each part runs on AWS and outside it. Source: [`docs/architecture/loansight_architecture.drawio`](../architecture/loansight_architecture.drawio) (open in draw.io); [SVG version](../architecture/loansight_architecture.svg).

![LoanSight cloud architecture](../architecture/loansight_architecture.png)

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
        BR["Bronze<br/>latest zips only"]
        SL["Silver<br/>typed, all loans"]
        GD["Gold<br/>loan_snapshots, flags,<br/>scores, watchlist"]
    end

    SP["Spark in Docker<br/>processing EC2"]
    ML["Rules engine +<br/>model retrain and scoring"]
    EMB["Embedding job"]

    subgraph AI["Agent layer (LangGraph)"]
        RT["Router"]
        RE["Risk Explainer"]
        PA["Portfolio Analyst"]
        GR["Guardrails"]
        MCP["MCP server<br/>get_loan · search_guidance · run_sql<br/>list_tables · describe_table · schema_overview"]
        VS["Guidance index"]
    end

    subgraph Serving
        API["FastAPI<br/>API EC2"]
        UI["Streamlit app"]
        HITL["Human review<br/>queue"]
    end

    FNMA & HMDA --> AF
    AF --> BR --> SP --> SL --> SP --> GD
    GD --> ML --> MR[("Model files in S3<br/>+ model_registry")]
    ML --> GD
    DOCS --> EMB --> VS
    UI <--> API
    API --> MR
    API <--> RT
    RT --> RE & PA
    RE --> VS
    PA --> MCP --> GD
    RE & PA --> GR --> API
    API --> HITL
```

## Data flow diagram

```mermaid
flowchart TD
    A["Fannie Mae API<br/>request signed link per quarter"] --> B["Download zip to S3 bronze<br/>+ checksum, size, row count"]
    B --> C["Spark: detect layout version, parse,<br/>cast types, decode codes"]
    C --> QC{"Data-quality checks"}
    QC -->|fail| STOP["Stop run, alert,<br/>keep serving last good data"]
    QC -->|pass| D["Split: origination<br/>1 row per loan"]
    QC -->|pass| E["Split: performance<br/>1 row per loan-month"]
    E --> F["Point-in-time features per release<br/>payment history, forbearance, status"]
    E --> F2["Gold: loan_outcomes<br/>default in the next 12 months,<br/>filled in as windows close"]
    D & F --> G["Gold: loan_snapshots<br/>1 row per loan per release"]
    F2 --> TR
    G --> RU["Rules engine: payment-trouble flag<br/>and severity tier"]
    G --> TR["Retrain model on the 8 latest releases<br/>with known outcomes; calibrate"]
    RU --> L1["Payment-trouble list<br/>ordered by tier"]
    RU -->|"clean payment record"| SC["Score with model"]
    TR --> SC
    SC --> L2["Hidden-risk list<br/>top 0.5% by model score"]
    L1 --> WK["Totals by tier, movement<br/>and group; loans on request"]
    L2 --> Q["Review queue: 50 highest-ranked<br/>loans new to the list"]
    Q --> M{"Human review"}
    M -->|approve| N["Confirmed watch"]
    M -->|reject| O["Dismissed + reason logged"]
    H["HMDA API"] --> I["Aggregate to metro × year<br/>hmda_context"]
    I & L1 & L2 --> FR["Fairness check<br/>flag rates and precision by metro group"]
    G & L1 & L2 --> P["Portfolio Analyst agent<br/>read-only SQL"]
    L1 & L2 --> Q["Risk Explainer agent<br/>rule or drivers + retrieved guidance"]
    P & Q & FR --> R["Streamlit app"]
```

## Pipeline orchestration (Airflow)

**How new data gets in.** Fannie Mae publishes a release each quarter, but not on a fixed date, so the pipeline checks weekly. Each release re-issues the file for **every** acquisition quarter, each with the loans' full monthly history up to the release's data-as-of month. A new release therefore means re-downloading every acquisition quarter in scope (2019 Q1 onward) and keeping only the months that are new.

**Where Airflow runs.** Airflow and Spark run in Docker Compose on the processing EC2 instance (r6i.2xlarge: 8 vCPU, 64 GiB memory, 200 GB EBS volume; sized for the full data and confirmed by measuring one full release, the first task of M2):

- **Containers:** Airflow scheduler and webserver with the LocalExecutor; a Postgres container for Airflow's metadata, on the EBS volume so run history survives a stop; and a Spark standalone master and worker.
- **Logs:** Airflow task logs are written to S3 (`logs/airflow/`), so they can be read while the instance is off.
- **Credentials:** the Fannie Mae and FFIEC credentials are instance environment variables. S3 and EC2 access come from the instance's IAM role, so there are no AWS keys on the machine.

**Run lifecycle.**

```mermaid
sequenceDiagram
    participant EB as EventBridge Scheduler
    participant EC2 as Processing EC2
    participant AF as Airflow (Docker)
    participant FM as Fannie Mae API
    participant S3 as Amazon S3
    participant API as API EC2
    EB->>EC2: StartInstances (Mondays 06:00 UTC)
    EC2->>AF: boot: docker compose up, then trigger weekly_run
    AF->>FM: request token, then link for a reference quarter
    FM-->>AF: token and signed link (file size, date)
    alt no new release
        AF->>EC2: StopInstances
    else new release
        AF->>FM: request link for each acquisition quarter
        FM-->>AF: signed link (expires in about an hour)
        AF->>FM: GET the signed link
        FM-->>AF: zip file (streamed to disk)
        AF->>S3: bronze zip, silver, gold, serving/, manifest
        API->>S3: read serving/current.json (every 15 minutes)
        S3-->>API: new release's DuckDB file
        AF->>EC2: StopInstances
    end
```

**DAGs.** One controller DAG starts the three data DAGs and the glossary watch, waits for them, and always stops the instance at the end, even after a failure.

```mermaid
flowchart LR
    T["Boot script<br/>triggers weekly_run"] --> W
    subgraph W["DAG weekly_run"]
        direction LR
        A["trigger fannie_release<br/>wait for completion"] --> D["stop_instance<br/>trigger rule: all_done"]
        B["trigger hmda_annual<br/>wait for completion"] --> D
        C["trigger rag_refresh<br/>wait for completion"] --> D
        E["watch_glossary<br/>warn if the file layout<br/>document changed"] --> D
    end
```

| DAG | What it does | Usually |
|---|---|---|
| `weekly_run` | Controller. Starts the three DAGs below and the `watch_glossary` task in parallel and waits for them, then stops the instance (`ec2:StopInstances` on itself) whatever the result. `dagrun_timeout` of 8 hours, so a hung task cannot keep the instance running. | Every Monday |
| `fannie_release` | Detects a new Fannie Mae release; if there is one, runs ingestion through serving (below) | Stops at the first task about 12 weeks in 13 |
| `hmda_annual` | Checks the FFIEC Data Browser API for a new HMDA year; if found, downloads it to `bronze/hmda/`, cleans it to `silver/hmda_clean`, and aggregates to `gold/hmda_context` (metro × year) | Stops at the first task except once a year |
| `rag_refresh` | Hashes the Selling Guide, Servicing Guide and glossary; re-chunks and re-embeds only changed passages and writes the guidance index to `rag/` | Stops at the first task |
| `watch_glossary` (task in `weekly_run`) | Downloads Fannie Mae's Glossary and File Layout document, compares its SHA-256 with the last one recorded, and emails a warning if it changed. A warning only: it never stops a run | Finds no change |

Review decisions and LLM call logs are stored in a SQLite file on the API instance, the one that is always on. The API copies that file to S3 as `backups/app-{timestamp}.sqlite` right after every review decision is saved, so a lost instance loses no reviews; a lifecycle rule deletes backups older than 30 days (Infrastructure, below). A nightly cron job on the same instance makes one more copy, which also covers the LLM call logs written since the last review. Each copy uses SQLite's backup command, so it is consistent even while the app is writing. S3 is read only to restore: when the API container starts and finds no SQLite file on the disk (a new or rebuilt instance), it downloads the newest `backups/app-*.sqlite` and uses it, so review history survives a lost instance. While the app runs, it only ever reads and writes the local file. This is not an Airflow task, because Airflow's instance is off most of the week.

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
        Q2 -->|yes| Q3["spark_to_silver<br/>parse, type, decode (all loans)"]
        Q3 --> Q4{"reconcile_months<br/>past months vs silver:<br/>row counts and fingerprints;<br/>new months as expected;<br/>no loans vanished"}
        Q4 -->|all match| Q5["append new months only"]
        Q4 -->|"past months differ<br/>(≤ 1% of rows)"| Q6["rewrite this quarter's partition<br/>(Fannie Mae correction)"]
        Q4 -->|"missing or extra months,<br/>vanished loans, or > 1% changed"| F4["stop for review"]
        Q5 & Q6 --> Q7{"dq_silver<br/>row count matches the file,<br/>unique loan-month, nulls, ranges"}
        Q7 -->|fail| F2["fail: keep serving last release"]
        Q7 -->|pass| Q8["cleanup_local<br/>delete unzipped files"]
    end
    G --> S1["build_snapshot<br/>gold.loan_snapshots for month t"]
    S1 --> S2["update_outcomes<br/>outcomes for the last 4 releases"]
    S2 --> DQ{"dq_gold<br/>point-in-time check, one row<br/>per loan per release"}
    DQ -->|fail| F3["fail"]
    DQ -->|pass| R1["rules_and_tiers<br/>gold.loan_flags"]
    DQ -->|pass| M1["retrain_model<br/>8 releases, calibrate on held-out"]
    M1 --> M2{"champion_check<br/>BranchPythonOperator"}
    M2 -->|refit wins| M3["promote refit"]
    M2 -->|refit loses| M4["keep current model"]
    M2 -->|model loses to risk points| M5["use risk-points ranking<br/>and say so in the app"]
    M3 & M4 & M5 --> M6["score_clean_loans<br/>gold.loan_scores, model_registry"]
    R1 & M6 --> W1["build_watchlist<br/>both lists"]
    W1 --> FR["fairness_report"]
    FR --> SV["export_serving<br/>DuckDB file → serving/{release}/,<br/>then serving/current.json"]
    SV --> MF["write_manifest"]
```

| Task | Operator | Reads | Writes | On failure |
|---|---|---|---|---|
| `detect_release` | `ShortCircuitOperator` | Fannie Mae API (token, signed link for 2019 Q1), last manifest | XCom: release ID | Retries 3× with backoff, then fails. Nothing downstream runs. |
| `list_quarters` | `@task` | Manifest | XCom: list of acquisition quarters | Fails the run |
| `download_zip` | `@task` (mapped) | Fannie Mae API | Local EBS file; `bronze/fannie_mae/zip/{release}/{yyyyQq}.zip`; size and SHA-256 | Retries 3×. Each retry asks for a new signed link, because links expire in about an hour. |
| `gate_layout` | `@task` (mapped) | Local file, `layouts.yaml` | Layout version in XCom (used by `spark_to_silver` to pick the column mapping) | Fails the quarter with “new layout: map it in layouts.yaml”. Nothing is loaded until a person adds the new layout. |
| `spark_to_silver` | `SparkSubmitOperator` (mapped) | Local file | `silver/fannie_performance`, `silver/fannie_origination` (partition `acq_quarter=…`) | Retries once. Writes go to a temporary path and are moved into place only after `dq_silver` passes. |
| `reconcile_months` | part of the Spark job | Silver's row count and fingerprint per reporting month (a combined hash of every row, independent of row order), the last loaded month, the loans active in it | Rebuild flag per quarter; changed months listed in the manifest; new fingerprints stored with silver | Small corrections (≤ 1% of a quarter's past rows) rewrite that quarter. Stops the run if the new months are not exactly the next quarter, if an active loan disappears without a zero-balance code, or if more than 1% of past rows changed (likely a bad file, not a correction). |
| `dq_silver` | part of the Spark job (mapped) | New silver partition | Check results in the manifest: row count matches the file, one row per loan-month, nulls under their limits, values in range | Fails the run. Silver is not replaced. |
| `cleanup_local` | `@task` (mapped) | none | Deletes unzipped files | Always runs (`all_done`) so the disk does not fill up |
| `build_snapshot` | `SparkSubmitOperator` | Silver | `gold/loan_snapshots/release=t` | Fails the run |
| `update_outcomes` | `SparkSubmitOperator` | Silver, changed months from the manifest | `gold/loan_outcomes` for the 4 most recent earlier releases (`complete` for _t_ − 12, `so_far` for the others), plus any earlier release whose 12-month window includes a corrected month | Fails the run |
| `dq_gold` | `@task` | Gold snapshot, silver | Check results: no defaulted or exited loans in the snapshot, default rate of the release whose outcomes just completed within the expected range, point-in-time check on a sample of loans (rebuilt with later months blanked, features must match) | Fails the run |
| `rules_and_tiers` | `@task` (DuckDB) | Snapshot | `gold/loan_flags/release=t` | Fails the run |
| `retrain_model` | `@task` (scikit-learn) | Snapshots and outcomes for the 9 latest complete releases | Candidate model in `models/{version}/` | Fails the run. The current model is untouched. |
| `champion_check` | `BranchPythonOperator` | Candidate, current model, held-out release | Decision in `model_registry` | n/a |
| `score_clean_loans` | `@task` | Snapshot, chosen model | `gold/loan_scores/release=t` | Fails the run |
| `build_watchlist` | `@task` | Flags, scores, previous release's flags | `gold/watchlist/release=t` (both lists and the 50-loan review queue), `gold/list_movement/release=t` | Fails the run |
| `fairness_report` | `@task` | Watchlist, `hmda_context` | `gold/fairness_report/release=t` | Fails the run |
| `export_serving` | `@task` | Gold tables (not `hmda_context`), silver for `loan_history` | `serving/{release}/loansight.duckdb`: the lists, rows for listed loans only, and summary tables (Section 5.5), about 1–2 GB with every loan (estimate; measured in M2); then `serving/current.json`. Full tables stay in `gold/` | Fails the run. `current.json` is written last, so the API keeps the previous release. |
| `write_manifest` | `@task` | XComs | `manifests/{release}.json`: files, sizes, checksums, row counts, check results, model version, DuckDB version | Fails the run |

**Rules that hold across every task.**

- **Idempotent.** Rerunning a task overwrites its own output and nothing else. Gold, serving and manifests are written to paths keyed by release. Silver is keyed by acquisition quarter, and each release's new loan-months go into files named by that release inside the quarter's partition, so a rerun replaces those files instead of adding the rows twice. A quarter rewritten for a correction is written to a temporary path and swapped in whole.
- **Serving is all-or-nothing.** The API reads only the serving file that `serving/current.json` points to, and reads gold in S3 only for the releases listed in it. A failed run leaves the app on the last good release, and partly written gold partitions are never read.
- **One run at a time.** `fannie_release` has `max_active_runs=1`, so two runs never write the same silver partition or race to update `current.json`.
- **Throttled.** Every release re-delivers every acquisition quarter (each zip holds that quarter's full history), so each run downloads all of them, about 30 today and one more each quarter. At most two download and process at once. Each unzipped quarter is up to about 8.5 GiB, so this keeps the 200 GB disk from filling, with room for Spark's temporary files. Only the new months are written to silver (`reconcile_months`).
- **Backfill (first run only).** Fannie Mae's API offers only its latest release, but that release holds every month of history, so past releases are rebuilt from it rather than downloaded.
  1. **Load.** The first run downloads every acquisition quarter from 2019 Q1 onward once (two at a time, as above). With silver empty, every month counts as new.
  2. **Snapshots and outcomes for every quarter-end** from March 2019 to the latest release (29 past releases before June 2026). The 12 releases from March 2019 to December 2021 are never shown in the app; they are needed because the model for March 2022 trains on releases back to March 2019. Each snapshot uses only months up to its release, as in Section 5.8. Outcomes come from silver in one pass, `complete` wherever the 12 months have passed.
  3. **Rules, retrain and scores, oldest release first,** from March 2022 to the latest release. The order matters: each release's champion check compares the new model with the one promoted at the previous release, so every past list is ranked by the model that would have been in use then.
  4. **One `export_serving`** at the end, writing the serving file with every served release.

  Steps 2–4 run as `fannie_release` triggered with a `release` parameter: when it is set, the download and silver tasks are skipped, and runs go one at a time. Past releases are rebuilt from today's data, which includes any corrections Fannie Mae made after the original release, so the replay is slightly cleaner than a live run would have been. M2 measures how long the backfill takes.

## Infrastructure (Terraform)

Every AWS resource is defined in Terraform (`infra/`), so the whole setup can be created, changed or deleted with `terraform apply` and `terraform destroy`. Region `us-east-1`; Terraform state is kept in the same S3 bucket under `tfstate/`.

| Resource | Terraform type | Settings |
|---|---|---|
| **Data bucket** | `aws_s3_bucket` (+ public access block, encryption) | One bucket for everything: `bronze/`, `silver/`, `gold/`, `serving/`, `rag/`, `models/`, `manifests/`, `logs/`, `backups/`, `tfstate/`. All public access blocked; server-side encryption (SSE-S3). |
| **Lifecycle rules** | `aws_s3_bucket_lifecycle_configuration` | `bronze/fannie_mae/zip/`: delete after 100 days (only the latest release's downloads are kept). `backups/`: delete after 30 days (each review keeps a timestamped copy of the SQLite file). |
| **Container registry** | `aws_ecr_repository` | `loansight-api` image, pushed by GitHub Actions on merge to `main`; keeps the last 10 images. |
| **Processing instance** | `aws_instance` | r6i.2xlarge (8 vCPU, 64 GiB), 200 GB gp3 disk, Docker Compose with Airflow and Spark. Stopped except during runs. No inbound ports. |
| **API instance** | `aws_instance` + `aws_eip` | t3.medium (2 vCPU, 4 GiB), 30 GB gp3 disk, Docker with Caddy and the API container. The API and MCP server used about 570 MB together on the prototype data, so 4 GiB leaves room for DuckDB. Always on, with a fixed public IP (Elastic IP) and a DNS name so Caddy can get an HTTPS certificate. |
| **Firewall rules** | `aws_security_group` | API instance: inbound 80 and 443 only. Processing instance: no inbound. Both: outbound HTTPS. No SSH: the team connects with AWS Systems Manager Session Manager. |
| **Processing role** | `aws_iam_role` + instance profile | Read and write the data bucket; stop its own instance (`ec2:StopInstances`, limited to that instance); Session Manager access. |
| **API role** | `aws_iam_role` + instance profile | Read `serving/`, `rag/` and `gold/` (except `gold/hmda_context/`, denied); read and write `backups/` (write after each review, read to restore on startup); pull the API image from ECR; Session Manager access. No access to `bronze/` or `silver/`. |
| **Weekly start** | `aws_scheduler_schedule` + `aws_iam_role` | Starts the processing instance every Monday at 06:00 UTC (`ec2:StartInstances` on that instance only). |
| **Cost alert** | `aws_budgets_budget` | Monthly budget with an email alert at 80% of the limit. |

Not in Terraform: the Streamlit Community Cloud app (set up in its web console, with the API's URL and key in Streamlit secrets), and the API keys for Fannie Mae, FFIEC and the LLM providers (set as environment variables on each instance, never in the Terraform files or the repository).

## Components

Each component in one line, with the section that designs it. The API endpoints and front-end pages are listed here in full.

1. **Data ingestion.** Airflow requests a signed link per acquisition quarter from the Fannie Mae API (OAuth client-credentials token, `x-public-access-token` header), downloads each zip to bronze, and records size and checksum; `hmda_annual` loads HMDA once a year. See [Pipeline orchestration](#pipeline-orchestration-airflow).
2. **Cleaning and preprocessing.** Spark detects the layout from the field count (`layouts.yaml`), types every field, turns blanks into NULL and `MMYYYY` into dates, and writes silver directly, keeping Fannie Mae's category codes (text labels come from `code_labels`). See [Section 5.4](05-4-data-processing.md#54-data-processing-and-transformation).
3. **Data-quality checks.** Written into the Spark jobs and run on every release; a failed check stops the run and the app keeps the last good release. See `reconcile_months`, `dq_silver` and `dq_gold` in [Pipeline orchestration](#pipeline-orchestration-airflow).
4. **Transformation.** Spark builds silver (partitioned by acquisition quarter) and the gold tables (partitioned by release, sorted by loan ID). See [Gold table design](05-4-data-processing.md#gold-table-design).
5. **Rules engine and model.** Payment-trouble flag and tier for every active loan; quarterly retrain, calibration and champion check; scores for loans with clean payment records. See [Labels, rules and the model](05-4-data-processing.md#labels-rules-and-the-model).
6. **Guidance search (RAG).** Passages from the Fannie Mae guides (92 today), embedded with fastembed and stored as `chunks.parquet` and `embeddings.npy` in `rag/{corpus_version}/`; no vector database. Agents reach it through the `search_guidance` MCP tool. See [Section 5.5](05-5-llm-integration.md#55-llm-integration-strategy).
7. **LLM workflows.** A LangGraph router sends each request to the Risk Explainer or the Portfolio Analyst, which read data only through the `loansight-data` MCP server. See [Section 5.5](05-5-llm-integration.md#55-llm-integration-strategy).
8. **Guardrails.** Question screening before the router, SQL validation before `run_sql`, Pydantic and grounding checks before any answer is returned. See [Section 5.6](05-6-guardrails.md#56-guardrails-and-fallbacks).
9. **Human review.** Each release, analysts approve or reject a queue of the 50 highest-ranked hidden-risk loans new to the list (`review_queue_size` in the config); a reason is required to reject. A review records the analyst's judgment and does not change the loan, its score or the list; rejection reasons are read before each retrain. The payment-trouble list needs no approval. Expensive queries need confirmation, and low-confidence answers are labeled.
10. **REST API.** Specified in OpenAPI 3.1 (Swagger): [`docs/api/openapi.yaml`](../api/openapi.yaml), browsable at **[loansight-api-docs.vercel.app](https://loansight-api-docs.vercel.app)**. It covers 13 endpoints with their parameters, request and response schemas, and error codes: loan lookup (`/loans/{loan_id}`), the two lists (`/watchlist`, `/watchlist/summary`, `/watchlist/movement`), the review queue and reviews (`/review-queue`, `/watchlist/{loan_id}/review`), the agents (`/explain`, `/ask`), portfolio and fairness summaries, releases, the model registry and `/health`. Every call except `/health` needs the `X-API-Key` header. Once the API runs, FastAPI serves the same contract as interactive Swagger UI at `/docs`, and a test checks that the generated `/openapi.json` matches this file.

11. **Front-end application (Streamlit).** Wireframes for every page are below the list.
    - **Find a loan:** a loan ID box in the top bar of every page that opens Loan detail for any loan, listed or not. The search boxes inside the list pages are labeled "Filter this list" so the two are not confused
    - **Release selector:** replay any release from March 2022 to June 2025 (outcomes known), September 2025 to March 2026 (outcomes so far), or June 2026 (live)
    - **Payment-trouble list:** counts by tier with change since the previous release; a movement table (tier at the previous release × tier now, off the list, defaulted, paid off); counts by state, acquisition year, channel, purpose or metro; clicking a count lists those loans (100 per page, CSV for all) with the rule that fired and, for past releases, a **What happened** column (defaulted, still paying, prepaid)
    - **Hidden-risk list:** the review queue of 50 loans, each with its probability and main drivers, and approve and reject actions (a reason is required to reject); the full watch list by group with loan search and CSV download; the same What happened column
    - **Loan detail:** score history, payment and forbearance history, reasons and the Risk Explainer's explanation; the review panel for loans in the review queue
    - **Portfolio dashboard:** default rates and score distributions by acquisition year, state and metro
    - **Fairness view:** flag rates and precision of both lists across states and HMDA metro groups, with the limits of metro-level data stated on the page
    - **Ask LoanSight:** chat with the Portfolio Analyst agent, showing the SQL and data behind each answer
    - **Releases and model:** every release with its outcome status, the model version that scored it and the champion-check result, plus the 14-release design check (model vs risk points per release)

    **Wireframes.** Layout and content, not visual design. Blue tags name the API endpoint behind each part; dashed boxes are other states of the same page; values in [brackets] are placeholders the pipeline fills in.

    <details><summary>Payment-trouble list</summary>

    ![Payment-trouble list wireframe](../wireframes/payment-trouble.png)

    </details>

    <details><summary>Hidden-risk list</summary>

    ![Hidden-risk list wireframe](../wireframes/hidden-risk.png)

    </details>

    <details><summary>Loan detail</summary>

    ![Loan detail wireframe](../wireframes/loan-detail.png)

    </details>

    <details><summary>Portfolio dashboard</summary>

    ![Portfolio dashboard wireframe](../wireframes/portfolio.png)

    </details>

    <details><summary>Fairness view</summary>

    ![Fairness view wireframe](../wireframes/fairness.png)

    </details>

    <details><summary>Ask LoanSight</summary>

    ![Ask LoanSight wireframe](../wireframes/ask-loansight.png)

    </details>

    <details><summary>Releases and model</summary>

    ![Releases and model wireframe](../wireframes/releases-and-model.png)

    </details>

---

← [5.2 Technology stack](05-2-technology-stack.md) · [Contents](README.md) · [5.4 Data processing and transformation](05-4-data-processing.md) →
