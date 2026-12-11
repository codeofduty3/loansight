# Operations

**Owner:** Dany, Julio · **Written in issues:** D5, D7, I1–I3 · **Status:** Backfill as built (D5); the rest filled in as the work lands

How to run LoanSight: deploys, a new release, the backfill, rollback, secrets and costs.

> Design reference: [proposal 05-3-architecture](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-3-architecture.md) (frozen at the `proposal-submission` tag). Write this page as built: describe what the code does, and say where and why it differs from the proposal.

## Environments

_TODO (I3, #40): Where each environment runs and what deploys it. Replace the example row with real rows. Format: [Writing a docs section](README.md#writing-a-docs-section)._

| Environment | URLs | Deploys from | Runs on |
|---|---|---|---|
| _[Staging]_ | _[the `loansight-staging` app, the staging API]_ | _[Merge to `staging`]_ | _[Staging API instance]_ |

## Deploy

_TODO (I3, #40): How a change reaches each environment. Put each command in its own `bash` block below the table. Replace the example row with real rows. Format: [Writing a docs section](README.md#writing-a-docs-section)._

| Step | What to do | Check |
|---|---|---|
| _[1]_ | _[Merge the PR into `staging`]_ | _[The `Deploy` workflow run is green]_ |

## Rollback

_TODO (I3, #40): How to go back to the previous version. Replace the example row with real rows. Format: [Writing a docs section](README.md#writing-a-docs-section)._

| Step | What to do | Check |
|---|---|---|
| _[1]_ | _[Redeploy the previous image SHA]_ | _[`/health` reports the old SHA]_ |

## Secrets

_TODO (I3, #40): Every secret, who uses it and where it's set. Replace the example row with real rows. Format: [Writing a docs section](README.md#writing-a-docs-section)._

| Secret | Used by | Where it's set | How to rotate |
|---|---|---|---|
| _[`VERCEL_API_DOCS_TOKEN`]_ | _[`deploy.yml`, API spec job]_ | _[GitHub repository secret]_ | _[New Vercel token, then `gh secret set`]_ |

## A new Fannie Mae release

_TODO (D7, #19): What happens when a new release is published, and how to check it. Replace the example row with real rows. Format: [Writing a docs section](README.md#writing-a-docs-section)._

| Step | What happens | Trigger or command | Check |
|---|---|---|---|
| _[1]_ | _[Ingestion downloads the new quarter]_ | _[`fannie_release` (polls for new releases)]_ | _[Manifest written for the release]_ |

## Backfill

One-time load of the full history (proposal 5.3, "Backfill"). The Fannie Mae
API only offers the latest release, so step 1 is a normal
[`fannie_release`](../pipeline/dags/fannie_release.py) run: it downloads all
30 quarterly zips of the live release and loads silver. Step 2 triggers the
same DAG once per historical quarter-end with the `release` param set, which
branches past detect/download/silver and builds only that release's gold
tables, oldest first so each run finds the outcome windows it refreshes.
Durations are from the first backfill (release r-2026Q2, run Dec 10–11 2026
on the dev stack: Docker on WSL2, 12 GB RAM, MinIO standing in for S3).

| Step | Command | Duration | Check |
|---|---|---|---|
| 1 | Delete `manifests/latest.json` so detect sees the release as new, then `airflow dags trigger fannie_release` | ~45 min of downloads, then 10–57 min per quarter's silver load, two at a time (~6.5 h for 30 quarters) | `manifests/r-2026Q2.json`: every quarter `status: ok`; perf rows summed to 752,361,905 = the bronze count |
| 2 | For each quarter-end `t` from `2019-03` to the silver state's `last_month`: `airflow dags trigger fannie_release -r gold-<t> -c '{"release": "<t>"}'`, waiting for each run to succeed before the next | 2 min (2019-03) to 9 min (2026-06), growing with history; 3.5 h for 30 releases | `_gold_<t>.json` `status: ok`; `gold/loan_snapshots/release=<t>/` exists (2026-06: 11,682,161 rows) |

Lessons from the first backfill, for whoever runs the next one:

- The two largest quarters (2021Q1, 2021Q2, the refinance peak) were
  OOM-killed whenever their silver jobs ran concurrently on 12 GB; cleared
  and re-run one at a time they passed (57 and 50 min). Not expected on the
  EC2 processing instance (64 GB).
- When silver tasks fail for good, `cleanup_local` (trigger rule `all_done`)
  deletes every downloaded zip, including quarters that never loaded.
  Recovery is to clear those quarters' `download_zip`, `gate_layout` and
  `spark_to_silver` task instances in the same run: only they re-run, and
  each download gets a fresh signed link.
- Trigger with an explicit run id (`-r`): the id printed by
  `airflow dags trigger` wraps across lines in the table output, so parsing
  it back out of the text is unreliable.
- The newest two quarters carry mostly-null borrower credit scores (Fannie
  Mae's disclosure lag); `dq_silver` knows this and only enforces the
  credit-score null limit from two quarters after acquisition
  ([Data-quality checks](data.md#data-quality-checks)).

Where it differs from the proposal:

| Proposal | As built | Why |
|---|---|---|
| Backfill steps 2–4 build gold, risk scores and the serving export per release | The `release` param runs only `build_gold`; risk and export are D7 (#19) | The risk tasks and `export_serving` did not exist yet when the backfill ran; D7 wires them behind the same param |

## Rerunning a failed task

_TODO (D7, #19): Which tasks are safe to rerun, and how. Replace the example row with real rows. Format: [Writing a docs section](README.md#writing-a-docs-section)._

| Task | Safe to rerun? | How | Check |
|---|---|---|---|
| _[`export_serving`]_ | _[Yes, it rewrites the file]_ | _[Clear the task in Airflow]_ | _[New `serving/current.json`]_ |

## Processing instance

**Measured on a full release download (D2, Dec 8 2026; the `fannie_release` DAG against
the live API, MinIO standing in for S3 on a local machine):**

- Release `r-2026Q2`: 30 acquisition quarters (2019Q1 → 2026Q2), **16.7 GB of zips**,
  **752,361,905 rows**, downloaded in **11m56s** with two quarters at a time.
- Largest quarters (the 2020–2021 refi boom): 2020Q4 = 1.9 GB zip / **25.8 GB unzipped** /
  86.8M rows; 2021Q1 = 1.8 GB / 23.9 GB / 80.1M rows. Quarters shrink steadily after 2022
  (2026Q2 is 17 MB / 0.6M rows).
- **Differs from the proposal:** an unzipped quarter is up to ~26 GB, not ~8.5 GiB. With two
  quarters processing at once that is ~50 GB of raw text on disk at peak, plus Spark
  temporary files, so the per-quarter cleanup task is load-bearing for the 200 GB disk.
- The live API's quarter endpoints expose no version field, so a release is identified by
  the newest acquisition quarter it offers (label `r-{yyyyQq}`); a new release is detected
  when a new quarter appears.
- r6i.2xlarge with 200 GB gp3 stands, with the margin above. Spark memory, the serving-file
  size (5 GB limit) and loan lookup time are measured when D3/D4/D7 build those steps;
  the numbers land here and in issue #14.

## Backups and restore

_TODO (P2, #34): What is backed up, when, and how to restore it. Replace the example row with real rows. Format: [Writing a docs section](README.md#writing-a-docs-section)._

| What | When copied | Where | How to restore |
|---|---|---|---|
| _[Reviews SQLite file]_ | _[After each review and nightly]_ | _[`s3://…/backups/reviews/`]_ | _[Restored on API startup]_ |

## Costs

_TODO (Z1, #43): A short summary of what LoanSight costs to run; details in [cost-report.md](cost-report.md). Replace the example row with real rows. Format: [Writing a docs section](README.md#writing-a-docs-section)._

| Item | Cost ($) | Period | Source |
|---|---|---|---|
| _[AWS total]_ | _[58.40]_ | _[2026-12-01 to 2026-12-14]_ | _[Cost Explorer]_ |

