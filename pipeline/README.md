# LoanSight ingestion: Fannie Mae + HMDA through bronze, silver and gold

Airflow 3 and Spark 4 in Docker. Two DAGs watch the data sources, download new
data as soon as it is published, and write it through the lake's layers in S3.
A third, `daily_run` (D7, #19), is the controller: it triggers `fannie_release`
once a day, refreshes the guidance index (`rag_refresh`,
[docs/agents.md](../docs/agents.md#guidance-index-rag)), and stops the
processing instance when the day's work is done. A fourth, `fannie_backfill`,
runs the one-time backfill from a single trigger: silver, then every past
release month oldest first, then `risk_backfill`, then it stops the instance
([docs/operations.md](../docs/operations.md#backfill)). `risk_backfill`
replays the risk tasks over past releases, oldest first, and exports the
serving file once at the end; trigger it by hand for reruns
([operations.md](../docs/operations.md#steps-3-and-4-the-risk-tables-and-the-serving-file)).

| DAG | Source | Watches for | Default check |
|---|---|---|---|
| `fannie_release` | Fannie Mae Single-Family Loan Performance (API or drop folder) | a new quarterly release; then downloads every acquisition quarter, 2019Q1 → the newest, loads silver, builds the release's gold, runs the risk tasks and exports the serving file | daily, triggered by `daily_run` |
| `hmda_bronze` | CFPB HMDA Data Browser API | a revised dataset for 2019–2025 (`HMDA_YEARS`), a newly published year, or a year whose `hmda_context` is missing or stale; then bronze → `silver/hmda_clean` → `gold/hmda_context` (the proposal's `hmda_annual`; D6, #18) | every 60 min |

```
Fannie Mae API ──fresh signed link per try──► zips, 2 at a time ──► S3 bronze/fannie_mae/zip/{release}/{yyyyQq}.zip
                                                  └──► S3 manifests/{release}.json  (size, sha256, row count per quarter)
HMDA API ──per state CSV──► S3 bronze/hmda/csv/...
                                   └────────► Spark: CSV + column + year checks ──► S3 bronze/hmda/raw_parquet/...
                                                  └──► Spark: universe filters + typing ──► S3 silver/hmda_clean/...
                                                           └──► Spark: metro × year aggregates + bands ──► S3 gold/hmda_context/...
HMDA ──► S3 bronze/_manifests/hmda/<year>.json          (size, sha256, row counts, version)
     ──► S3 bronze/_manifests/hmda_context/<year>.json  (silver + gold check results, band cuts)
```

## Running in AWS (required for the project)

The pipeline runs on the processing instance that Terraform creates
([`infra/processing.tf`](../infra/processing.tf)). The instance has no copy of this
folder: it runs the pipeline image, which holds the code and `docker-compose.yaml`,
built by [`pipeline-image.yml`](../.github/workflows/pipeline-image.yml) on each merge
(`make pipeline-image` pushes an unmerged branch). How to start it, connect and switch
images: [Operations: Processing instance](../docs/operations.md#start-connect-and-stop).
The steps below are for running the same stack on your own PC, where
`docker-compose.override.yml` mounts the code over the image so edits apply without a
rebuild.

## Quick start (local PC)

1. **S3 bucket and credentials.** The data goes under `loansight/` in the course bucket
   `damg7245-codeofduty3` (`S3_BUCKET` and `S3_ROOT` in `.env.example`). Your IAM user needs
   to be in the group `loansight-developers` ([`infra/iam.tf`](../infra/iam.tf)), which can
   read, write and delete under `loansight/` (Spark deletes its temporary files).
2. **Config.** `cp .env.example .env` and fill in the AWS keys, `S3_BUCKET`, and the
   Fannie Mae API values (see below). On Linux also set `AIRFLOW_UID=$(id -u)`.
3. **Start.** `docker compose up -d --build`. The first build takes several minutes
   (Java, PySpark, and the hadoop-aws jars). Give Docker at least 8 GB of RAM.
4. **Open** Airflow at http://localhost:8080 (no login in this dev setup) and
   Spark at http://localhost:8081. Both DAGs start unpaused and begin watching.

To force a check now: trigger the DAG from the UI. To reload a quarter or year,
delete its manifest (`bronze/_manifests/fannie_mae/2019Q1.json`) and the
watcher picks it up on the next check.

## How "as soon as new data is available" works

Each source is checked daily. `hmda_bronze`'s first task is a **sensor in
reschedule mode**: it checks the source every N minutes and frees its worker
slot between checks. `fannie_release` is triggered once a day by `daily_run`;
its `detect_release` checks once and ends the run when nothing is new. Both
compare what the source offers now with the **manifests in S3**:

* **Fannie Mae** rewrites every quarterly file at each quarterly release (new
  performance months are added), so each listed file has a version (the API's
  last-modified/etag field, or file time+size in drop-folder mode). When a target
  quarter's version is not in its manifest, it is loaded again under
  `release=<version>/`, so older releases stay in S3 too.
* **HMDA** has no "last updated" field, so each year gets a fingerprint: a hash of
  the nationwide aggregation counts and sums for our filters. If the CFPB
  republishes a year, the fingerprint changes and the year loads as a new
  `version=`. New years are found with the `filers` endpoint, which only returns
  institutions once a year is published. A year also counts as to-do when its
  `hmda_context` manifest is missing, stale or not ok — then only the silver and
  gold steps re-run, without re-downloading the bronze (D6, #18).

After a successful load, the DAG triggers itself so it goes straight back to
watching. If nothing changes all day, the sensor ends as *skipped* (not failed)
and the next daily run continues.

## Fannie Mae access: API mode or drop folder

**API mode** (set `FANNIE_API_BASE`): the DAG gets an OAuth token (client
credentials), lists the quarterly zips, and requests a **signed link right before
each download**, because the links expire in about an hour. The endpoint paths
are settings, not code: copy them from your Fannie Mae Developer Portal app, or
from what notebook 01 already calls:

| Setting | What it is |
|---|---|
| `FANNIE_TOKEN_URL`, `FANNIE_CLIENT_ID`, `FANNIE_CLIENT_SECRET`, `FANNIE_TOKEN_SCOPE` | OAuth client-credentials token request |
| `FANNIE_API_BASE` | API base URL |
| `FANNIE_LIST_PATH` | endpoint that lists the quarterly files |
| `FANNIE_FILE_URL_PATH` | endpoint that returns a signed link; `{file}` is replaced by e.g. `2019Q1.zip` |
| `FANNIE_EXTRA_HEADERS` | optional JSON of extra headers (e.g. an API key) |

The response parser is flexible: it finds the list of file records anywhere in
the JSON and reads common field names (`fileName`/`name`, `lastModified`/`etag`,
`size`, `url`/`signedUrl`/`downloadUrl`). If your API uses other names, add them
to the `*_KEYS` tuples at the top of `src/loansight/fannie_api.py`.

**Drop-folder mode** (leave `FANNIE_API_BASE` empty): copy quarterly zips (e.g.
from Data Dynamics) into `./data/shared/drop/fannie_mae/`. The watcher picks each
file up a minute after it stops changing. This also works for testing the
whole pipeline without API credentials.

## S3 layout (bronze and silver)

```
s3://<bucket>/
  bronze/
    fannie_mae/zip/<release>/2019Q1.zip                  exactly as downloaded
    hmda/csv/year=2019/version=<v>/state=MA.csv          exactly as downloaded
    hmda/raw_parquet/year=2019/version=<v>/state_code=MA/*.parquet
    _manifests/hmda/2019.json  (+ history/2019/<version>.json)
    _manifests/hmda_context/2019.json  (+ history/)      silver + gold check results per year
    _manifests/serving/2026-06.json  (+ history/)        export_serving's record of each serving file
  silver/
    fannie_origination/acq_quarter=2019Q1/*.parquet      typed, one row per loan
    fannie_performance/acq_quarter=2019Q1/*.parquet      typed, one row per loan-month
    _state/fannie_mae/2019Q1.json                        per-month row counts + fingerprints
    hmda_clean/hmda_year=2019/*.parquet                  typed conventional purchase/refi applications
  gold/
    loan_snapshots/release=2026-06/*.parquet             one row per eligible loan at the release
    loan_outcomes/release=2026-03/*.parquet              its 12-month outcome, refreshed each release
    hmda_context/hmda_year=2019/*.parquet                metro × year counts, shares and bands
    loan_flags/release=.../  loan_scores/  watchlist/    the risk tables, one parquet file per
    list_movement/  fairness_report/                     release partition (docs/data.md)
    model_registry/<version>.parquet                     one row per retrain
    design_check/design_check.parquet                    one-off upload (R4), not written by a DAG;
                                                         copied into the serving file (U2, schema 5)
  models/<version>/model.json                            each retrain's fitted model
  serving/<release>/loansight.duckdb                     the serving file (docs/data.md, Serving file)
  serving/{release}/pointer.json                         that build's pointer (promote_serving copies it)
  serving/staging.json                                   pointer staging's API reads: the newest build
  serving/production.json                                pointer production's API reads: the promoted release
  manifests/<release>.json                               per quarter: file, size, SHA-256,
  manifests/latest.json                                  row count, silver check results
```

Bronze keeps raw values only; silver is typed and sorted by loan ID, and
category fields keep Fannie Mae's codes. The field positions and types come
from `spark_jobs/layouts.yaml` — no code hard-codes 114 fields. Downstream DAGs
can use the Airflow Assets `s3://<bucket>/bronze/*` and
`s3://<bucket>/silver/fannie_performance` as triggers.

**Checks (proposal 5.3):** `gate_layout` fails a quarter whose field count
matches no known layout, before anything is loaded; inside the Spark job,
`reconcile_months` compares every past month against silver (row counts and
order-independent fingerprints) and appends only the new months — a correction
under 1% of past rows rewrites the quarter, anything bigger, a missing past
month, or an active loan vanishing without a zero-balance code stops the run —
and `dq_silver` checks the written output (row count matches the file, one row
per loan-month, nulls under their limits, values in range). Silver is written
to a temporary path and moved into place only after the checks pass.

**Gold (proposal 5.4):** `spark_jobs/gold_fannie_mae.py` builds release t's
`loan_snapshots` and refreshes `loan_outcomes` for the four releases before t.
Triggering `fannie_release` with the `release` param set to a quarter-end
month (e.g. `{"release": "2026-06"}`) runs only this build — that is how the
backfill replays history, one release per run. `fannie_backfill` triggers
those runs oldest first from one trigger and stops the instance at the end
(docs/operations.md, Backfill). The label and feature definitions live in
`../common/loansight_common/` — docker-compose mounts `../common` at
`/opt/airflow/common` so the job can import them — and `dq_gold` recomputes a
sample of written loans with those functions, reading only months up to t, so
a run that passes has proven the point-in-time rule and that the Spark mirror
matches the shared definition. Tables and columns: `../docs/data.md`. Tasks
retry 3 times with exponential backoff (the Spark job once), and failures are
logged by `on_failure_alert` in `src/loansight/airflow_common.py` (add Slack or
email there).

**Risk and serving (D7):** after `record_gold_auto`, the detect path runs the
risk tasks — `rules_and_tiers`, `retrain_model`, `score_trouble_loans`,
`build_watchlist`, `fairness_report` — and `export_serving`. They are plain
Python (`src/loansight/risk_tasks.py`), not Spark: DuckDB reads the gold and
silver parquet straight from S3 and calls the functions in
`../risk/loansight_risk` (mounted at `/opt/airflow/risk`). `export_serving`
writes `serving/<release>/loansight.duckdb`, checks it against
`SERVING_TABLES`, then writes `serving/{release}/pointer.json` and `serving/staging.json` last. Then it calls staging's API `POST /serving/reload` (`src/loansight/api_reload.py`) when `API_RELOAD_URL` is set, so the new file is live on staging at once; with the URL unset the call is skipped. Production changes only when `promote_serving` (`dags/promote_serving.py`, `src/loansight/serving_promote.py`) copies a release's pointer to `serving/production.json` and calls `API_RELOAD_PRODUCTION_URL`. `dags/risk_backfill.py`
replays the same steps over past releases, oldest first
([operations.md](../docs/operations.md#steps-3-and-4-the-risk-tables-and-the-serving-file)).

## Project layout

```
docker-compose.yaml      Postgres, Airflow (api-server, scheduler, dag-processor), Spark master + worker
docker/Dockerfile        one image for Airflow and Spark (same Python and PySpark everywhere)
dags/                    daily_run.py, fannie_release.py, hmda_bronze.py, risk_backfill.py
src/loansight/           config, API clients, S3 + manifest helpers
spark_jobs/              silver_fannie_mae.py, gold_fannie_mae.py, bronze_hmda.py, silver_hmda.py, gold_hmda.py, layouts.yaml, common.py
tests/                   unit tests + end-to-end test with mocked S3/APIs
```

Spark runs in client mode: the driver runs in the scheduler container and the
executors run on `spark-worker`. Both mount `./data/shared` at `/opt/shared`, which
is where files are unzipped before Spark reads them.

## Tests (no Docker needed)

```bash
pip install "apache-airflow==3.1.7" apache-airflow-providers-apache-spark pyspark boto3 moto responses pytest \
  --constraint https://raw.githubusercontent.com/apache/airflow/constraints-3.1.7/constraints-3.11.txt
PYTHONPATH=src:spark_jobs pytest -q tests/test_units.py tests/test_fannie_release.py tests/test_silver_fannie.py tests/test_gold_fannie.py
PYTHONPATH=src python tests/e2e_local.py     # runs both DAGs against mocked S3 + APIs, Spark in local mode
```

## Sizing notes

A full quarterly Fannie Mae file can be up to ~87M rows and ~26 GB once
unzipped (see `docs/operations.md`), so at most 2 quarters are downloaded or
processed at a time (`max_active_tis_per_dag=2`), the Spark job deletes its
extracted files when it finishes, and `cleanup_local` removes the zips at the
end of the run. Keep about 60 GB free for `./data/shared`. HMDA downloads run
4 at a time to be polite to the CFPB API.
