# Operations

**Owner:** Dany, Julio · **Written in issues:** D5, D7, I1–I4, P2 · **Status:** Backfill as built (D5), with timings from the dev stack and the processing instance; processing instance written (D2 numbers, with Spark memory, serving-file size and lookup times from the measured runs added to Sizing on Dec 18 2026; first run on AWS, start, connect, settings, logs and disk from I1, rewritten as one list per task on Dec 13 2026; daily schedule and Airflow task logs from I2); a new release, rerunning a failed task and the backfill's risk steps as built (D7, Dec 14 2026: `daily_run`, then gold, the risk tasks and `export_serving` chained after silver; `risk_backfill` for the replay, first complete run Dec 15 2026 with its durations); the backfill runs from one trigger of `fannie_backfill` (D7, Dec 14 2026; tested on a local Airflow 3.1.7 with a stub `fannie_release`, not yet run on AWS); environments, deploy, rollback and secrets as built (I3, Dec 13 2026), with the Streamlit app moved onto the API instance (I4, Dec 14 2026; memory measured on the instance for staging only, idle, then on Dec 15 2026 with the first real serving file loaded, and DuckDB's memory capped in the API); backups and restore as built (P2, Dec 14 2026; tested with an in-memory S3, not yet on the instance); the other sections are filled in as their issues land

How to run LoanSight: deploys, a new release, the backfill, rollback, secrets and costs.

> Design reference: [proposal 05-3-architecture](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-3-architecture.md) (frozen at the `proposal-submission` tag). Write this page as built: describe what the code does, and say where and why it differs from the proposal.

## Which section do I need?

