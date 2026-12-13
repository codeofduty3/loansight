# Operations

**Owner:** Dany, Julio · **Written in issues:** D5, D7, I1–I3 · **Status:** Backfill as built (D5), with timings from the dev stack and the processing instance; processing instance written (D2 numbers; start, connect, settings, first run on AWS, logs and disk from I1); the other sections are filled in as their issues land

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
Release r-2026Q2 has been backfilled twice: on the dev stack (Dec 10–11
2026: Docker on WSL2, 12 GB RAM, MinIO standing in for S3) and on the
processing instance (Dec 13 2026: r6i.2xlarge, 8 vCPU, 64 GB, S3, Spark
sizes from [Pipeline settings](#pipeline-settings) with 3 cores per job).
Both runs ended with the same row counts. Durations come from the Airflow
task times; on AWS, from the scheduler's lines in CloudWatch Logs
(`/loansight/processing`).

| Step | Command | Duration, dev | Duration, processing instance | Check |
|---|---|---|---|---|
| 1 | Delete `manifests/latest.json` so detect sees the release as new, then `airflow dags trigger fannie_release` | ~45 min of downloads, then 10–57 min per quarter's silver load, two at a time (~6.5 h for 30 quarters) | 20 min of downloads, then 0.8 min (2026Q2) to 57 min (2020Q4) per quarter's silver load, two at a time (4 h 27 min for 30 quarters); 4 h 48 min in all | `manifests/r-2026Q2.json`: every quarter `status: ok`; perf rows summed to 752,361,905 = the bronze count |
| 2 | For each quarter-end `t` from `2019-03` to the silver state's `last_month`: `airflow dags trigger fannie_release -r gold-<t> -c '{"release": "<t>"}'`, waiting for each run to succeed before the next | 2 min (2019-03) to 9 min (2026-06), growing with history; 3.5 h for 30 releases | 2.0 min (2019-03) to 14.8 min (2026-06), level at 14–15 min from 2024; 5 h 41 min for 30 releases | `_gold_<t>.json` `status: ok`; `gold/loan_snapshots/release=<t>/` exists (2026-06: 11,682,161 rows) |

The AWS run is written up in full, with resource use and cost, in the
[backfill run report](backfill-aws-report.md).

Lessons from the backfills, for whoever runs the next one:

- The two largest quarters (2021Q1, 2021Q2, the refinance peak) were
  OOM-killed whenever their silver jobs ran concurrently on 12 GB; cleared
  and re-run one at a time they passed (57 and 50 min). On the processing
  instance (64 GB) every quarter passed first time, two at a time: 2020Q4
  57 min, 2021Q1 52 min, 2021Q2 47 min.
- Gold is slower on the processing instance than on dev, and the gap grows
  with history (2.0 min on both for 2019-03; 14.8 against 9 min for
  2026-06). Each late build pulled about 11.5 GB from S3, twice the 5.45 GB
  silver performance table: silver is partitioned by acquisition quarter, so
  the job's month and loan-id filters skip no files, and a build reads it in
  several passes (snapshot window, four outcome refreshes, the dq check).
  The disk stayed below 16 MB/s and the job used about 3 of 8 vCPUs
  (`SPARK_CORES_MAX=3`). Silver is faster on AWS because it reads its zips
  from the local disk and is limited by CPU (74% on average across 8 vCPUs).
- The instance does not stop by itself between or after the steps: the Dec
  13 run sat idle for 4 h 26 min between step 1 and step 2. Start step 2 as
  soon as `manifests/{release}.json` is written, and stop the instance when
  the last gold run succeeds.
- Disk: 71 GB of 145 GB used during silver (04:25 UTC, 2021Q2 and 2021Q3
  loading) and 14 GB once `cleanup_local` had removed the zips. Gold writes
  its tables to S3 and leaves only `_gold_<t>.json` on the disk.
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
- **As built (I1, Dec 12 2026):** the disk starts at 150 GB, not 200, because a disk can grow
  but never shrink. Estimated peak is about 75 GB before Spark's temporary files: the OS and
  image (about 8 GB), all 30 zips while silver runs (16.7 GB) and the two largest quarters
  unzipped (about 50 GB). Spark's temporary files aren't measured yet; grow the disk as below
  if a run comes close to filling it (`df -h /` on the instance).

### Start, connect and stop

The instance holds no code. It runs the pipeline image, which has Airflow, Spark, the pipeline code and its Compose file inside it. On every boot the `loansight-pipeline` service pulls the image tag named in `/opt/loansight/pipeline/image-tag` from ECR (`loansight-pipeline`), copies the Compose file out of it and starts the stack in `/opt/loansight/pipeline` ([`infra/templates/processing-cloud-init.sh.tftpl`](../infra/templates/processing-cloud-init.sh.tftpl)). The tag is `staging` unless you change it.

| Image tag | Pushed by | When |
|---|---|---|
| `staging`, `main` | [`pipeline-image.yml`](../.github/workflows/pipeline-image.yml) | A merge to that branch that changes `pipeline/` or `common/` |
| `sha-<commit>` | `pipeline-image.yml` and `make pipeline-image` | Every push; one tag per commit, to pin or roll back |
| your branch name | `make pipeline-image`, from your laptop | You want to test a branch that isn't merged |

Terraform creates the instance stopped ([`infra/processing.tf`](../infra/processing.tf)). Start it for a run or a test, and stop it afterwards, because it costs by the hour while running. It has no SSH port: you connect with Session Manager. You need to be in the IAM group `loansight-developers` (Kahan and Julio are), credentials for your IAM user (`aws login`), and the [Session Manager plugin](https://docs.aws.amazon.com/systems-manager/latest/userguide/session-manager-working-with-install-plugin.html) for the AWS CLI.

1. Find the instance ID.

   ```bash
   ID=$(aws ec2 describe-instances --filters Name=tag:Name,Values=loansight-processing --query 'Reservations[].Instances[].InstanceId' --output text)
   ```

2. Start it and wait until it runs. The pipeline starts by itself.

   ```bash
   aws ec2 start-instances --instance-ids "$ID" && aws ec2 wait instance-running --instance-ids "$ID"
   ```

3. Open a shell.

   ```bash
   aws ssm start-session --target "$ID"
   ```

4. The first time only, set the pipeline settings in Parameter Store. They can be set from your laptop at any time; see [Pipeline settings](#pipeline-settings). While there are none, the service writes nothing and waits. Then start the service.

   ```bash
   sudo systemctl restart loansight-pipeline
   ```

5. Check which image is running.

   ```bash
   sudo journalctl -u loansight-pipeline -n 20 --no-pager
   ```

   The last lines say `starting <image> (<digest>)`. To run another image, push it (the table above), write its tag and restart:

   ```bash
   echo julio-14-measure-release | sudo tee /opt/loansight/pipeline/image-tag && sudo systemctl restart loansight-pipeline
   ```

6. To open the Airflow UI, forward its port from a second terminal on your laptop, then browse to http://localhost:8080 (8081 for Spark).

   ```bash
   aws ssm start-session --target "$ID" --document-name AWS-StartPortForwardingSession --parameters portNumber=8080,localPortNumber=8080
   ```

7. Stop it when you're done. From the instance, `sudo shutdown -h now` also stops it.

   ```bash
   aws ec2 stop-instances --instance-ids "$ID"
   ```

Check: `aws ec2 describe-instances --instance-ids "$ID" --query 'Reservations[].Instances[].State.Name'` says `stopped`.

If `start-session` fails with `TargetNotConnected`, the SSM agent isn't up yet: wait a minute after the instance starts and try again. If the service failed, `journalctl` in step 5 shows why; a missing tag shows as `manifest unknown` from `docker pull`.

### Pipeline settings

The pipeline's settings and secrets live in SSM Parameter Store, one parameter per `.env` variable, under `/loansight/pipeline/` ([`infra/parameters.tf`](../infra/parameters.tf)). On every start the `loansight-pipeline` service writes `/opt/loansight/pipeline/.env`: the template from the image ([`pipeline/.env.example`](../pipeline/.env.example)) with each parameter laid over the variable of the same name. Because `.env` is rewritten on every start, change a setting in Parameter Store and restart the service, not in the file. The values never pass through Terraform, so they are not in its state. You need to be in `loansight-developers`.

| Parameter | Type | Value |
|---|---|---|
| `/loansight/pipeline/FANNIE_CLIENT_ID`, `FANNIE_CLIENT_SECRET` | `SecureString` | The Fannie Mae API credentials |
| `/loansight/pipeline/FANNIE_TOKEN_URL`, `FANNIE_TOKEN_SCOPE`, `FANNIE_API_BASE`, `FANNIE_LIST_PATH`, `FANNIE_FILE_URL_PATH`, `FANNIE_EXTRA_HEADERS` | `String` | The other Fannie Mae API values, as on your PC |
| `/loansight/pipeline/AIRFLOW_JWT_SECRET` | `SecureString` | Any long random string |
| `/loansight/pipeline/SPARK_*` | `String` | Sizes for the instance, when the template's PC sizes are too small |
| Any other variable in the template | `String` | Only to change its value |

`S3_BUCKET=damg7245-codeofduty3` and `S3_ROOT=loansight` come from the template. Don't set `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` or `S3_ENDPOINT_URL`: the instance uses its role. A value can't contain a single quote or a line break; the service stops with an error if one does.

1. Set a secret without leaving it in your shell history: type it at the prompt.

   ```bash
   read -rs V && aws ssm put-parameter --name /loansight/pipeline/FANNIE_CLIENT_SECRET --type SecureString --overwrite --value "$V"; unset V
   ```

2. Set a plain setting.

   ```bash
   aws ssm put-parameter --name /loansight/pipeline/SPARK_WORKER_MEMORY --type String --overwrite --value 48g
   ```

3. List what is set, without the secret values.

   ```bash
   aws ssm get-parameters-by-path --path /loansight/pipeline/ --query 'Parameters[].[Name,Type]' --output table
   ```

4. If the instance is running, restart the service so it picks them up. The last lines of its log name every setting it applied (`wrote .env: ...`).

   ```bash
   sudo systemctl restart loansight-pipeline && sudo journalctl -u loansight-pipeline -n 20 --no-pager
   ```

To remove a setting, so the template's value applies again: `aws ssm delete-parameter --name /loansight/pipeline/<VAR>`.

### First run on AWS

The first time the pipeline runs on the processing instance is the backfill (D5): every quarter from 2019Q1 is downloaded and loaded, then gold is built for every past quarter-end. The steps of the backfill itself are in [Backfill](#backfill); this list covers getting the instance ready for it and running it there.

What you need first:

- Terraform applied (I1), and your IAM user in `loansight-developers`, signed in with `aws login`.
- The [Session Manager plugin](https://docs.aws.amazon.com/systems-manager/latest/userguide/session-manager-working-with-install-plugin.html) and Docker on your laptop.
- Your branch based on `staging` after I1 merged, so its image has the code inside it and writes under `S3_ROOT`. If it was branched earlier, rebase it.
- The Fannie Mae API values (`FANNIE_*`), as on your PC.

1. Push an image of your branch from your laptop. It is tagged with the branch name, `/` turned into `-`; the last line printed is the command for step 4.

   ```bash
   make pipeline-image
   ```

2. Start the instance and open a shell, as in [Start, connect and stop](#start-connect-and-stop) steps 1–3.

3. Set the settings in Parameter Store, as in [Pipeline settings](#pipeline-settings):
   - the `FANNIE_*` API values;
   - `AIRFLOW_JWT_SECRET`: any long random string, as a `SecureString`;
   - leave `FANNIE_QUARTERS` unset, so the whole release loads;
   - raise the `SPARK_*` values for the instance's 8 vCPU and 64 GB. The template's values are for a 12 GB PC, where the two largest quarters ran out of memory when loaded together. Leave about a core and a few GB for Airflow, Postgres and the operating system.

4. Point the instance at your image. The service pulls it, writes `.env` and starts the stack.

   ```bash
   echo julio-17-backfill | sudo tee /opt/loansight/pipeline/image-tag && sudo systemctl restart loansight-pipeline
   ```

5. Open the Airflow UI through a port forward ([Start, connect and stop](#start-connect-and-stop) step 6), and in a second terminal follow the logs.

   ```bash
   aws logs tail /loansight/processing --follow
   ```

6. Run the backfill as in [Backfill](#backfill). On the instance the `airflow` commands run in the scheduler container:

   ```bash
   cd /opt/loansight/pipeline && sudo docker compose exec airflow-scheduler airflow dags list
   ```

   The manifests are under `loansight/` in the bucket (`s3://damg7245-codeofduty3/loansight/manifests/`). On the first run there is no `latest.json` to delete.

7. While the two largest quarters (2020Q4 to 2021Q2) load, check the disk and note the peak in issue #14. If it nears full, see [Grow the disk](#grow-the-disk).

   ```bash
   df -h /
   ```

8. Stop the instance when the backfill is done. Until I2 it doesn't stop itself, and it costs about $0.50 an hour while it runs.

   ```bash
   aws ec2 stop-instances --instance-ids "$ID"
   ```

Check: `s3://damg7245-codeofduty3/loansight/manifests/` has the release's manifest with every quarter `status: ok`, and `loansight/gold/loan_snapshots/` has a `release=` folder per quarter-end.

If a step fails, the error is in `/loansight/processing` or, once I2 turns on remote task logs, `/loansight/airflow-tasks`; [Backfill](#backfill) says how to rerun failed quarters.

### Read the logs

Every container on both instances sends its output to CloudWatch, one stream per container, and Airflow sends its task logs there too ([`infra/logs.tf`](../infra/logs.tf)). The logs are kept 30 days and can be read while an instance is stopped. You need to be in `loansight-developers`.

| Log group | Holds |
|---|---|
| `/loansight/processing` | Airflow, Spark and Postgres containers on the processing instance |
| `/loansight/airflow-tasks` | Airflow task logs, one stream per task try (I2 turns this on) |
| `/loansight/api` | Caddy and the `api-production` and `api-staging` containers |

1. Follow a group live, for example during a run.

   ```bash
   aws logs tail /loansight/processing --follow
   ```

2. Or search the last day for errors.

   ```bash
   aws logs tail /loansight/api --since 1d --filter-pattern ERROR
   ```

On the instance itself, `docker compose logs` still shows recent output from Docker's capped local copy.

### Grow the disk

The processing disk starts at 150 GB ([`infra/variables.tf`](../infra/variables.tf), `processing_disk_gb`). Grow it when `df -h /` on the instance shows it close to full during a run. A disk can't be made smaller again, so grow it in modest steps. You need admin credentials for Terraform.

1. Raise `processing_disk_gb` in `infra/terraform.tfvars`, for example to `200`.

2. Apply. AWS enlarges the disk in place; nothing is lost.

   ```bash
   cd infra && terraform apply
   ```

3. Restart the instance (stop, then start, as above). Ubuntu extends the filesystem to the new size when it boots.

Check: on the instance, `df -h /` shows the new size.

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

