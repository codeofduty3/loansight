# Backfill on the processing instance: run report

**Owner:** Dany · **Run:** Dec 13 2026 · **Status:** final for this run; the disk reading after gold is still to be taken at the next start. Follow-up gold measurements on Dec 14 2026 are in [Gold after the D7 changes](#gold-after-the-d7-changes-dec-14-2026)

The full backfill of release r-2026Q2 ran on the processing instance (r6i.2xlarge, 8 vCPU, 64 GB) on Dec 13 2026, 01:11 to 16:06 UTC, and every check passed. The silver load took 32% less time than on the dev stack (4 h 27 min against about 6.5 h); gold took 62% longer (5 h 41 min against 3.5 h). The steps of the backfill are in [Operations: Backfill](operations.md#backfill).

## Summary

- **Step 1 (download and silver):** 4 h 48 min. All 30 quarters `status: ok`, 752,361,905 performance rows, equal to the bronze count.
- **Step 2 (gold, 30 releases):** 5 h 41 min, against 3.5 h on dev. Every release `status: ok`, 0 duplicate loan ids, 0 mismatches in the 200-loan check; 2026-06 has 11,682,161 snapshot rows, the same as the dev run.
- **Why gold was slower:** each late gold build read about 11.5 GB from S3, twice the size of the whole silver performance table. On dev the same reads hit MinIO on a local disk. The instance's disk was nearly idle and 5 of its 8 vCPUs went unused.
- **Cost:** about 15.2 instance-hours, roughly $7.70 at list price, of which about 4.7 h (about $2.40) was idle between and after the steps.
- **Disk:** after silver it was back to 14 GB of 145 GB. Gold writes its tables to S3, not to the disk, so it should still be about 14 GB; this needs a check at the next start.

## Phases and timings

The run had four phases on Dec 13 2026, all times UTC. Dev figures are from the first backfill on the dev stack (Dec 10–11 2026, Docker on WSL2, 12 GB RAM, MinIO standing in for S3), as recorded in [Operations: Backfill](operations.md#backfill).

| Phase | Instance (UTC) | Instance wall time | Dev wall time | Per task, instance | Per task, dev |
|---|---|---|---|---|---|
| Download 30 zips | 01:12–01:32 | 20 min, including a 7 min stop and restart | about 45 min | 0.1–2.3 min | not recorded |
| Silver load, 30 quarters, two at a time | 01:33–05:59 | 4 h 27 min | about 6.5 h | 0.8 min (2026Q2) to 57.1 min (2020Q4) | 10–57 min |
| Idle: step 1 done, step 2 not started | 05:59–10:25 | 4 h 26 min | — | — | — |
| Gold, 30 releases, one at a time | 10:25–16:06 | 5 h 41 min | 3.5 h | 2.0 min (2019-03) to 14.9 min (2025-12) | 2 min (2019-03) to 9 min (2026-06) |
| Idle until stopped | 16:06–16:24 | 18 min | — | — | — |

- The three largest silver quarters were 2020Q4 (57.1 min), 2021Q1 (52.4 min) and 2021Q2 (47.4 min), each running beside another quarter. On dev, 2021Q1 and 2021Q2 were OOM-killed when paired and took 57 and 50 min run alone.
- Silver tasks added up to 532 min of work in 4 h 27 min of wall time; gold builds added up to 325 min, and the other 16 min of gold wall time went to Airflow and Spark start-up between runs (about 30 s a run).
- The daily run due at 05:00 UTC waited for step 1, started at 05:59, found no new release and finished in 20 s.

## Gold build time by release

Build time rose steadily through 2022, while snapshot rows grew from 0.34 M to 10.5 M, then levelled at 14–15 min as rows grew only to 11.7 M by 2026-06. Dev recorded only its first build (2 min for 2019-03) and its last (9 min for 2026-06).

| Year | -03 | -06 | -09 | -12 |
|---|---|---|---|---|
| 2019 | 2.0 | 3.0 | 3.7 | 4.4 |
| 2020 | 5.3 | 5.9 | 6.8 | 7.9 |
| 2021 | 8.6 | 9.4 | 9.9 | 10.9 |
| 2022 | 11.4 | 11.9 | 12.4 | 12.6 |
| 2023 | 13.1 | 13.7 | 13.5 | 13.7 |
| 2024 | 14.0 | 14.2 | 14.5 | 14.4 |
| 2025 | 14.3 | 14.7 | 14.6 | 14.9 |
| 2026 | 14.8 | 14.8 | | |

Minutes per `build_gold` task on the instance, by release month.

## Why gold was slower than on the dev stack

Gold is slower on the instance because every build reads silver from S3 several times over, and S3 serves those reads far more slowly than MinIO on a local disk. The instance's disk, memory and most of its CPUs sat idle meanwhile.

1. **The gap grows with the data read.** The first build, 2019-03, took 2.0 min on both machines. By 2026-06 the instance took 14.8 min against 9 min on dev, 1.6 times as long. A fixed overhead would add the same time to every build; this gap tracks the amount of history each build reads.
2. **Each build reads about twice the silver table.** In the four builds 2025-09 to 2026-06 the instance took in 46.6 GB from the network, about 11.5 GB a build. The whole silver performance table is 5.45 GB in S3, and a build writes only about 0.7 GB back. On dev these reads go to MinIO on the same machine.
3. **Why it reads so much.** Silver performance is partitioned by acquisition quarter and sorted by loan id. A gold build ([`gold_fannie_mae.py`](../pipeline/spark_jobs/gold_fannie_mae.py)) filters by month (its 36-month window up to t) and by lists of loan ids (the outcome refresh of the four earlier releases, and the 200-loan check). Neither filter lets Spark skip files, so each of these passes reads every quarter's files.
4. **The reads are slow, not large.** Network intake averaged 14 MB/s during gold and peaked at 32 MB/s, a small fraction of what the instance and S3 can carry. That pattern points to many small read requests, each waiting on S3's latency; the pipeline sets no S3A read options for Parquet ([`common.py`](../pipeline/spark_jobs/common.py)). This last point is inferred from the metrics, not measured request by request.
5. **Not the disk.** During gold the disk averaged 8 MB/s and 37 operations a second, against gp3's baseline of 125 MiB/s and 3,000; AWS never flagged the volume or the instance as throttled.
6. **Not the CPU limit of the machine.** CPU averaged 25% and peaked at 43% of 8 vCPUs during gold. The gold job gets one executor with 3 cores (`SPARK_CORES_MAX=3`), so at most about 3 vCPUs work and 5 stay idle. The average sitting well below that peak is time spent waiting on S3.

Two things are unknown: the dev machine's CPU model and the exact `SPARK_*` settings of the dev run. If it used the template's defaults (2 cores, 3 GB executor), dev was faster with fewer cores, which fits the S3 explanation. A faster desktop core could account for part of the gap.

## Why silver was faster

Silver was faster because it reads zips from the local disk, not from S3, and the instance had the memory to run the largest quarters side by side.

- **No failures to redo.** On dev, 2021Q1 and 2021Q2 were OOM-killed whenever they ran together on 12 GB and had to be cleared and re-run one at a time. On the instance (64 GB, 20 GB executor) every quarter passed first time.
- **More cores per job.** Each silver job got 3 cores on the instance; two jobs used about 6 of 8 vCPUs, and CPU averaged 74% over the whole silver phase. Silver was limited by CPU, which the instance had more of.
- **Local reads.** Silver unzips and parses files from the instance's own disk, so S3 latency never enters. The disk moved 227 GB in and 272 GB out during silver, and its busiest 5 minutes averaged 113 MB/s, under gp3's 125 MiB/s baseline.

## Resource use by phase

Only silver used most of the machine; gold used about a quarter of it. Averages are over 5-minute CloudWatch periods; CPU is the share of all 8 vCPUs.

| Phase | CPU, average | CPU, busiest 5 min | Network in, average | Disk throughput, average | Disk operations a second, average |
|---|---|---|---|---|---|
| Download | 34% | 65% | 48 MB/s | 46 MB/s | 260 |
| Silver | 74% | 99% | 0.2 MB/s | 32 MB/s | 187 |
| Idle | 1% | 2% | 0 MB/s | 0.1 MB/s | 4 |
| Gold 2019–2020 | 20% | 43% | 10 MB/s | 5 MB/s | 35 |
| Gold 2021–2022 | 24% | 44% | 15 MB/s | 7 MB/s | 32 |
| Gold 2023–2024 | 26% | 43% | 14 MB/s | 8 MB/s | 36 |
| Gold 2025–2026 | 27% | 43% | 13 MB/s | 8 MB/s | 37 |

The disk never reached its limits: the volume and the instance were never flagged for exceeding throughput, and the instance's EBS byte balance never fell below 99%.

## Disk and storage after the run

The instance disk should hold about 14 GB of its 145 GB: the operating system, Docker images, Airflow's Postgres and logs. The gold tables are in S3, not on the disk.

- **Measured:** 71 GB used (49%) at 04:25 UTC, during silver; 14 GB used (10%) at 10:23 UTC, after `cleanup_local` deleted the zips and before gold started.
- **Expected now, not yet measured:** gold writes its tables straight to S3. On the disk it leaves only one small `_gold_<t>.json` metrics file per release, in `/opt/loansight/pipeline/data/shared/staging/fannie_mae/`. Spark deletes each job's temporary files when the job ends; its worker logged `cleanupLocalDirs = true` after every gold build. Check with `df -h /` at the next start.
- The CloudWatch metric `VolumeConsumedBytes` reads 159 GB, more than the disk's size. It counts blocks ever written, not space in use, so it says nothing about free space.

What the run left in S3, under `loansight/` in the bucket:

| Prefix | Objects | Size |
|---|---|---|
| `bronze/` | 1,260 | 57.5 GB |
| `silver/fannie_performance/` | 550 | 5.45 GB |
| `silver/fannie_origination/` | — | 0.29 GB |
| `gold/loan_snapshots/` (30 releases) | 499 | 6.11 GB |
| `gold/loan_outcomes/` | 142 | 1.31 GB |
| `silver/_tmp/`, `gold/_tmp/` | 1 each | 0 bytes (empty folder markers) |

## Cost of the run

The run cost roughly $7.70 in instance time, and about $2.40 of that bought nothing. Figures use the r6i.2xlarge on-demand list price in us-east-1, about $0.504 an hour; check the bill for the exact amount.

| Item | Hours | Approximate cost |
|---|---|---|
| Instance, working (01:11–05:59 and 10:25–16:06) | 10.5 | $5.30 |
| Instance, idle (05:59–10:25 and 16:06–16:24) | 4.7 | $2.40 |
| Total instance time | 15.2 | $7.70 |

Ongoing costs not tied to running time: the 150 GB gp3 disk at about $12 a month, and about 71 GB in S3 at about $1.60 a month.

## Gold after the D7 changes (Dec 14 2026)

Release 2026-06 built again on the same instance with `fannie_release` param runs, to test recommendations 1 and 3. Each run is a single build, the first after boot; S3A read settings at their default.

| Run | Code | Cores | `build_gold` | Filling the cache | S3 read (NetworkIn) | CPU (of 8 vCPUs) | dq |
|---|---|---|---|---|---|---|---|
| Dec 13 backfill | No cache: each pass reads silver | 3 (`SPARK_CORES_MAX`) | 14.8 min | — | ~11.5 GB | 27% | 0 mismatches |
| `measure-default-2026-06` | Cache of every silver column, every month up to t (#100) | 6 (`SPARK_GOLD_CORES_MAX`) | 19.0 min | 9.0 min, while the snapshot's branches scanned it at once | ~7.3 GB | 72–75% | 0 mismatches |
| `measure-narrow-2026-06` | Cache of the 11 columns gold reads, months 2023-06 to 2026-06 (421,311,061 rows), filled by one `count` first | 6 | **12.3 min** | 3.9 min; 4.27 GB, all in memory, nothing spilled | ~6.0 GB | 59–74% | 0 mismatches; 11,682,161 snapshot rows, as on Dec 13 |

- **Why the first cache was slower.** It held every column and every month, so Spark decoded and stored about the whole 5.45 GB table, and two stages of the snapshot filled it at the same time before any of it was cached. With 6 cores busy for the whole fill, CPU, not S3, set the pace.
- **Where the narrow run's time goes:** 3.9 min filling the cache, about 4.2 min building and writing the snapshot (a sort by loan id; its shuffle wrote about 6 GB to the local disk in both runs), about 0.6 min per outcome refresh, and about 2 min for the dq check.
- **S3 is still read in full once.** Silver is partitioned by acquisition quarter, so the month filter skips no files; the column list is what cuts the read. Laying silver out by month would cut it further.
- **S3A read policy not measured.** With the CPU this busy, a read-ahead setting is unlikely to matter; `S3A_INPUT_FADVISE` stays unset until a test shows a gain.
- **Single runs.** Each figure is one build; expect a minute either way.

## Recommendations

The biggest saving is to make gold read less from S3; the cheapest is to stop the instance as soon as a run ends. Items 1–4 are on D7 ([#19](https://github.com/codeofduty3/loansight/issues/19)).

1. **Read silver fewer times per gold build.** Done on Dec 14 2026 ([above](#gold-after-the-d7-changes-dec-14-2026)): 12.3 min against 14.8. Read the 36-month window once and cache it for the snapshot, the four outcome refreshes and the check, or lay silver out so a month filter can skip files. This attacks the 11.5 GB a build reads against a 5.45 GB table. It is a code change in [`gold_fannie_mae.py`](../pipeline/spark_jobs/gold_fannie_mae.py).
2. **Tune S3A for Parquet reads.** Set the S3A input policy for random reads in [`common.py`](../pipeline/spark_jobs/common.py) and test it on one late release, for example 2026-06 (14.8 min now); measure before adopting.
3. **Give gold all the cores.** Done: `SPARK_GOLD_CORES_MAX=6` since Dec 14 2026. Gold runs one build at a time, so it can use 7 cores rather than 3: set `SPARK_CORES_MAX` higher for gold runs. Silver runs two jobs at once, so 3 each still fits there.
4. **Stop the instance when a run ends.** 4.7 of 15.2 hours were idle. Have the last task of a run stop the instance (D7's `stop_instance`), and start the gold runs as soon as silver succeeds so the two steps run back to back.
5. **Record the AWS numbers in the operations page.** Done: [Operations: Backfill](operations.md#backfill) now lists the instance's timings beside the dev ones.

## Sources

- Airflow task durations: the scheduler's `TaskInstance Finished` lines in CloudWatch Logs, log group `/loansight/processing`, Dec 13 2026 01:00–16:30 UTC; 30 `download_zip`, 30 `spark_to_silver` and 30 `build_gold` tasks, all `success`.
- CPU, network and disk: CloudWatch metrics for instance `i-0e3cdabd60f7c3cea` and volume `vol-0b3a77fe925a3f648`, 5-minute periods, same window.
- Row counts and checks: `manifests/r-2026Q2.json` and the 30 `_gold_<t>.json` files.
- S3 sizes: `aws s3 ls --recursive --summarize` on Dec 13 2026, after the run.
- Spark sizes: Parameter Store `/loansight/pipeline/SPARK_*` (worker 7 cores and 48 GB; executor 3 cores and 20 GB; 3 cores per job).
- Dec 14 measurements: the `build_gold` task logs in CloudWatch Logs, log group `/loansight/airflow-tasks` (run ids `measure-default-2026-06` and `measure-narrow-2026-06`); the driver's Spark UI during the narrow run (cache size, spill); `_gold_2026-06.json`; CloudWatch metrics for the instance and volume, 22:55–23:30 and 23:50–00:10 UTC.
- Dev figures: the Backfill section of [Operations](operations.md#backfill).