| You want to | Go to |
|---|---|
| Run the pipeline on AWS for the first time, or load the whole history again | [First run on AWS](#first-run-on-aws): every step in order, on one list |
| Start the processing instance for a later run or a test, then stop it | [Start, connect and stop](#start-connect-and-stop) |
| Turn the daily start of the processing instance on or off | [Daily schedule](#daily-schedule) |
| Run code from a branch that isn't merged | [Run another branch](#run-another-branch) |
| Add or change a pipeline setting or secret | [Pipeline settings](#pipeline-settings) |
| See what the pipeline is doing, or why it failed | [Read the logs](#read-the-logs) |
| Make room when the instance's disk is nearly full | [Grow the disk](#grow-the-disk) |
| Know how long the backfill takes, or rerun quarters that failed | [Backfill](#backfill) |
| Deploy, roll back or manage secrets for the API or the Streamlit app | [Deploy](#deploy), [Rollback](#rollback), [Secrets](#secrets) |
| Set or change the API key, an LLM key or the team's reviewer list | [Secrets](#secrets) |
| Check the API instance has the memory for its four containers | [API instance memory](#api-instance-memory) |

## Processing instance

The processing instance is the EC2 machine that runs Airflow and Spark (`loansight-processing`, r6i.2xlarge: 8 vCPU, 64 GB; [`infra/processing.tf`](../infra/processing.tf)). It holds no code. On every boot the `loansight-pipeline` service pulls the pipeline image named in `/opt/loansight/pipeline/image-tag` from ECR (`loansight-pipeline`), writes the settings from Parameter Store into `.env` and starts Airflow and Spark ([`infra/templates/processing-cloud-init.sh.tftpl`](../infra/templates/processing-cloud-init.sh.tftpl)). It costs about $0.50 an hour while it runs. EventBridge Scheduler can start it every day at 06:00 UTC ([Daily schedule](#daily-schedule)), and the `daily_run` DAG stops it at the end of each day's run ([A new Fannie Mae release](#a-new-fannie-mae-release)); still stop it yourself when you finish a by-hand session, rather than waiting for that. It has no SSH port: you connect with Session Manager.

**Where each command runs.** Every step below starts with one of these:

- **Laptop:** a terminal on your laptop, in the repository folder.
- **Instance:** the shell that `aws ssm start-session` opens on the instance. Its prompt is a plain `$`. Type `exit` to leave it.
- **Laptop, second terminal:** a new terminal on your laptop, for the Airflow UI. It stays busy while the UI is open.

**The `ID` variable.** The commands on your laptop use `$ID`, the instance's ID. You set it with the "Find the instance" step; on its own the assignment prints nothing, so that step prints it after. `ID` lives only in the terminal where you set it: a new terminal, or one you closed and reopened, needs that step again. The instance shell doesn't use it.

### First run on AWS

Follow this list the first time the pipeline runs on the processing instance, and any time you load the whole history again. It runs the [backfill](#backfill) (D5): it downloads every quarter from 2019Q1 and loads silver, then builds gold for every past quarter-end. Every command is here, in order, so you don't need another section. Expect about 10.5 hours of run time: the Dec 13 2026 run took 4 h 48 min for step 1 of the backfill and 5 h 41 min for step 2 ([run report](backfill-aws-report.md)).

What you need first:

- Your IAM user in the group `loansight-developers` (Kahan and Julio are).
- The AWS CLI and the [Session Manager plugin](https://docs.aws.amazon.com/systems-manager/latest/userguide/session-manager-working-with-install-plugin.html) on your laptop, and Docker if you run a branch other than `staging` or `main`.
- The branch you want to run, made from `staging` after I1 merged (rebase it if it's older), with its `pipeline/` and `common/` changes committed.
- The Fannie Mae API values (`FANNIE_*`), as in your local `pipeline/.env`.

1. **Laptop.** Sign in, set the region for this terminal and check who you are.

   ```bash
   aws login
   ```

   ```bash
   export AWS_REGION=us-east-1 && aws sts get-caller-identity --query Arn --output text
   ```

   It worked if it prints `arn:aws:iam::910869613869:user/` and your user name.

2. **Laptop.** Find the instance and save its ID in `ID`. The `echo` at the end shows what was saved.

   ```bash
   ID=$(aws ec2 describe-instances --filters Name=tag:Name,Values=loansight-processing Name=instance-state-name,Values=pending,running,stopping,stopped --query 'Reservations[].Instances[].InstanceId' --output text) && echo "ID=$ID"
   ```

   It worked if it prints `ID=i-` and 17 letters and digits, for example `ID=i-0e3cdabd60f7c3cea` (the instance on Dec 13 2026). If it prints `ID=` with nothing after it, you're not signed in or the region isn't set: do step 1 again in this terminal.

3. **Laptop.** Save the pipeline settings in Parameter Store. The instance reads them each time the pipeline starts, so set them before you start it. On later runs they're already there: skip to step 4. More on each setting in [Pipeline settings](#pipeline-settings).

   The two API credentials, typed at the prompt so they stay out of your shell history:

   ```bash
   for v in FANNIE_CLIENT_ID FANNIE_CLIENT_SECRET; do printf '%s: ' "$v"; read -rs V; echo; aws ssm put-parameter --name "/loansight/pipeline/$v" --type SecureString --overwrite --value "$V" --query Version --output text; done; unset V
   ```

   A random secret for Airflow's logins:

   ```bash
   aws ssm put-parameter --name /loansight/pipeline/AIRFLOW_JWT_SECRET --type SecureString --overwrite --value "$(openssl rand -hex 32)" --query Version --output text
   ```

   The other API values. Press Enter to skip one that is empty in your `pipeline/.env`:

   ```bash
   for v in FANNIE_TOKEN_URL FANNIE_TOKEN_SCOPE FANNIE_API_BASE FANNIE_LIST_PATH FANNIE_FILE_URL_PATH FANNIE_EXTRA_HEADERS; do printf '%s (Enter to skip): ' "$v"; read -r V; [ -n "$V" ] && aws ssm put-parameter --name "/loansight/pipeline/$v" --type String --overwrite --value "$V" --query Version --output text; done; unset V
   ```

   Spark sizes for the instance, as used on Dec 13 2026, plus `SPARK_GOLD_CORES_MAX` (Dec 14). The template's sizes are for a 12 GB laptop.

   ```bash
   for kv in SPARK_WORKER_CORES=7 SPARK_WORKER_MEMORY=48g SPARK_EXECUTOR_CORES=3 SPARK_EXECUTOR_MEMORY=20g SPARK_CORES_MAX=3 SPARK_GOLD_CORES_MAX=6; do aws ssm put-parameter --name "/loansight/pipeline/${kv%%=*}" --type String --overwrite --value "${kv#*=}" --query Version --output text; done
   ```

   Each command prints a number per setting, its version. Then list what is set:

   ```bash
   aws ssm get-parameters-by-path --path /loansight/pipeline/ --query 'Parameters[].Name' --output text | tr '\t' '\n' | sort
   ```

   It worked if the list has `FANNIE_CLIENT_ID`, `FANNIE_CLIENT_SECRET`, `AIRFLOW_JWT_SECRET`, the `FANNIE_*` values you typed and the six `SPARK_*` sizes. It must not have `FANNIE_QUARTERS`, which limits a run to a few quarters; if it does, remove it:

   ```bash
   aws ssm delete-parameter --name /loansight/pipeline/FANNIE_QUARTERS
   ```

4. **Laptop.** Get an image of the code you want to run. The instance runs whichever image tag is written on it, so first decide which tag that is.

   - The code merged into `staging` or `main`: the tag is `staging` or `main`. GitHub Actions has already pushed it ([`pipeline-image.yml`](../.github/workflows/pipeline-image.yml)). Go to step 5.
   - Any other branch: check out that branch, then check which one you're on.

     ```bash
     git branch --show-current
     ```

     Build and push its image. The tag is the branch name with each `/` turned into `-`, so `julio/17-backfill` becomes `julio-17-backfill`. The first build takes several minutes.

     ```bash
     make pipeline-image
     ```

     It worked if the last line starts with `On the instance: echo` and has your tag in it. Copy that line: you paste it in step 7. If it says `commit your pipeline/ and common/ changes first`, commit them and run it again.

5. **Laptop.** Start the instance and wait until it runs.

   ```bash
   aws ec2 start-instances --instance-ids "$ID" --query 'StartingInstances[].CurrentState.Name' --output text && aws ec2 wait instance-running --instance-ids "$ID" && echo running
   ```

   It worked if it prints `pending`, then `running`. If it complains about `--instance-ids`, `ID` is empty in this terminal: do step 2 again. The pipeline starts by itself, but with whatever tag the instance already had: step 7 checks it.

6. **Laptop.** Open a shell on the instance.

   ```bash
   aws ssm start-session --target "$ID"
   ```

   It worked if it prints `Starting session with SessionId:` and the prompt becomes `$`. If it fails with `TargetNotConnected`, the instance is still booting: wait a minute and try again. Steps 7 to 11 run in this shell.

7. **Instance.** Check which image tag the instance runs.

   ```bash
   cat /opt/loansight/pipeline/image-tag
   ```

   If it isn't the tag from step 4, or you pushed a new image of that tag since the instance started, set it and restart the pipeline. Paste the line `make pipeline-image` printed, without `On the instance:`, or type it with your tag in place of `<tag>`:

   ```bash
   echo <tag> | sudo tee /opt/loansight/pipeline/image-tag && sudo systemctl restart loansight-pipeline
   ```

   The restart pulls the image, so it can take a few minutes. Then read the service's last lines:

   ```bash
   sudo journalctl -u loansight-pipeline -n 20 --no-pager
   ```

   It worked if they include `wrote .env:` followed by the settings from step 3, and `starting` followed by the image with your tag. `manifest unknown` means that tag isn't in ECR: check its spelling, or push it (step 4). `No settings under /loansight/pipeline/` means step 3 is missing.

   Then check the containers. Wait until the Airflow ones say `healthy`.

   ```bash
   cd /opt/loansight/pipeline && sudo docker compose ps
   ```

8. **Laptop, second terminal.** Open the Airflow UI. This terminal doesn't have `ID` yet, so set the region and find the instance first, as in steps 1 and 2:

   ```bash
   export AWS_REGION=us-east-1 && ID=$(aws ec2 describe-instances --filters Name=tag:Name,Values=loansight-processing Name=instance-state-name,Values=pending,running,stopping,stopped --query 'Reservations[].Instances[].InstanceId' --output text) && echo "ID=$ID"
   ```

   ```bash
   aws ssm start-session --target "$ID" --document-name AWS-StartPortForwardingSession --parameters portNumber=8080,localPortNumber=8080
   ```

   It worked if it prints `Waiting for connections...`. Leave it running and open http://localhost:8080. For the Spark UI, do the same in a third terminal with `8081` in both places.

9. **Instance.** Start the backfill: one trigger of the `fannie_backfill` DAG ([`pipeline/dags/fannie_backfill.py`](../pipeline/dags/fannie_backfill.py)) runs all four steps and stops the instance at the end. First make a short name for Airflow's command line, which runs inside the scheduler container. It lasts until you leave this shell.

   ```bash
   cd /opt/loansight/pipeline && alias af='sudo docker compose exec airflow-scheduler airflow'
   ```

   On the first run there is no manifest yet, so step 1 sees the release as new. To load the whole history again later, first delete the pointer to the last release:

   ```bash
   aws s3 rm s3://damg7245-codeofduty3/loansight/manifests/latest.json
   ```

   Then trigger the backfill:

   ```bash
   af dags trigger fannie_backfill -r backfill-full
   ```

   It works through these tasks, one after another:

   - `load_silver` triggers `fannie_release` with no param and waits: step 1, download every quarter and load silver. If `daily_run` already started a `fannie_release` run when the pipeline came up, this one queues behind it and ends in about a minute, because the release is then already loaded. On Dec 13 2026 the downloads took 20 min and silver 4 h 27 min.
   - `plan_months` picks the quarter-ends to replay: `2019-03` to the newest one in silver (`2026-06` for `r-2026Q2`), every three months.
   - `release_2019_03`, `release_2019_06`, … trigger `fannie_release` with `{"release": "<t>"}` for each quarter-end, oldest first, each waiting for the one before: step 2, build that month's gold tables. Each took 2 to 15 min on Dec 13 2026. Months past the newest in silver show as skipped.
   - `risk_steps` triggers `risk_backfill` from `2022-03` to the last month replayed and waits: steps 3 and 4, the risk tables per release and one serving export ([Steps 3 and 4](#steps-3-and-4-the-risk-tables-and-the-serving-file)). It starts as soon as the last gold month is green. To stop after gold, trigger with `"risk_steps": false`.
   - `stop_instance` stops the instance, whether the backfill succeeded or failed.

   It worked if, in the UI, `fannie_backfill`'s `load_silver` is running and a `fannie_release` run named `fannie_backfill-load_silver-…` has `detect_release` green and `download_zip` tasks starting. Step 1 is done when the release's manifest is in S3:

   ```bash
   aws s3 ls s3://damg7245-codeofduty3/loansight/manifests/
   ```

   It lists `r-<release>.json`, for example `r-2026Q2.json`. To replay only some months, or to build gold without loading silver, trigger with params instead, for example `-c '{"load_silver": false, "from_month": "2024-03", "to_month": "2026-06"}'`.

10. **Instance.** While the largest quarters load (2020Q4 to 2021Q2), check the disk.

    ```bash
    df -h /
    ```

    On Dec 13 2026 it peaked at 71 GB of 145 GB. If it gets near full, tell the team: [Grow the disk](#grow-the-disk) needs the instance stopped, which stops the run.

11. **Instance.** Follow step 2 in the UI: each `release_<t>` task turns green in turn. To check one release's gold:

    ```bash
    T=2019-03; aws s3 ls "s3://damg7245-codeofduty3/loansight/gold/loan_snapshots/release=$T/"
    ```

    It worked if it lists files. If a month fails, the chain stops there and `stop_instance` stops the instance. Start the instance again, read the failed `fannie_release` run's logs, then clear that month's `release_<t>` task with **Downstream** ticked: it triggers a fresh run for that month and the chain continues ([Rerunning a failed task](#rerunning-a-failed-task)).

12. **Laptop.** The instance stops by itself when `stop_instance` runs. Check it from the first terminal (the one with `ID`):

    ```bash
    aws ec2 describe-instances --instance-ids "$ID" --query 'Reservations[].Instances[].State.Name' --output text
    ```

    It worked if it prints `stopped`. While the backfill runs, `daily_run` leaves the instance on, so a daily run that starts during it doesn't cut it short.

Check: the gold tables have one folder per quarter-end, 30 for `r-2026Q2` (`release=2019-03/` to `release=2026-06/`).

```bash
aws s3 ls s3://damg7245-codeofduty3/loansight/gold/loan_snapshots/
```

If a step fails, the error is in the logs ([Read the logs](#read-the-logs)): `/loansight/airflow-tasks` for each task's own log and `/loansight/processing` for the Airflow and Spark containers. [Backfill](#backfill) says how to rerun quarters that failed.

### Start, connect and stop

For any run or test after the first: start the instance, open a shell, then stop it. The pipeline starts by itself when the instance starts. If the settings aren't in Parameter Store yet, do [First run on AWS](#first-run-on-aws) instead.

1. **Laptop.** Sign in, set the region and check who you are.

   ```bash
   export AWS_REGION=us-east-1 && aws sts get-caller-identity --query Arn --output text
   ```

   It worked if it prints `arn:aws:iam::910869613869:user/` and your user name. If not, run `aws login` and try again.

2. **Laptop.** Find the instance and save its ID in `ID`. The `echo` shows what was saved.

   ```bash
   ID=$(aws ec2 describe-instances --filters Name=tag:Name,Values=loansight-processing Name=instance-state-name,Values=pending,running,stopping,stopped --query 'Reservations[].Instances[].InstanceId' --output text) && echo "ID=$ID"
   ```

   It worked if it prints `ID=i-` and 17 letters and digits. `ID=` with nothing after it means step 1 didn't work in this terminal.

3. **Laptop.** Start it and wait until it runs.

   ```bash
   aws ec2 start-instances --instance-ids "$ID" --query 'StartingInstances[].CurrentState.Name' --output text && aws ec2 wait instance-running --instance-ids "$ID" && echo running
   ```

4. **Laptop.** Open a shell on the instance. If it fails with `TargetNotConnected`, wait a minute and try again.

   ```bash
   aws ssm start-session --target "$ID"
   ```

5. **Instance.** Check which image runs, and that it started.

   ```bash
   cat /opt/loansight/pipeline/image-tag && sudo journalctl -u loansight-pipeline -n 20 --no-pager
   ```

   The first line is the tag; the log's last lines say `starting` and the image. To run a different branch, see [Run another branch](#run-another-branch). If the log says `manifest unknown`, that tag isn't in ECR.

6. **Laptop, second terminal.** For the Airflow UI, find the instance again (this terminal has no `ID`), then forward the port and open http://localhost:8080 (8081 for Spark).

   ```bash
   export AWS_REGION=us-east-1 && ID=$(aws ec2 describe-instances --filters Name=tag:Name,Values=loansight-processing Name=instance-state-name,Values=pending,running,stopping,stopped --query 'Reservations[].Instances[].InstanceId' --output text) && echo "ID=$ID"
   ```

   ```bash
   aws ssm start-session --target "$ID" --document-name AWS-StartPortForwardingSession --parameters portNumber=8080,localPortNumber=8080
   ```

7. **Laptop.** Stop it when you're done: `exit` the instance shell, Ctrl-C the port forward, then in the first terminal:

   ```bash
   aws ec2 stop-instances --instance-ids "$ID" --query 'StoppingInstances[].CurrentState.Name' --output text && aws ec2 wait instance-stopped --instance-ids "$ID" && echo stopped
   ```

Check: the last command prints `stopped`.

### Daily schedule

EventBridge Scheduler starts the processing instance every day at 06:00 UTC (1:00 AM EST) through the schedule `loansight-processing-daily` ([`infra/schedule.tf`](../infra/schedule.tf)). The pipeline starts by itself when the instance boots, and `daily_run` stops the instance at the end of every run, including the runs that find no new release ([A new Fannie Mae release](#a-new-fannie-mae-release)). The schedule's role, `loansight-scheduler`, can only start the processing instance. If the instance is already running at 06:00, for example for a long manual run, the start does nothing.

The schedule was created **off**, because before D7's `daily_run` ([#19](https://github.com/codeofduty3/loansight/issues/19)) nothing stopped the instance and each scheduled start would have left it running all day. It has been **on** since Dec 15 2026 (I2, [#39](https://github.com/codeofduty3/loansight/issues/39)): `processing_schedule_enabled` defaults to `true` in [`infra/variables.tf`](../infra/variables.tf). To turn it off, for example while a long manual run needs the instance to itself, or on again, you need admin credentials for Terraform.

1. **Laptop.** Set `processing_schedule_enabled = false` in `infra/terraform.tfvars` to turn it off; remove the line, or set it to `true`, to turn it on.

2. **Laptop.** Apply. The plan changes only the schedule's `state`.

   ```bash
   cd infra && terraform apply
   ```

3. **Laptop.** Check the schedule and its state.

   ```bash
   aws scheduler get-schedule --name loansight-processing-daily --query '[State,ScheduleExpression,ScheduleExpressionTimezone]' --output text
   ```

Check: the last command prints `ENABLED` (`DISABLED` when off), `cron(0 6 * * ? *)` and `UTC`. After 06:00 UTC, `aws ec2 describe-instances --instance-ids "$ID" --query 'Reservations[].Instances[].State.Name' --output text` shows `running` (or `stopped` again once a run has finished).

### Run another branch

The instance runs the image whose tag is in `/opt/loansight/pipeline/image-tag`. A new instance starts with `staging`; after that it keeps whatever tag was last written, which may be someone else's branch. Check it each time you start the instance.

| Image tag | Pushed by | When |
|---|---|---|
| `staging`, `main` | [`pipeline-image.yml`](../.github/workflows/pipeline-image.yml) | A merge to that branch that changes `pipeline/` or `common/` |
| `sha-<commit>` | `pipeline-image.yml` and `make pipeline-image` | Every push; one tag per commit, to pin or roll back |
| your branch name, `/` turned into `-` | `make pipeline-image`, from your laptop | You want to run a branch that isn't merged |

1. **Laptop.** On the branch you want to run, with its `pipeline/` and `common/` changes committed, check the branch, then build and push its image.

   ```bash
   git branch --show-current
   ```

   ```bash
   make pipeline-image
   ```

   The last line starts with `On the instance: echo` and has the tag in it.

2. **Instance.** Write that tag and restart the pipeline: paste the line from step 1 without `On the instance:`, or type it with your tag in place of `<tag>`.

   ```bash
   echo <tag> | sudo tee /opt/loansight/pipeline/image-tag && sudo systemctl restart loansight-pipeline
   ```

Check: on the instance, `sudo journalctl -u loansight-pipeline -n 20 --no-pager` ends with `starting` and the image with your tag.

### Pipeline settings

The pipeline's settings and secrets live in SSM Parameter Store, one parameter per `.env` variable, under `/loansight/pipeline/` ([`infra/parameters.tf`](../infra/parameters.tf)). On every start the `loansight-pipeline` service writes `/opt/loansight/pipeline/.env`: the template from the image ([`pipeline/.env.example`](../pipeline/.env.example)) with each parameter laid over the variable of the same name. Because `.env` is rewritten on every start, change a setting in Parameter Store and restart the service, not in the file. The values never pass through Terraform, so they are not in its state. Every parameter is listed in [`infra/parameters.tf`](../infra/parameters.tf) (`pipeline_parameters`); `terraform plan` warns about one that is required and missing, one that isn't on the list, or one with the wrong type ([Which secrets are set](#which-secrets-are-set)). You need to be in `loansight-developers`.

| Parameter | Type | Value |
|---|---|---|
| `/loansight/pipeline/FANNIE_CLIENT_ID`, `FANNIE_CLIENT_SECRET` | `SecureString` | The Fannie Mae API credentials |
| `/loansight/pipeline/FANNIE_TOKEN_URL`, `FANNIE_TOKEN_SCOPE`, `FANNIE_API_BASE`, `FANNIE_LIST_PATH`, `FANNIE_FILE_URL_PATH`, `FANNIE_EXTRA_HEADERS` | `String` | The other Fannie Mae API values, as on your PC |
| `/loansight/pipeline/AIRFLOW_JWT_SECRET` | `SecureString` | Any long random string |
| `/loansight/pipeline/SPARK_*` | `String` | Sizes for the instance, when the template's PC sizes are too small. `SPARK_GOLD_CORES_MAX=6` (set Dec 14 2026) lets a gold build, which runs alone, use two 3-core executors; silver keeps `SPARK_CORES_MAX=3` per job, two jobs at once |
| `/loansight/pipeline/AIRFLOW__LOGGING__REMOTE_LOGGING`, `AIRFLOW__LOGGING__REMOTE_BASE_LOG_FOLDER`, `AIRFLOW__LOGGING__REMOTE_LOG_CONN_ID`, `AIRFLOW_CONN_AWS_DEFAULT` | `String` | Set by Terraform ([`infra/logs.tf`](../infra/logs.tf)), not by hand: they send Airflow's task logs to `/loansight/airflow-tasks` ([Read the logs](#read-the-logs)). Change them in `logs.tf`; a `put-parameter` would be undone by the next `terraform apply` |
| Any other variable in the template | `String` | Only to change its value; add it to `pipeline_parameters` in `parameters.tf` too, or `terraform plan` warns about it |

`S3_BUCKET=damg7245-codeofduty3` and `S3_ROOT=loansight` come from the template. Don't set `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` or `S3_ENDPOINT_URL`: the instance uses its role. A value can't contain a single quote or a line break; the service stops with an error if one does.

1. **Laptop.** Set a secret without leaving it in your shell history: type it at the prompt.

   ```bash
   printf 'value: '; read -rs V; echo; aws ssm put-parameter --name /loansight/pipeline/FANNIE_CLIENT_SECRET --type SecureString --overwrite --value "$V"; unset V
   ```

2. **Laptop.** Set a plain setting.

   ```bash
   aws ssm put-parameter --name /loansight/pipeline/SPARK_WORKER_MEMORY --type String --overwrite --value 48g
   ```

3. **Laptop.** List what is set, without the secret values.

   ```bash
   aws ssm get-parameters-by-path --path /loansight/pipeline/ --query 'Parameters[].[Name,Type]' --output table
   ```

4. **Instance.** If the instance is running, restart the service so it picks them up. The last lines of its log name every setting it applied (`wrote .env: ...`).

   ```bash
   sudo systemctl restart loansight-pipeline && sudo journalctl -u loansight-pipeline -n 20 --no-pager
   ```

To remove a setting, so the template's value applies again: `aws ssm delete-parameter --name /loansight/pipeline/<VAR>`.

### Read the logs

Every container on both instances sends its output to CloudWatch, one stream per container, and Airflow sends each task's log there too ([`infra/logs.tf`](../infra/logs.tf)). Airflow's remote logging is turned on by four settings Terraform puts in Parameter Store ([Pipeline settings](#pipeline-settings)), so it works only on the processing instance; on your PC task logs stay in `pipeline/logs/`. Airflow uploads a task's log when the task finishes; the Airflow UI shows the CloudWatch copy, and the scheduler container's stream in `/loansight/processing` shows a task while it runs. The logs are kept 30 days and can be read while an instance is stopped. You need to be in `loansight-developers`.

| Log group | Holds |
|---|---|
| `/loansight/processing` | Airflow, Spark and Postgres containers, and the processing instance's host logs |
| `/loansight/airflow-tasks` | Airflow task logs, one stream per task try, named after the DAG, run, task and try (`dag_id=…/run_id=…/task_id=…/attempt=1.log`) |
| `/loansight/api` | Caddy and the `api-production`, `api-staging`, `app-production` and `app-staging` containers, and the API instance's host logs |

The host logs are the output of `start.sh` (the boot service and deploys, including the `not started` and `didn't become healthy` lines) and cloud-init's first-boot output. They are in the same group, in the streams `<instance id>/start` and `<instance id>/cloud-init`. The CloudWatch agent that sends them is installed on first boot, so an instance set up before this change has no agent until it is rebuilt ([Set up deploys](#set-up-deploys-once) step 1 for the API instance).

1. **Laptop.** Follow a group live, for example during a run. Set `AWS_REGION` first, as in [Start, connect and stop](#start-connect-and-stop) step 1.

   ```bash
   aws logs tail /loansight/processing --follow
   ```

2. **Laptop.** Or search the last day for errors.

   ```bash
   aws logs tail /loansight/api --since 1d --filter-pattern ERROR
   ```

3. **Laptop.** Read one task's log. List the newest streams of a DAG (each stream is one try of one task), then print one.

   ```bash
   aws logs describe-log-streams --log-group-name /loansight/airflow-tasks --log-stream-name-prefix dag_id=fannie_release/ --query 'logStreams[-5:].logStreamName' --output text | tr '\t' '\n'
   ```

   ```bash
   aws logs get-log-events --log-group-name /loansight/airflow-tasks --log-stream-name '<stream name>' --query 'events[].message' --output text
   ```

On the instance itself, `docker compose logs` still shows recent output from Docker's capped local copy.

### Grow the disk

The processing disk starts at 150 GB ([`infra/variables.tf`](../infra/variables.tf), `processing_disk_gb`). Grow it when `df -h /` on the instance shows it close to full during a run. A disk can't be made smaller again, so grow it in modest steps. You need admin credentials for Terraform.

1. **Laptop.** Raise `processing_disk_gb` in `infra/terraform.tfvars`, for example to `200`.

2. **Laptop.** Apply. AWS enlarges the disk in place; nothing is lost.

   ```bash
   cd infra && terraform apply
   ```

3. **Laptop.** Restart the instance: stop it, then start it, as in [Start, connect and stop](#start-connect-and-stop). Ubuntu extends the filesystem to the new size when it boots.

Check: on the instance, `df -h /` shows the new size.

### Sizing

**Measured on a full release download (D2, Dec 8 2026; the `fannie_release` DAG against
the live API, MinIO standing in for S3 on a local machine):**

- Release `r-2026Q2`: 30 acquisition quarters (2019Q1 → 2026Q2), **16.7 GB of zips**,
  **752,361,905 rows**, downloaded in **11m56s** with two quarters at a time.
- Largest quarters (the 2020–2021 refi boom): 2020Q4 = 1.9 GB zip / **25.8 GB unzipped** /
  86.8M rows; 2021Q1 = 1.8 GB / 23.9 GB / 80.1M rows. Quarters shrink steadily after 2022
  (2026Q2 is 17 MB / 0.6M rows).
- **Differs from the proposal:** an unzipped quarter is up to ~26 GB, not ~8.5 GiB. With two
  quarters processing at once that is ~50 GB of raw text on disk at peak, plus Spark
  temporary files, so the per-quarter cleanup task is load-bearing for the 150 GB disk.
- The live API's quarter endpoints expose no version field, so a release is identified by
  the newest acquisition quarter it offers (label `r-{yyyyQq}`); a new release is detected
  when a new quarter appears.
- r6i.2xlarge stands, with the margin above; the disk is 150 GB gp3 (see As built below).
  Measured since:
  - **Spark memory:** with a 48 GB worker and 20 GB executors (Parameter Store
    `/loansight/pipeline/SPARK_*`), every silver quarter passed first time, two at a time, and
    gold's narrowed cache held 4.27 GB in memory with nothing spilled (Dec 13 and 14 2026,
    [backfill run report](backfill-aws-report.md)).
  - **Serving file (5 GB limit):** 1.52 GB for 18 releases (2022-03 to 2026-06), written by
    `risk-backfill-4` on Dec 15 2026, growing about 85 MB a release
    ([data.md: Serving file](data.md#serving-file)).
  - **Loan lookup:** a loan on the list p50 9 ms, p95 10 ms from the serving file (S2 fixture,
    laptop, Dec 15 2026); a loan off the list 1.6–2.6 s, read from gold and silver in S3
    (7 loans, laptop, Dec 14 2026). Neither is measured on the API instance yet
    ([api/README.md](../api/README.md)).
- **As built (I1, Dec 12 2026):** the disk starts at 150 GB, not 200, because a disk can grow
  but never shrink. Estimated peak is about 75 GB before Spark's temporary files: the OS and
  image (about 8 GB), all 30 zips while silver runs (16.7 GB) and the two largest quarters
  unzipped (about 50 GB). Measured since: 71 GB of 145 GB used at 04:25 UTC, during the
  Dec 13 2026 silver load, and gold's shuffle writes about 6 GB to the disk (Dec 14 2026;
  [backfill run report](backfill-aws-report.md)). Grow the disk as below if a run comes close
  to filling it (`df -h /` on the instance).

## Backfill

One-time load of the full history (proposal 5.3, "Backfill"). This section explains the four steps — silver, gold, the risk tables, the serving file — and records how long they take. To run them on AWS, follow [First run on AWS](#first-run-on-aws), which has every command in order. The Fannie Mae
API only offers the latest release, so step 1 is a normal
[`fannie_release`](../pipeline/dags/fannie_release.py) run: it downloads all
30 quarterly zips of the live release and loads silver. Step 2 triggers the
same DAG once per historical quarter-end with the `release` param set, which
branches past detect/download/silver and builds only that release's gold
tables, oldest first so each run finds the outcome windows it refreshes.
Since Dec 14 2026 one trigger of
[`fannie_backfill`](../pipeline/dags/fannie_backfill.py) runs all four steps:
one `fannie_release` run after another, then `risk_backfill`, and stops the
instance at the end.
The two runs timed below were triggered by hand, one run at a time, before
that DAG existed; `fannie_backfill` has not run on AWS yet. On AWS, steps 1 and 2 ran by hand on
Dec 13 2026 ([run report](backfill-aws-report.md)), and steps 3 and 4 as a `risk_backfill`
run triggered by hand, `risk-backfill-4`, on Dec 15 2026 ([below](#steps-3-and-4-the-risk-tables-and-the-serving-file)).
Release r-2026Q2 has been backfilled twice: on the dev stack (Dec 10–11
2026: Docker on WSL2, 12 GB RAM, MinIO standing in for S3) and on the
processing instance (Dec 13 2026: r6i.2xlarge, 8 vCPU, 64 GB, S3, Spark
sizes from [Pipeline settings](#pipeline-settings) with 3 cores per job).
Both runs ended with the same row counts. Durations come from the Airflow
task times; on AWS, from the scheduler's lines in CloudWatch Logs
(`/loansight/processing`).

| Step | Command | Duration, dev | Duration, processing instance | Check |
|---|---|---|---|---|
| 1 | Delete `manifests/latest.json` so detect sees the release as new, then `airflow dags trigger fannie_backfill` (its `load_silver` task; by hand before Dec 14: `airflow dags trigger fannie_release`) | ~45 min of downloads, then 10–57 min per quarter's silver load, two at a time (~6.5 h for 30 quarters) | 20 min of downloads, then 0.8 min (2026Q2) to 57 min (2020Q4) per quarter's silver load, two at a time (4 h 27 min for 30 quarters); 4 h 48 min in all | `manifests/r-2026Q2.json`: every quarter `status: ok`; perf rows summed to 752,361,905 = the bronze count |
| 2 | For each quarter-end `t` from `2019-03` to the newest in silver, a `fannie_release` run with `{"release": "<t>"}`, each after the one before succeeds: `fannie_backfill`'s `release_<t>` tasks (by hand before Dec 14: `airflow dags trigger fannie_release -r gold-<t> -c '{"release": "<t>"}'`) | 2 min (2019-03) to 9 min (2026-06), growing with history; 3.5 h for 30 releases | 2.0 min (2019-03) to 14.8 min (2026-06), level at 14–15 min from 2024; 5 h 41 min for 30 releases | `_gold_<t>.json` `status: ok`; `gold/loan_snapshots/release=<t>/` exists (2026-06: 11,682,161 rows) |

The AWS run is written up in full, with resource use and cost, in the
[backfill run report](backfill-aws-report.md).

### Steps 3 and 4: the risk tables and the serving file

**Which model scores a release.** Each release is scored with its own model, `{release}_r1`, as `scoring_model` in `pipeline/src/loansight/risk_tasks.py` picks it: the model is used only when it was promoted. If it was not, the newest promoted model trained on that release or an earlier one scores it, never a later model. The 18 stored releases were checked on Dec 16 2026: each release's own model reproduces its stored `pd_calibrated` and top drivers exactly, except 2022-03, which the stored file scored with the 2022-06 model. The 2022-03 release now uses its own model, `2022-03_r1`: on the 2022-03 outcomes the two models are close (PR-AUC 0.434 against 0.444, 15,476 against 15,431 defaults in the top 10%), so the own-model rule is kept. Re-running the risk steps for past releases changes their stored scores, so it needs the risk team's sign-off first; the older behaviour, scoring with the newest model in the registry, gives different scores for every past release.

Once every release's gold exists, steps 3 and 4 run as one DAG,
[`risk_backfill`](../pipeline/dags/risk_backfill.py) (D7). `fannie_backfill`'s
`risk_steps` triggers it as soon as the last gold month succeeds; trigger it
by hand only to rerun the risk steps. It must walk the
releases oldest first — each retrain reads the model versions the releases
before it wrote — so the releases run inside one task, not as separate
triggers. For each release from `start_release` (default `2022-03`, the first
served release) to `end_release` (default: the newest gold release) it runs
the five risk tasks of [A new Fannie Mae release](#a-new-fannie-mae-release)
step 6, skipping any release whose `gold/fairness_report/release=<t>/` already
exists — so after a failure, trigger it again and it resumes. Step 4 is its
last task: one `export_serving` for the newest release, which serves every
release at once.

First complete run: `risk-backfill-4`, Dec 15 2026, image `c344c1f`, 2022-03 to
2026-06. Times are from its task logs in CloudWatch (`/loansight/airflow-tasks`).
2022-03 and 2022-06 kept retrains an earlier failed run had written, so their
retrain step was skipped; every other release retrained.

| Step | Per release | All 18 releases |
|---|---|---|
| `rules_and_tiers` | 4–7 s | 2.0 min |
| `retrain_model` | 83 s (2022-09) rising to 142 s (2025-09), as the training window grows; 0–1 s when skipped | 32.5 min |
| `score_trouble_loans` | 14–20 s | 5.6 min |
| `build_watchlist` | 14–18 s | 5.1 min |
| `fairness_report` | 11–13 s | 3.8 min |
| One release, all five steps | 46–47 s with the retrain skipped, 136–199 s with it | 49.0 min (`run_risk_steps`, 04:58:18–05:47:18 UTC) |
| `export_serving` | — | 2.4 min (05:47:18–05:49:40); file 1.52 GB, 18 releases, model `2026-06_r1` |

The whole run took 51 minutes, and the instance stopped itself two seconds after
the export. A new release's run adds one release's five steps, about 3.3 minutes
at the 2026-06 times, plus the export.

0. **Laptop, before any AWS run.** Rehearse the chain on a 1% sample of the real lake. [`scripts/rehearse_risk.py`](../scripts/rehearse_risk.py) copies 1 loan in 100 of `loan_snapshots`, `loan_outcomes` and `silver/fannie_performance` (same folders, same files as Spark writes them), plus `hmda_context`, `design_check` and `model_registry` byte for byte, under `loansight/_rehearsal/`. It then runs `risk_backfill`'s five steps for every release and `export_serving`, with the same code and `S3_ROOT=loansight/_rehearsal`, so nothing outside that prefix is written. Unit tests use in-memory frames and miss layout and type problems: the first three AWS runs failed on one each, and the rehearsal found two more (a null `in_forbearance` in `loan_history`, and the live release missing from `listed_loans`, since gold has no `loan_outcomes` for it).

   ```bash
   eval "$(aws configure export-credentials --format env)"
   ```

   ```bash
   PYTHONPATH=pipeline/src:common:risk python scripts/rehearse_risk.py sample
   ```

   ```bash
   PYTHONPATH=pipeline/src:common:risk python scripts/rehearse_risk.py run --fresh
   ```

   Use a Python with `pipeline/requirements.txt` installed under the image's Airflow constraints (the image's package versions). On Dec 15 2026 the sample was 107 files, 132 MB. The 18 releases took about 14 minutes and the export 27 s. To check the API against the result, point `LOANSIGHT_SERVING_POINTER` at `s3://damg7245-codeofduty3/loansight/_rehearsal/serving/staging.json` (`export_serving` writes that pointer, [`risk_tasks.py`](../pipeline/src/loansight/risk_tasks.py)).

1. **Instance.** By hand only (a `fannie_backfill` run does this for you). With `af` set up ([First run on AWS](#first-run-on-aws), step 9):

   ```bash
   af dags trigger risk_backfill -r risk-backfill-1
   ```

   A run triggered by hand stops the instance when it ends (its `stop_instance` param, default true), and `daily_run` leaves the instance on while it runs.

   For a different range: `af dags trigger risk_backfill -r risk-2022 -c '{"start_release": "2022-03", "end_release": "2023-12"}'` (then no export runs against a partial range's last release unless it is the newest).

2. **Laptop.** Check the result: one folder per served release and the pointer.

   ```bash
   aws s3 ls s3://damg7245-codeofduty3/loansight/gold/fairness_report/ && aws s3 cp s3://damg7245-codeofduty3/loansight/serving/staging.json -
   ```

   It worked if `fairness_report` lists `release=2022-03/` through the newest release and `staging.json` names `serving/<newest>/loansight.duckdb` with its SHA-256 and `served_releases`.

3. **Laptop.** One-off, not part of any DAG (R4, #23): put the design check's 112-row result in gold, from the repository root (done Dec 14 2026). `export_serving` copies it into the serving file (`design_check`, in the contract since U2, `SCHEMA_VERSION` 5), so this upload must exist before the first export.

   ```bash
   python -c "import duckdb; duckdb.sql(\"COPY (SELECT * FROM read_csv('risk/analysis/design_check_full/design_check.csv')) TO 'design_check.parquet' (FORMAT parquet)\")" && aws s3 cp design_check.parquet s3://damg7245-codeofduty3/loansight/gold/design_check/design_check.parquet && rm design_check.parquet
   ```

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
- Since Dec 14 2026 a gold build reads the window it needs (months t-36 to
  t, the 11 columns it uses) from S3 once into an in-memory cache, and runs
  on 6 cores (`SPARK_GOLD_CORES_MAX`): 2026-06 took 12.3 min against 14.8
  ([run report](backfill-aws-report.md#gold-after-the-d7-changes-dec-14-2026)).
  The other releases have not been rebuilt with it.
- Run by hand, the backfill left the instance idle: the Dec 13 run sat
  4 h 26 min between step 1 and step 2 and 18 min after the last gold build.
  `fannie_backfill` starts each run as soon as the one before succeeds and
  stops the instance at the end, and `daily_run` leaves the instance on while
  `fannie_backfill` or `risk_backfill` runs. Since D7, step 1's run also builds the newest release's
  gold by itself (`build_gold_auto`), so step 2 builds that month again
  (about 15 min); the rebuild is harmless.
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
| Backfill steps 2–4 build gold, risk scores and the serving export per release | Step 2's `release` param runs only `build_gold`; steps 3 and 4 are the separate `risk_backfill` DAG, which walks the releases oldest first in one task and exports once at the end | Model versions build walk-forward — each retrain reads the registry rows earlier releases wrote — and one serving file covers every release, so per-release param runs can't order or end it |
| A scheduled run ends at silver | Since D7, a detect run continues into gold for the new release (`build_gold_auto`); only the historical replay is per-release by hand | One DAG run goes from a new release to its gold tables with nobody triggering anything (#19) |
| The backfill replays history one release at a time | One trigger of `fannie_backfill`: `load_silver`, then one `release_<t>` task per quarter-end, each triggering a `fannie_release` param run and waiting, then `risk_steps` (triggers `risk_backfill` and waits), then `stop_instance` | Triggering 31 runs by hand left the instance idle 4.7 of 15.2 hours on Dec 13 2026 ([run report](backfill-aws-report.md)) |

## A new Fannie Mae release

What happens when Fannie Mae publishes a quarterly release, task by task. Once
the instance is on, every step runs by itself: the `daily_run` controller DAG
([`pipeline/dags/daily_run.py`](../pipeline/dags/daily_run.py), D7 #19)
triggers the pipeline and stops the instance afterwards. Nobody triggers
anything by hand; the per-release `release` param stays only for the
[backfill](#backfill) and reruns. Durations are from the Dec 13 2026 backfill
([run report](backfill-aws-report.md)).

| Step | What happens | Trigger or command | Check |
|---|---|---|---|
| 1 | The instance starts; the stack boots with it | By hand ([Start, connect and stop](#start-connect-and-stop)), or the daily 06:00 UTC EventBridge start once the schedule is turned on ([Daily schedule](#daily-schedule)) | `docker compose ps`: Airflow healthy |
| 2 | `daily_run` triggers `fannie_release` and waits for it | Airflow, `@daily` | Both runs in the UI |
| 3 | `detect_release` asks the API what release is live and compares it with `manifests/latest.json`. Same release (about 12 weeks in 13): the run ends here | — | Run `success` in about a minute; its log says "already ingested" |
| 4 | New release: every quarter's zip downloads again (two at a time, ~20 min), silver reloads only the quarters whose data changed, `write_manifest` writes `manifests/r-<q>.json` and points `latest.json` at it | — | The manifest: every quarter `status: ok` |
| 5 | `build_gold_auto` builds `gold/loan_snapshots/release=<t>` for the release's quarter-end month and refreshes `gold/loan_outcomes` for the four releases before it (~15 min) | Runs after the manifest — this is the step that was manual before D7 | `record_gold_auto` logs the snapshot rows; `gold/loan_snapshots/release=<t>/` exists |
| 6 | The risk tasks run the release through [model.md Section 9](model.md#9-pipeline-and-notebooks): `rules_and_tiers` (flags and tiers), `retrain_model` (refit, champion check, order checks; skips itself when the registry already has the release's row), `score_trouble_loans`, `build_watchlist` (also `list_movement`), `fairness_report` (the release, then the four releases before it again, since gold just refreshed their outcomes). Durations not measured yet: the first run records them here | Each after the one before it ([`risk_tasks.py`](../pipeline/src/loansight/risk_tasks.py)) | `gold/fairness_report/release=<t>/` exists; the registry has the release's row |
| 7 | `export_serving` rebuilds the serving file for every served release, checks it against `SERVING_TABLES`, uploads `serving/<t>/loansight.duckdb`, then writes `serving/{release}/pointer.json` and `serving/staging.json` last and a record under `bronze/_manifests/serving/`, then calls staging's API `POST /serving/reload` when `API_RELOAD_URL` is set (production changes only on [promotion](#promote-a-release-to-production)) (`api_reload.py`); a failed call is logged and the API switches on its timer | After `fairness_report` | `serving/staging.json` names the release and the file's SHA-256 |
| 8 | `rag_refresh` downloads the Fannie Mae guides again, re-embeds only changed passages and syncs the index to `s3://…/loansight/rag/` | `daily_run`, beside step 2 | Task log: `changed`, `embedded`, `reused` |
| 9 | `stop_instance` waits for other work to go quiet (a rescheduled sensor counts as idle), then stops the instance | `daily_run`, trigger rule `all_done` | The instance is `stopped` |

Where it differs from the proposal:

| Proposal | As built | Why |
|---|---|---|
| A `weekly_run` controller | `daily_run`, every day | The team moved to a daily check for a new release (PR #99) |
| `watch_glossary` watches the glossary for a new edition | Not built. A new edition is uploaded by hand to `s3://…/loansight/rag/raw/glossary.pdf`; the next `rag_refresh` re-embeds the fields that changed | The glossary's site answers scripts with HTTP 403 ([docs/agents.md](agents.md#guidance-index-rag)) |

## Rerunning a failed task

Every pipeline task can be cleared and rerun safely — each writes to a
temporary location and swaps only after its checks pass, or rewrites its
output whole — with one exception in `daily_run`, marked below. Clear a task
in the Airflow UI (the task's square → Clear), or from the instance shell with
`af tasks clear` ([First run on AWS](#first-run-on-aws), step 9, sets up `af`).

| Task | Safe to rerun? | How | Check |
|---|---|---|---|
| `download_zip` | Yes: every try asks for a fresh signed link | Clear the quarter's mapped task instance | The zip under `bronze/fannie_mae/zip/<release>/` |
| `gate_layout`, `spark_to_silver` | Yes: silver writes to `_tmp` and swaps per quarter only after `dq_silver` passes. When the run already failed for good, `cleanup_local` has deleted every zip: clear the quarter's `download_zip`, `gate_layout` and `spark_to_silver` together | Clear the three task instances in the same run | `silver/_state/fannie_mae/<quarter>.json` |
| `write_manifest` | Yes: rewrites the manifest, the `latest.json` pointer last | Clear it | `manifests/r-<q>.json` |
| `build_gold_auto`, `build_gold` | Yes: gold writes to `gold/_tmp/<t>/` and swaps only after `dq_gold` passes | Clear it, or trigger a fresh param run: `af dags trigger fannie_release -r gold-<t> -c '{"release": "<t>"}'` | `gold/loan_snapshots/release=<t>/` |
| `record_gold_auto`, `record_gold` | Yes: reads the gold metrics file | Clear it | Task log: snapshot rows |
| `cleanup_local` | Yes: removing what is already gone does nothing | Clear it | `landing/` and `staging/` empty on the shared volume |
| `rules_and_tiers`, `score_trouble_loans`, `build_watchlist`, `fairness_report` | Yes: each deletes and rewrites its release's partition whole (`build_watchlist` writes `watchlist` and `list_movement`; `fairness_report` also rewrites the four releases before it) | Clear it | The table's `release=<t>/` folder in S3 |
| `retrain_model` | Yes: it skips itself when the registry already has the release's row, so a rerun after a success does nothing. To really retrain, delete that version's `gold/model_registry/<version>.parquet` and `models/<version>/` first | Clear it | The task log: `skipping`, or the new registry row |
| `export_serving` | Yes: it rebuilds the file, checks it against `SERVING_TABLES`, uploads it, and writes `serving/{release}/pointer.json` and `serving/staging.json` last — a failed run leaves the old pointer standing | Clear it | `serving/staging.json` carries the new SHA-256 |
| `rag_refresh` | Yes: an unchanged build uploads nothing; a changed one uploads the pointer last | Clear it | `rag/current.json` in S3 |
| `stop_instance` | Yes: stopping a stopped instance does nothing | Clear it | The instance is `stopped` |
| `run_fannie_release` | **No**: clearing it triggers a second `fannie_release` run | Rerun the failed task inside `fannie_release` instead | — |
| `run_risk_steps` (in `risk_backfill`) | Yes: it skips every release whose `gold/fairness_report/release=<t>/` already exists, so a new trigger resumes where the failed run stopped | Trigger `risk_backfill` again | The task log lists each release as `skipping` or run |
| `fannie_backfill`'s `release_<t>` | Yes: each try triggers a new `fannie_release` run for month `t` (its run id ends in the try number), which rebuilds `t` from the start | To continue a stopped backfill, clear the failed month's task with **Downstream** ticked, so the months after it run too. To fix one month inside the failed `fannie_release` run instead, clear the task there; then the backfill task still shows failed | `gold/loan_snapshots/release=<t>/`; the `release_<t>` tasks after it run |
| `fannie_backfill`'s `load_silver` | Yes: triggers a new detect run, which ends in about a minute when the release is already loaded. Fix a failed silver load inside its `fannie_release` run first ([Backfill](#backfill) says how), then clear this task with **Downstream** | Clear it with **Downstream** ticked | `manifests/latest.json` names the release |
| `fannie_backfill`'s `plan_months`, `stop_instance` | Yes: `plan_months` only reads the manifest; stopping a stopped instance does nothing | Clear it (`plan_months` with **Downstream** ticked) | Its log lists the months |
| `fannie_backfill`'s `risk_steps` | Yes: each try triggers a new `risk_backfill` run, which skips every release whose fairness report exists and so resumes | Clear it | Its `risk_backfill` run is green; `serving/staging.json` names the newest release |

## Environments

Two environments, staging and production, each with its own API container, Streamlit app container, secrets and SQLite file. All four containers run on the API instance (`loansight-api`, [`infra/api.tf`](../infra/api.tf)) behind Caddy, which gets their HTTPS certificates. The apps have no password: anyone with the link can open them, and before anything else a reviewer picks their name from the team list (`[access] reviewers`, below). The browser remembers the pick, so a reopened app goes straight in until the reviewer chooses **Switch reviewer**. Each app calls its environment's API inside the instance, over the Compose network (`http://api-<environment>:8000`), and has no sign-in of its own. What differs between them: [Architecture: Environments](architecture.md#environments-staging-and-production).

| Environment | URLs | Deploys from | Runs on |
|---|---|---|---|
| Staging | API `https://staging-api.98-91-144-139.sslip.io` (Elastic IP 98.91.144.139, `terraform output api_urls`, Dec 13 2026), app `https://staging-app.98-91-144-139.sslip.io` (`terraform output app_urls`), [API spec](https://loansight-api-docs-staging.vercel.app), [Codelab](https://loansight-codelab-staging.vercel.app) | Every merge to `staging` | `api-staging` and `app-staging` on the API instance; Vercel |
| Production | API `https://api.98-91-144-139.sslip.io`, app `https://app.98-91-144-139.sslip.io`, [API spec](https://loansight-api-docs.vercel.app), [Codelab](https://loansight-codelab.vercel.app) | Every merge to `main`, after an approval | `api-production` and `app-production` on the API instance; Vercel |

The app URLs are what Terraform computes from the Elastic IP; they answer once the instance has been rebuilt with the app ([Set up deploys](#set-up-deploys-once), step 1). Until the new staging app is confirmed working, the Streamlit Community Cloud apps `loansight-staging` and `loansight` keep running; turning them off is Dany's call.

### API instance memory

The API instance is a t3.medium with 4 GiB. Each container has a Compose memory limit, set in Terraform (`api_container_memory`, `app_container_memory` in [`infra/variables.tf`](../infra/variables.tf)): a container that passes it is killed and restarted, and the others keep running. The limits add up to 4 GiB (2 × 1536 MiB + 2 × 512 MiB), more than the instance has left after the OS, Docker and Caddy, so what matters is what the containers really use.

| Container | Limit | Measured use | Measured on | Date |
|---|---|---|---|---|
| One app container, idle | 512 MiB | 53 MiB | Local Docker Desktop: the app image built from the U2 working copy of `app/`, calling an API on the serving fixture | Dec 14 2026 |
| One app container, after one session on each of the 8 pages in turn | 512 MiB | 145 MiB | The same | Dec 14 2026 |
| One app container, 10 sessions at once (headless Chrome on 8 pages), peak | 512 MiB | 166 MiB, not killed | The same | Dec 14 2026 |
| On the instance, staging only and idle: `app-staging`, `api-staging`, `caddy`; the instance | 512 MiB / 1536 MiB / none; 3,832 MiB total | 52 MiB / 404 MiB / 18 MiB; 1,130 MiB used, 2,701 MiB available; nothing killed | `loansight-api` (`i-0586651d0bee8982f`), `docker stats` and `free -m` through SSM. No production containers yet (no production images), and the API had no serving file loaded (`/health` `down`) | Dec 14 2026 |
| On the instance, staging only and idle, with the first real serving file loaded (1.52 GB, 18 releases, from `risk-backfill-4`): `api-staging`, `app-staging`, `caddy`; the instance; its disk | 1536 MiB / 512 MiB / none; 3,832 MiB total; 29 GB | 561 MiB / 52 MiB / 54 MiB; 1,208 MiB used, 2,623 MiB available; 12 GB used (43%) | `loansight-api`, the same commands plus `df -h /`, after `/health` turned `ok` for 2026-06 at 05:57 UTC. Before the DuckDB caps below: opening the file added about 160 MiB, because DuckDB reads the file's pages from disk as queries need them, not all at once | Dec 15 2026 |
| All four containers with a serving file loaded and the app in use | 1536 / 1536 / 512 / 512 MiB | _Not measured yet: measure as below once production is deployed (the pipeline has written the serving pointers since Dec 15 2026)_ | `loansight-api` | _[pending]_ |

The app took about 170 MiB at most in these runs, so its 512 MiB limit leaves room for more sessions. On the instance, staging alone used 1.2 GiB of 3.7 GiB with the API idle and the real serving file loaded, leaving 2.6 GiB; whether all four fit once production runs too and the app is in use is still to be measured.

**The serving file doesn't have to fit in memory.** The API downloads it to disk and opens it read-only, and DuckDB brings in only the pages a query reads. What has to fit is DuckDB's cache, which DuckDB sizes from the machine's memory, not the container's, unless it is told otherwise. So every DuckDB connection in the API container is capped (settings in [`api/README.md`](../api/README.md#settings)):

| Connection | Cap | Threads |
|---|---|---|
| The serving file (`serving.py`) | `LOANSIGHT_DUCKDB_MEMORY_LIMIT`, 512 MB | `LOANSIGHT_DUCKDB_THREADS`, 2 |
| Each read of gold or silver in S3, for a loan off the list (`gold.py`, `silver.py`) | `LOANSIGHT_LAKE_DUCKDB_MEMORY_LIMIT`, 256 MB | 2 |
| The agents' MCP server (`ai/loansight_ai/mcp_server/engine.py`) | `duckdb_memory_limit` in `ai/`, 256 MB | 2 |

With the 404 MiB the API used before any file was loaded, the caps add up to about 1.4 GiB, under the container's 1536 MiB. During a refresh the old and the new file are both open for a moment, but the new one runs only the small checks before the switch. The file grows by about 85 MB a release (1.52 GB over 18 releases); that takes disk, not memory, and the cache directory keeps only the live file and the one being loaded. If the instance's free memory falls under about 300 MiB, or a container is killed (`OOMKilled` is `true`), move to a t3.large (8 GiB, about twice the price) with `api_instance_type`, rather than lowering the API's limit.

1. **Laptop.** After the rebuild and the first app deploy, open a few app pages and ask one question on Ask LoanSight, then read the use of each container and the instance's free memory.

   ```bash
   aws ssm send-command --instance-ids "$(terraform -chdir=infra output -raw api_instance_id)" --document-name AWS-RunShellScript --parameters 'commands=["docker stats --no-stream --format \"{{.Name}} {{.MemUsage}}\"; free -m; for c in $(docker ps -q); do docker inspect -f \"{{.Name}} OOMKilled={{.State.OOMKilled}} restarts={{.RestartCount}}\" $c; done"]' --query Command.CommandId --output text
   ```

2. **Laptop.** Print its output, with the ID the last command printed.

   ```bash
   aws ssm get-command-invocation --instance-id "$(terraform -chdir=infra output -raw api_instance_id)" --command-id <command ID> --query StandardOutputContent --output text
   ```

3. **Docs.** Put the numbers and the date in the last row of the table above.

## Promote a release to production

Production serves only a release someone has promoted. Every build (a daily run or a backfill step) writes its serving file and points staging at it (`serving/staging.json`). Production keeps its own copy of the data and its own pointer (`serving/production.json`, under `loansight/production/`) until you promote a build.

1. **Check the build on staging.** `serving/<release>/pointer.json` exists in the bucket (or `serving/staging.json` names the release), and the staging app and API work on it.
2. **Promote.** In the Airflow UI, trigger `promote_serving` with `release` set to the quarter-end month (e.g. `2026-06`). The run:
   - copies gold and silver from staging to `loansight/production/` on S3's side. Only objects that are new or changed are copied; nothing is deleted, so releases production already lists stay. It is a copy inside S3, not a download, and takes minutes for the current size (about 14 GB across about 1,500 objects);
   - copies the release's serving file to `loansight/production/serving/`;
   - writes `loansight/production/serving/production.json` last, so production never names a file that isn't there;
   - asks production's API to reload (`API_RELOAD_PRODUCTION_URL`). A failed reload only means production switches on its 15-minute timer.
3. **Check.** `curl -s -H "X-API-Key: <production LOANSIGHT_API_KEY>" https://api.98-91-144-139.sslip.io/releases` lists the release with `is_live` true.

Promoting an older release is the same run with its month. The DAG refuses a release that was never built and a pointer that names another release. Staging's daily runs write only to the shared `loansight/` folder, so production sees nothing from them until a promotion.

### Setting up production's own copy (once)

Staging and production used to read one lake. This change gives production its own folder, and the first promotion fills it. The order matters so neither API is left without a file:

1. **Pipeline.** Deploy this change (`pipeline/`) so the DAG `promote_serving` exists. Run `Deploy` on `staging` afterwards with no `api_tag`, so staging's API reads `staging.json`. Until step 4, the production API keeps reading the old `current.json`, which nothing updates any more; it still works, but it's stale.
2. **Laptop.** Copy the pointer that is live today to `staging.json`, because builds before this change only wrote `current.json`:

   ```bash
   aws s3 cp s3://damg7245-codeofduty3/loansight/serving/current.json s3://damg7245-codeofduty3/loansight/serving/staging.json
   ```

3. **Laptop.** Set the production reload URL and key for the pipeline. The key is production's `LOANSIGHT_API_KEY`: type it at the prompt.

   ```bash
   aws ssm put-parameter --name /loansight/pipeline/API_RELOAD_PRODUCTION_URL --type String --overwrite --value "https://api.98-91-144-139.sslip.io/serving/reload"
   printf 'API_RELOAD_PRODUCTION_KEY: '; read -rs V; echo; aws ssm put-parameter --name /loansight/pipeline/API_RELOAD_PRODUCTION_KEY --type SecureString --overwrite --value "$V"; unset V
   ```

4. **Airflow.** Trigger `promote_serving` with `release` set to the release `current.json` names today (e.g. `2026-06`). The first run copies gold, silver and the serving file into `loansight/production/`, then writes `production.json`. It takes minutes; check the task log for the copy counts.
5. **The API instance.** Point each environment at its own folders: the setup step in [Set up deploys](#set-up-deploys-once) rewrites `/opt/loansight/production.env` and `staging.env` from [`infra/templates/api-cloud-init.sh.tftpl`](../infra/templates/api-cloud-init.sh.tftpl), so run it again. Production then reads `loansight/production/` and `production.json`; staging reads `loansight/` and `staging.json`.
6. **GitHub.** Production runs what `main` holds, so restart it with `Deploy` on `main` and no `api_tag` (approve the deployment). That needs this change and the release PR merged to `main` first. Then check that `/releases` on production lists the release.

Once both environments run on their own files, delete `serving/current.json`.

## Deploy

A merge deploys its environment with no manual steps: the [`Deploy`](../.github/workflows/deploy.yml) workflow builds what changed. A merge to `main` waits for an approval in the `production` GitHub environment before its API and app jobs run; when both are waiting, one approval covers both. The two jobs run side by side, and `start.sh` takes a lock on the instance, so their containers start one after the other.

| Part | When it deploys | How |
|---|---|---|
| API | `api/`, `common/`, `ai/loansight_ai/`, `ai/pyproject.toml`, `ai/requirements.lock` or `deploy.yml` changed | The `api` job builds [`api/Dockerfile`](../api/Dockerfile), pushes `loansight-api:<environment>-<commit>` (for example `staging-<full commit SHA>`) and `loansight-api:<environment>` to ECR, then runs `/opt/loansight/start.sh <environment> <environment>-<commit>` on the API instance through SSM. `start.sh` writes the secrets from Parameter Store, pulls the image and waits up to 3 minutes for its health check ([`api/scripts/healthcheck.py`](../api/scripts/healthcheck.py)): the container is healthy when `/health` answers 200 or 503. If it doesn't become healthy, `start.sh` starts the previous image again and the job fails. Last, the job calls `/health` over HTTPS and puts the answer in its summary; `down` (503, no serving file yet) passes with a warning, any other answer or none fails the job |
| Streamlit app | `app/`, `.dockerignore` or `deploy.yml` changed | The `app` job builds [`app/Dockerfile`](../app/Dockerfile), pushes `loansight-app:<environment>-<commit>` and `loansight-app:<environment>` to ECR, then runs `/opt/loansight/start.sh app-<environment> <environment>-<commit>` on the API instance through SSM. `start.sh` writes the app's `secrets.toml` from Parameter Store ([Secrets](#secrets)), pulls the image, starts a new container and waits up to 3 minutes for its health check (`/_stcore/health`); if it doesn't become healthy, the previous image starts again and the job fails. Last, the job calls `/_stcore/health` over HTTPS, which must answer 200 |
| API spec site | `docs/api/**` changed | The `api-docs` job deploys to Vercel |
| Codelab | `docs/codelab.md`, `docs/codelab/**` or `docs/images/**` changed | The `codelab` job builds with claat and deploys to Vercel |

1. **GitHub.** Merge the PR into `staging`, or the release PR into `main`.
2. **GitHub.** For `main`: open the `Deploy` run and approve the `production` deployment (**Review deployments**).
3. **Check.** The `Deploy` run is green. Its summary shows the image tag and the `/health` answer: `ok`, or `degraded` when S3, SQLite or the LLM keys have a problem. A warning that the API is `down` means it runs but has no serving file in S3 yet: the deploy worked, and the API serves data once its pointer exists: `export_serving` writes staging's `serving/staging.json`, and `promote_serving` writes production's `serving/production.json`. From a laptop:

   ```bash
   curl -s https://staging-api.98-91-144-139.sslip.io/health
   ```

For the app, the summary shows the image tag and the health answer. From a laptop, `curl -s https://staging-app.98-91-144-139.sslip.io/_stcore/health` prints `ok`; the app opens with no password.

**If the API or app job fails:** its "Start the new image" step prints `start.sh`'s output. The usual causes are a missing `LOANSIGHT_API_KEY` ([Secrets](#secrets)), and a container that doesn't become healthy, which means `/health` didn't answer 200 or 503 within 3 minutes: the API crashed on startup or hangs. The previous image keeps running. Read the container's log in CloudWatch (`/loansight/api`, stream `api-staging`, `api-production`, `app-staging` or `app-production`; [Read the logs](#read-the-logs)). An app job that fails with `usage: start.sh` ran on an instance that hasn't been rebuilt since the app moved there ([Set up deploys](#set-up-deploys-once), step 1).

**A shell on the API instance**, to look around when the logs aren't enough: anyone in `loansight-developers` can open one with Session Manager. The shell can use `sudo`, and production runs there, so use it to look and debug; change what runs there with a PR and a deploy, not by hand.

```bash
aws ssm start-session --target "$(aws ec2 describe-instances --filters Name=tag:Name,Values=loansight-api Name=instance-state-name,Values=running --query 'Reservations[].Instances[].InstanceId' --output text)"
```

### Set up deploys (once)

An admin does this once, and step 1 again for any change to the instance's files (`infra/templates/api-cloud-init.sh.tftpl`): the instance writes them on its first boot only. You need admin credentials (`aws login`) and admin rights on the GitHub repository. An instance set up before the Streamlit app moved there needs steps 1, 3 (`APP_URL`), 5, 6 and the checks; the rest is already done.

1. **Laptop.** Apply Terraform and rebuild the API instance, so its first boot installs `start.sh`, the Compose file with the app containers, the Caddyfile and the `loansight-api` service. The Elastic IP and the URLs stay the same.

   ```bash
   cd infra && terraform apply -replace=aws_instance.api
   ```

   The rebuild deletes the SQLite files (reviews, LLM call log) on the old instance. On the new instance each API restores the newest copy from `backups/<environment>/` when it starts ([Backups and restore](#backups-and-restore)); every review is in it, only LLM calls logged since the last copy are not. An instance whose `<environment>.env` has no `LOANSIGHT_BACKUP_ROOT` (set up before P2's backups) has made no copies, so copy its files to S3 by hand before the rebuild:

   ```bash
   aws ssm send-command --instance-ids "$(terraform -chdir=infra output -raw api_instance_id)" --document-name AWS-RunShellScript --parameters 'commands=["tar -C /opt/loansight -czf /tmp/api-data.tgz data && /snap/bin/aws s3 cp /tmp/api-data.tgz s3://damg7245-codeofduty3/loansight/backups/manual/api-data-before-rebuild.tgz"]' --query Command.CommandId --output text
   ```

   And after the rebuild, put them back:

   ```bash
   aws ssm send-command --instance-ids "$(terraform -chdir=infra output -raw api_instance_id)" --document-name AWS-RunShellScript --parameters 'commands=["cd /opt/loansight && /snap/bin/aws s3 cp s3://damg7245-codeofduty3/loansight/backups/manual/api-data-before-rebuild.tgz /tmp/api-data.tgz && docker compose stop api-production api-staging && tar -xzf /tmp/api-data.tgz && chown -R 10001:10001 data && ./start.sh"]' --query Command.CommandId --output text
   ```

2. **Laptop.** Set the repository variables the `api` job reads.

   ```bash
   gh variable set AWS_DEPLOY_ROLE_ARN --body "$(terraform -chdir=infra output -raw github_deploy_role_arn)"
   ```

   ```bash
   gh variable set API_INSTANCE_ID --body "$(terraform -chdir=infra output -raw api_instance_id)"
   ```

3. **Laptop.** Create the two GitHub environments. `staging` accepts deploys from `staging` only, `production` from `main` only, after your approval. Then set each one's `API_URL`, which the job uses to check `/health`.

   ```bash
   gh api -X PUT repos/codeofduty3/loansight/environments/staging -F "deployment_branch_policy[protected_branches]=false" -F "deployment_branch_policy[custom_branch_policies]=true" && gh api -X POST repos/codeofduty3/loansight/environments/staging/deployment-branch-policies -f name=staging
   ```

   ```bash
   gh api -X PUT repos/codeofduty3/loansight/environments/production -F "reviewers[][type]=User" -F "reviewers[][id]=$(gh api user -q .id)" -F "deployment_branch_policy[protected_branches]=false" -F "deployment_branch_policy[custom_branch_policies]=true" && gh api -X POST repos/codeofduty3/loansight/environments/production/deployment-branch-policies -f name=main
   ```

   ```bash
   gh variable set API_URL --env staging --body "$(terraform -chdir=infra output -json api_urls | jq -r .staging)"
   ```

   ```bash
   gh variable set API_URL --env production --body "$(terraform -chdir=infra output -json api_urls | jq -r .production)"
   ```

   And each one's `APP_URL`, which the app job uses to check `/_stcore/health`:

   ```bash
   gh variable set APP_URL --env staging --body "$(terraform -chdir=infra output -json app_urls | jq -r .staging)"
   ```

   ```bash
   gh variable set APP_URL --env production --body "$(terraform -chdir=infra output -json app_urls | jq -r .production)"
   ```

4. **Laptop.** Set each environment's API secrets in Parameter Store ([Secrets](#secrets)).
5. **Laptop.** Set each app's reviewer list ([Secrets](#secrets), "The team's reviewer list"). Until it is set, the app shows a message and does not open. The app needs no other secret: `start.sh` gives it its API's URL and key.
6. **GitHub.** Run the `Deploy` workflow on `staging` (**Actions**, **Deploy**, **Run workflow**).
7. **Check.** The `api` and `app` jobs are green, `/health` on the staging API URL answers, and the staging app URL shows the app with no password. On the instance, `sudo journalctl -u loansight-api -n 20 --no-pager` shows `api-staging: running` and `app-staging: running` with their images.
8. **Check.** Measure the memory ([API instance memory](#api-instance-memory)).
9. **Streamlit Community Cloud.** Once the staging app on the instance works, Dany decides when to delete the `loansight-staging` and `loansight` apps there.

## Rollback

Go back to an earlier API or app image when a deploy works but the new version misbehaves. ECR keeps the last 10 `loansight-api` images and the last 10 `loansight-app` images, from both environments ([`infra/ecr.tf`](../infra/ecr.tf)), each tagged `<environment>-<commit>`. An environment only goes back to an image built for it: the job refuses an `api_tag` or `app_tag` that isn't `<environment>-<full commit SHA>`, or whose commit isn't on the environment's branch. So production can't be rolled back onto an image a staging job built. A deploy whose container fails its health check already goes back by itself ([Deploy](#deploy)).

1. **Laptop.** Find the commit of the image to go back to: the last green `Deploy` run before the bad one. Its summary names the tag.

   ```bash
   gh run list --workflow deploy.yml --branch staging --status success --limit 5
   ```

2. **GitHub.** Run the `Deploy` workflow on the environment's branch (`staging` or `main`) with `api_tag` set to that tag for the API, `app_tag` for the app, or both. It redeploys the image without building; with only one tag set, only that part is deployed. For `main`, approve the deployment.

   ```bash
   gh workflow run deploy.yml --ref staging -f api_tag=staging-<full commit SHA>
   ```

   For the app: `-f app_tag=staging-<full commit SHA>`.

   For production: `--ref main -f api_tag=production-<full commit SHA>`.

3. **Check.** The run is green and its summary shows `loansight-api:<environment>-<commit>` or `loansight-app:<environment>-<commit>`. The next merge deploys the new commit as usual, so revert the bad change before then.

## Secrets

Every secret, who uses it and where it is set. The API's secrets live in SSM Parameter Store, one parameter per environment variable, under `/loansight/api/<environment>/`, and the Streamlit app's under `/loansight/app/<environment>/` ([`infra/parameters.tf`](../infra/parameters.tf)). Set a value once: it stays until it is changed or deleted. `start.sh` reads them again on every boot and every deploy and writes `/opt/loansight/<environment>.secrets.env` (readable by root only), which Compose passes to that environment's container after `<environment>.env`. For the app it writes `/opt/loansight/app/<environment>/secrets.toml` (readable by the app's user only), mounted read-only in the app container: `api_url` is `http://api-<environment>:8000`, `api_key` that environment's `LOANSIGHT_API_KEY`, so the key never leaves the instance. A parameter `/loansight/app/<environment>/<table>/<key>` adds `<key>` to `[<table>]` there; `analyst_email` is refused, so a reviewer can only be a name on the team list. The values never pass through Terraform or GitHub. You need to be in `loansight-developers`.

| Secret | Used by | Where it's set | How to rotate |
|---|---|---|---|
| `LOANSIGHT_API_KEY` | The API (`X-API-Key` on every endpoint except `/health`); the Streamlit app sends it | Parameter Store `/loansight/api/<environment>/LOANSIGHT_API_KEY` (`SecureString`); `start.sh` also writes it into the app's `secrets.toml` as `api_key` | New value in Parameter Store, then restart the environment (step 3 below): the API and the app get it together |
| `OPENAI_API_KEY` | The agents behind `/ask` and `/explain` (default provider, `gpt-6-luna`) | Parameter Store `/loansight/api/<environment>/OPENAI_API_KEY` (`SecureString`) | New key in the OpenAI platform console, then Parameter Store and restart |
| `GROQ_API_KEY` | The agents behind `/ask` and `/explain` (alternative provider, `gpt-oss`) | Parameter Store `/loansight/api/<environment>/GROQ_API_KEY` (`SecureString`) | New key in the Groq console, then Parameter Store and restart |
| `OPENROUTER_API_KEY` | The agents (fallback provider) | Parameter Store `/loansight/api/<environment>/OPENROUTER_API_KEY` (`SecureString`) | New key in OpenRouter, then Parameter Store and restart |
| `access/reviewers` | The Streamlit app: the names on the sign-in step, each with its email (`[access] reviewers`) | Parameter Store `/loansight/app/<environment>/access/reviewers` (`String`) | "The team's reviewer list" below |
| `api_url`, `api_key` | The Streamlit app | Written by `start.sh` into `/opt/loansight/app/<environment>/secrets.toml`; `api_key` is `LOANSIGHT_API_KEY` | Change `LOANSIGHT_API_KEY` |
| `FANNIE_CLIENT_ID`, `FANNIE_CLIENT_SECRET`, `AIRFLOW_JWT_SECRET` | The pipeline | Parameter Store `/loansight/pipeline/` | [Pipeline settings](#pipeline-settings) |
| `API_RELOAD_KEY`, `API_RELOAD_PRODUCTION_KEY` | The pipeline, to call staging's and production's `/serving/reload` | Parameter Store `/loansight/pipeline/` (`SecureString`), each the matching environment's `LOANSIGHT_API_KEY` | New `LOANSIGHT_API_KEY` for that environment, then Parameter Store and restart it |
| `VERCEL_API_DOCS_TOKEN`, `VERCEL_PROJECT_ID` | `deploy.yml`, API spec job | GitHub repository secrets | New Vercel token scoped to the API docs project, then `gh secret set VERCEL_API_DOCS_TOKEN` |
| `VERCEL_CODELAB_TOKEN`, `VERCEL_CODELAB_PROJECT_ID` | `deploy.yml`, Codelab job | GitHub repository secrets | New Vercel token scoped to the Codelab project, then `gh secret set VERCEL_CODELAB_TOKEN` |
| `VERCEL_ORG_ID` | `deploy.yml`, both Vercel jobs | GitHub repository secret | Changes only with the Vercel team |
| `GROQ_API_KEY` | `llm-eval.yml`, the live run on manual dispatch ([evaluation](evaluation.md#portfolio-analyst-golden-set)); its replay on PRs uses no key | GitHub repository secret | New key in the Groq console, then `gh secret set GROQ_API_KEY` |

GitHub Actions has no AWS keys: it signs in through OIDC as the roles in the repository variables `AWS_DEPLOY_ROLE_ARN`, `AWS_PIPELINE_PUSH_ROLE_ARN` and `AWS_CI_ROLE_ARN` ([`infra/github_oidc.tf`](../infra/github_oidc.tf)). Each environment needs at least `LOANSIGHT_API_KEY`: without it `start.sh` doesn't start that environment's container. Without an LLM key the API still runs, `/health` reports `llm: unavailable` and the agents return their template answers. A parameter can also change any setting from `<environment>.env`, such as `LOANSIGHT_SERVING_REFRESH_SECONDS`. A value can't contain a single quote or a line break.

1. **Laptop.** Set a secret without leaving it in your shell history: type it at the prompt. Use `production` in the name for production.

   ```bash
   for v in LOANSIGHT_API_KEY OPENAI_API_KEY GROQ_API_KEY OPENROUTER_API_KEY; do printf '%s: ' "$v"; read -rs V; echo; [ -n "$V" ] && aws ssm put-parameter --name "/loansight/api/staging/$v" --type SecureString --overwrite --value "$V" --query Version --output text; done; unset V
   ```

   For a new API key, generate one instead of typing it, and keep it to paste into the app's `api_key`:

   ```bash
   aws ssm put-parameter --name /loansight/api/staging/LOANSIGHT_API_KEY --type SecureString --overwrite --value "$(openssl rand -hex 32)" --query Version --output text
   ```

2. **Laptop.** List what is set, without the values.

   ```bash
   aws ssm get-parameters-by-path --path /loansight/api/ --recursive --query 'Parameters[].[Name,Type]' --output table
   ```

3. **GitHub.** Restart the environment so it reads them; the next deploy does the same. Run the `Deploy` workflow on the environment's branch with no `api_tag`: it redeploys the branch's latest commit, and `start.sh` reads the parameters again. Anyone who can push to the repository can do this; for `main`, approve the deployment.

   ```bash
   gh workflow run deploy.yml --ref staging
   ```

   An admin can restart it without a deploy, through SSM:

   ```bash
   aws ssm send-command --instance-ids "$(terraform -chdir=infra output -raw api_instance_id)" --document-name AWS-RunShellScript --parameters 'commands=["/opt/loansight/start.sh staging"]' --query Command.CommandId --output text
   ```

4. **Check.** `/health` on the environment's URL answers `200`, with `llm` `ok` when `OPENAI_API_KEY` or `GROQ_API_KEY` is set, `fallback` with only `OPENROUTER_API_KEY`.

To remove a secret: `aws ssm delete-parameter --name /loansight/api/<environment>/<VAR>`, then restart.

**The team's reviewer list.** The apps have no password and no sign-in of their own. Before the app opens, a reviewer picks their name from the list ("Who is reviewing?"), and each review is recorded under that person's email. The browser remembers the pick in a cookie for a year; **Switch reviewer** in the sidebar clears it and asks again. The list lives in Parameter Store as comma-separated `Name=email` pairs, for example `Dany Sigha=you@example.edu,Kahan Jash=you2@example.edu`; the emails are the API's reviewer field, so they must be real addresses. Use `production` in the name for production.

1. **Laptop.** Set the list. Replace the pairs with the team's names and emails:

   ```bash
   aws ssm put-parameter --name /loansight/app/staging/access/reviewers --type String --overwrite --value "<Name=email,Name=email>" --query Version --output text
   ```

2. **Laptop.** Restart the environment as in step 3 above, or through SSM with `/opt/loansight/start.sh staging`.

3. **Check.** The staging app opens on the "Who is reviewing?" step, and choosing a name and Continue shows **Reviewing as** with its email in the sidebar.

### Which secrets are set

Terraform keeps the record of which parameters exist, not their values. [`infra/parameters.tf`](../infra/parameters.tf) lists every parameter the instances read, with its type, whether it's required and what it's for (`pipeline_parameters`, `api_parameters`, and the four in `logs.tf`). Terraform never imports or writes them: a value imported into Terraform would sit in its state, and the next `apply` would overwrite it. Instead, on every `terraform plan` and `apply` the `parameters` check reads the names and types under `/loansight/` (never the decrypted values) and warns about:

| Warning | Means | Fix |
|---|---|---|
| Required parameters missing from Parameter Store | A required parameter on the list isn't set | Set it as above or in [Pipeline settings](#pipeline-settings) |
| Parameters in Parameter Store that aren't in `infra/parameters.tf` | Someone set a parameter that isn't on the list, such as a leftover `FANNIE_QUARTERS` | Add it to the list in a PR, or delete it |
| Parameters with the wrong type | For example a secret saved as `String` instead of `SecureString` | Delete it and put it again with the listed type |

A warning doesn't stop the apply. A PR that makes the API or the pipeline read a new variable adds it to the list, and to the tables on this page, in the same PR.

Who changed a value, and when: Parameter Store keeps each parameter's last 100 versions, and CloudTrail logs every `PutParameter` and `DeleteParameter` with the user who made it (not the value).

```bash
aws ssm get-parameter-history --name /loansight/api/staging/LOANSIGHT_API_KEY --query 'Parameters[].[Version,LastModifiedDate,LastModifiedUser]' --output table
```

## Backups and restore

Each environment's API keeps its analysts' review decisions and the agents' LLM call log in one SQLite file on the API instance. The API copies that file to S3 after every review and once a night, and a new or rebuilt instance gets the newest copy back when its API starts, so a lost instance loses no reviews. The code is [`api/loansight_api/backup.py`](../api/loansight_api/backup.py); the S3 folder is `LOANSIGHT_BACKUP_ROOT`, set per environment in [`infra/templates/api-cloud-init.sh.tftpl`](../infra/templates/api-cloud-init.sh.tftpl).

| What | When copied | Where | How to restore |
|---|---|---|---|
| The environment's SQLite file, `/opt/loansight/data/<environment>/loansight.sqlite` on the instance: the `reviews` table, and the agents' `llm_calls` and response cache | Right after each review decision is saved (the API answers first, then copies), and every night at 03:00 UTC by a task in the API | `s3://damg7245-codeofduty3/loansight/backups/<environment>/app-<UTC time>.sqlite`, for example `app-20261214T153000.123456Z.sqlite`: one object per copy. The bucket's lifecycle rule deletes copies after 30 days ([`infra/s3.tf`](../infra/s3.tf)) | On its own: when the API starts and the file isn't on the disk, it downloads the newest copy. By hand: the steps below |

How it works:

- **A consistent copy.** The API copies the file with SQLite's backup command to a temporary file beside it, uploads that, and deletes it, so a copy is never half-written while the API writes.
- **Restore only at startup.** With no file on the disk, the API downloads the newest copy before anything opens the file, and `/health` then reports `sqlite: restored` until the next restart. With a file on the disk, S3 is only listed, for `last_backup_at`. While it runs, the API reads and writes only the local file.
- **A failed restore stops the backups.** If S3 can't be listed or read at startup, the API starts with an empty file, logs the error, reports `sqlite: error` (so `/health` is `degraded`) and makes no copies until it restarts, so the newest copy in S3 is never replaced by a nearly empty file. Restart the environment once S3 is reachable (step 2 below).
- **A failed copy keeps the review.** The decision is already saved on the disk; the API logs the error and the next review or the next night copies the file again.
- **`/health`.** `last_backup_at` is the newest copy's time: read from S3 at startup, then each copy's.
- **No folder, no backups.** Without `LOANSIGHT_BACKUP_ROOT` (a laptop, the tests), the API neither copies nor restores.

**Restore by hand**, for example to go back to an older copy after a mistake, or after a failed restore. You need AWS access to the bucket and Session Manager on the instance. The steps use `staging`; use `production` and `api-production` for production.

1. **Laptop.** List the copies, newest last.

   ```bash
   aws s3 ls s3://damg7245-codeofduty3/loansight/backups/staging/ | tail -5
   ```

2. **Laptop.** For the newest copy: stop the environment's API, move its file aside and start it again. The API finds no file and restores the newest copy.

   ```bash
   aws ssm send-command --instance-ids "$(terraform -chdir=infra output -raw api_instance_id)" --document-name AWS-RunShellScript --parameters 'commands=["cd /opt/loansight && docker compose stop api-staging && mv data/staging/loansight.sqlite data/staging/loansight.sqlite.old && ./start.sh staging"]' --query Command.CommandId --output text
   ```

   For an older copy, put it in place of the file instead, with its name from step 1:

   ```bash
   aws ssm send-command --instance-ids "$(terraform -chdir=infra output -raw api_instance_id)" --document-name AWS-RunShellScript --parameters 'commands=["cd /opt/loansight && docker compose stop api-staging && /snap/bin/aws s3 cp s3://damg7245-codeofduty3/loansight/backups/staging/<copy name> data/staging/loansight.sqlite && chown 10001:10001 data/staging/loansight.sqlite && ./start.sh staging"]' --query Command.CommandId --output text
   ```

3. **Check.** `/health` on the environment's API answers `sqlite: restored` after step 2's first command (`ok` after the second, which starts with a file on the disk), and `last_backup_at` is the copy's time. The Confirmed loans page lists the reviews the copy holds. If `sqlite` is `error`, the API couldn't reach S3: check the instance role and S3, then repeat step 2.

   ```bash
   curl -s https://staging-api.98-91-144-139.sslip.io/health
   ```

| Proposal | As built | Why |
|---|---|---|
| Copies at `backups/app-{timestamp}.sqlite` | `backups/<environment>/app-{timestamp}.sqlite` | Staging and production each have their own SQLite file; a folder each keeps one from restoring the other's |
| A nightly cron job on the instance | A task in each environment's API, at 03:00 UTC | Each API copies its own file the same way it does after a review, with nothing to install on the instance, and the task is tested with the API |
| Not specified | A failed restore stops the backups until a restart | Otherwise the next review would upload a nearly empty file as the newest copy, and the next restore would pick it |

## Costs

What LoanSight costs to run, from measured runs at list prices; the detail is in the [token and cost report](cost-report.md). Cost Explorer was not read (the report's author has no `ce:GetCostAndUsage` permission), so there is no billed AWS total here.

| Item | Cost ($) | Period | Source |
|---|---|---|---|
| A full backfill on the processing instance (r6i.2xlarge) | About 7.70 | One run: 15.2 instance-hours, 2026-12-13 | [Backfill run report](backfill-aws-report.md) |
| The processing instance's 150 GB gp3 disk | About 12 | A month | [Backfill run report](backfill-aws-report.md) |
| S3, about 71 GB | About 1.60 | A month, measured 2026-12-13 | [Backfill run report](backfill-aws-report.md) |
| An answered `/ask` on OpenAI | 0.0075 | A request, 2026-12-16 | [Cost per request type](cost-report.md#cost-per-request-type) |
| An `/explain` on `gpt-6-luna` | 0.0013 | A request, 2026-12-18 (not measured on `gpt-6.1-sol`) | [Cost per request type](cost-report.md#cost-per-request-type) |
| Budget alert | 60 | A month; email at 80% ($48) | [`infra/budget.tf`](../infra/budget.tf) |
