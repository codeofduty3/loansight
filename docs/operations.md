# Operations

**Owner:** Dany, Julio · **Written in issues:** D5, D7, I1–I3 · **Status:** stub, filled in as the work lands

How to run LoanSight: deploys, a new release, the backfill, rollback, secrets and costs.

> Design reference: [proposal 05-3-architecture](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-3-architecture.md) (frozen at the `proposal-submission` tag). Write this page as built: describe what the code does, and say where and why it differs from the proposal.

## Environments

_TODO_

## Deploy

_TODO_

## Rollback

_TODO_

## Secrets

_TODO_

## A new Fannie Mae release

_TODO_

## Backfill

_TODO_

## Rerunning a failed task

_TODO_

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

_TODO_

## Costs

_TODO_

