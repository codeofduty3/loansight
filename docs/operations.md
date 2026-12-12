# Operations

**Owner:** Dany, Julio · **Written in issues:** D5, D7, I1–I3 · **Status:** Processing instance written (D2 numbers; start, connect and stop from I1); the other sections are filled in as their issues land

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

_TODO (D5, #17): How to run the backfill, how long it took and what it cost. Replace the example row with real rows. Format: [Writing a docs section](README.md#writing-a-docs-section)._

| Step | Command | Duration | Check |
|---|---|---|---|
| _[1]_ | _[Trigger `fannie_release` with `release=2019-03`]_ | _[40 min]_ | _[`gold/loan_snapshots/release=2019-03/` exists]_ |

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

4. The first time only, fill in the settings. The first start copies the template to `/opt/loansight/pipeline/.env` and waits. `S3_BUCKET=damg7245-codeofduty3` and `S3_ROOT=loansight` are already set; fill in the Fannie Mae values; leave `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` and `S3_ENDPOINT_URL` empty, because the instance role is used. Then start the service.

   ```bash
   sudo nano /opt/loansight/pipeline/.env
   ```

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

### Grow the disk

The processing disk starts at 150 GB ([`infra/variables.tf`](../infra/variables.tf), `processing_disk_gb`). Grow it when `df -h /` on the instance shows it close to full during a run. A disk can't be made smaller again, so grow it in modest steps. You need admin credentials for Terraform.

1. Raise `processing_disk_gb` in `infra/terraform.tfvars`, for example to `200`.

2. Apply. AWS enlarges the disk in place; nothing is lost.

   ```bash
   cd infra && terraform apply
   ```

3. Restart the instance (stop, then start, as above). Ubuntu extends the filesystem to the new size when it boots.

Check: on the instance, `df -h /` shows the new size.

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

