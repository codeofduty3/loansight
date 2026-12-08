# LoanSight ingestion: Fannie Mae + HMDA to S3 bronze

Airflow 3 and Spark 4 in Docker. Two DAGs watch the data sources, download new
data as soon as it is published, and write the bronze layer to S3:

| DAG | Source | Watches for | Default check |
|---|---|---|---|
| `fannie_release` | Fannie Mae Single-Family Loan Performance (API or drop folder) | a new quarterly release; then downloads every acquisition quarter, 2019Q1 → the newest | daily |
| `hmda_bronze` | CFPB HMDA Data Browser API | a revised dataset for 2019–2021, or a newly published year | every 60 min |

```
Fannie Mae API ──fresh signed link per try──► zips, 2 at a time ──► S3 bronze/fannie_mae/zip/{release}/{yyyyQq}.zip
                                                  └──► S3 manifests/{release}.json  (size, sha256, row count per quarter)
HMDA API ──per state CSV──► S3 bronze/hmda/csv/...
                                   └────────► Spark: CSV + column + year checks ──► S3 bronze/hmda/raw_parquet/...
HMDA ──► S3 bronze/_manifests/hmda/<year>.json  (size, sha256, row counts, version)
```

## Running in AWS (required for the project)

The raw-file ETL runs in the cloud on one EC2 server: see **`deploy/ec2/README.md`**
for the step-by-step setup (S3 bucket, IAM role, server, VS Code Remote-SSH). On
EC2 the server's IAM role gives S3 access, so leave the AWS keys in `.env` empty.
The steps below are for running the same stack on your own PC.

## Quick start (local PC)

1. **S3 bucket and credentials.** Create a bucket (`aws s3 mb s3://loansight-team10-data`)
   and an IAM user/role with `s3:ListBucket` on the bucket and `s3:GetObject`,
   `s3:PutObject`, `s3:DeleteObject` on `bucket/*` (Spark deletes its temporary files).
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

Each DAG runs daily. Its first task is a **sensor in reschedule mode**: it checks
the source every N minutes and frees its worker slot between checks. It compares
what the source offers now with the **manifests in S3**:

* **Fannie Mae** rewrites every quarterly file at each quarterly release (new
  performance months are added), so each listed file has a version (the API's
  last-modified/etag field, or file time+size in drop-folder mode). When a target
  quarter's version is not in its manifest, it is loaded again under
  `release=<version>/`, so older releases stay in S3 too.
* **HMDA** has no "last updated" field, so each year gets a fingerprint: a hash of
  the nationwide aggregation counts and sums for our filters. If the CFPB
  republishes a year, the fingerprint changes and the year loads as a new
  `version=`. New years are found with the `filers` endpoint, which only returns
  institutions once a year is published.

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

## S3 layout (bronze)

```
s3://<bucket>/bronze/
  fannie_mae/zip/release=<release>/2019Q1.zip                       exactly as downloaded
  fannie_mae/raw_parquet/release=<release>/quarter=2019Q1/*.parquet  field_001..field_114 as strings
  hmda/csv/year=2019/version=<v>/state=MA.csv                       exactly as downloaded
  hmda/raw_parquet/year=2019/version=<v>/state_code=MA/*.parquet    all columns as strings
  _manifests/fannie_mae/2019Q1.json  (+ history/2019Q1/<release>.json)
  _manifests/hmda/2019.json          (+ history/2019/<version>.json)
```

Bronze keeps raw values only. Naming the 114 fields, typing, NULL handling, the
origination/performance split, and the 20% sample all belong to the silver step,
which can read `raw_parquet` and use the Airflow Assets
`s3://<bucket>/bronze/fannie_mae` and `s3://<bucket>/bronze/hmda` as triggers.

**Checks in this layer:** a layout gate that fails a quarter if any row has a
field count other than 114 (nothing is written); a row-count match between the
rows read and the Parquet written; checksum and size of every raw file; HMDA
CSV parsing in FAILFAST mode, required columns, and `activity_year` matching the
requested year. Tasks retry 3 times with exponential backoff, and failures are
logged by `on_failure_alert` in `src/loansight/airflow_common.py` (add Slack or
email there).

## Project layout

```
docker-compose.yaml      Postgres, Airflow (api-server, scheduler, dag-processor), Spark master + worker
docker/Dockerfile        one image for Airflow and Spark (same Python and PySpark everywhere)
dags/                    fannie_release.py, hmda_bronze.py
src/loansight/           config, API clients, S3 + manifest helpers
spark_jobs/              bronze_fannie_mae.py, bronze_hmda.py, common.py (S3 settings)
tests/                   unit tests + end-to-end test with mocked S3/APIs
```

Spark runs in client mode: the driver runs in the scheduler container and the
executors run on `spark-worker`. Both mount `./data/shared` at `/opt/shared`, which
is where files are unzipped before Spark reads them.

## Tests (no Docker needed)

```bash
pip install "apache-airflow==3.1.7" apache-airflow-providers-apache-spark pyspark boto3 moto responses pytest \
  --constraint https://raw.githubusercontent.com/apache/airflow/constraints-3.1.7/constraints-3.11.txt
PYTHONPATH=src:spark_jobs pytest -q tests/test_units.py tests/test_fannie_release.py
PYTHONPATH=src python tests/e2e_local.py     # runs both DAGs against mocked S3 + APIs, Spark in local mode
```

## Sizing notes

A full quarterly Fannie Mae file is about 28M rows and several GB once unzipped,
so at most 2 quarters are processed at a time (`max_active_tis_per_dag=2`), and
local files are deleted once the manifest is written. Keep about 25 GB free
for `./data/shared`. HMDA downloads run 4 at a time to be polite to the CFPB API.
