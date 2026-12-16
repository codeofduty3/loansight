# Run the ingestion in AWS (one EC2 server)

> **Superseded on AWS.** Terraform now creates the processing instance, its role and the team's access ([`infra/processing.tf`](../../../infra/processing.tf)); it runs the pipeline image instead of a copy of the code, and you connect with Session Manager, not SSH, as in [Operations: Start, connect and stop](../../../docs/operations.md#start-connect-and-stop). The steps below are the prototype's manual setup, kept for running on another machine.

The whole stack (Airflow + Spark in Docker) runs on one EC2 server. The raw files
download onto the server and go straight to S3, so nothing passes through your PC.
Start the server when you test or run, and stop it afterwards. You pay only for
the hours it runs, plus a little for its disk.

## 1. One-time AWS setup (console)

**a. S3 bucket.** S3 → Create bucket, e.g. `loansight-team10-data`, in `us-east-1`
(use the same region for everything below). Leave "Block all public access" on.

**b. IAM role for the server.**
1. IAM → Policies → Create policy → JSON. Paste `deploy/ec2/iam-policy.json` and
   replace `REPLACE_WITH_BUCKET` (2 places) with your bucket name. Name it
   `loansight-s3-bronze`.
2. IAM → Roles → Create role → Trusted entity: **AWS service → EC2** → attach
   `loansight-s3-bronze` → name it `loansight-ec2-role`.

**c. Launch the server.** EC2 → Launch instance:

| Setting | Value |
|---|---|
| Name | `loansight-ingestion` |
| AMI | **Ubuntu Server 24.04 LTS** (x86_64) |
| Instance type | **t3.xlarge** (4 vCPU, 16 GB) |
| Key pair | Create new → `loansight-key`, type RSA, format **.pem** → save it |
| Network | Security group: allow **SSH (22) from My IP** only. Do not open 8080/8081 (the dev Airflow UI has no login). |
| Storage | **60 GB gp3** |
| Advanced → IAM instance profile | `loansight-ec2-role` |
| Advanced → Metadata response hop limit | **2** (needed so the Docker containers can use the IAM role) |

Launch, then copy the server's **Public IPv4 address**. It changes each time the
server is stopped and started.

## 2. Connect from VS Code (Windows)

1. Move `loansight-key.pem` to `C:\Users\<you>\.ssh\`. Then, in PowerShell, restrict
   it so SSH accepts it:
   ```powershell
   icacls $env:USERPROFILE\.ssh\loansight-key.pem /inheritance:r /grant:r "$($env:USERNAME):R"
   ```
2. Install the VS Code extension **Remote - SSH** (from Microsoft).
3. Press F1 → **Remote-SSH: Open SSH Configuration File** → pick `C:\Users\<you>\.ssh\config` and add:
   ```
   Host loansight
       HostName <PUBLIC_IP>
       User ubuntu
       IdentityFile ~/.ssh/loansight-key.pem
       LocalForward 8080 localhost:8080
       LocalForward 8081 localhost:8081
   ```
4. F1 → **Remote-SSH: Connect to Host…** → `loansight`. VS Code is now working
   *on the server*. Its terminal runs there, and the `LocalForward` lines let you open
   http://localhost:8080 (Airflow) and http://localhost:8081 (Spark) in your
   browser while connected.

## 3. Put the project on the server and start it

In the VS Code terminal (connected to the server):

```bash
# Option 1: from GitHub (recommended; push the project to a private repo first)
git clone https://github.com/<you>/loansight-ingestion.git
# Option 2: drag the unzipped folder from Windows Explorer into VS Code's Explorer panel

cd loansight-ingestion
bash deploy/ec2/setup.sh        # installs Docker and creates .env
nano .env                       # set S3_BUCKET, AWS_DEFAULT_REGION (+ FANNIE_* values)
exit                            # reconnect once so the docker group applies
```

Reconnect, then:

```bash
cd loansight-ingestion
docker compose up -d --build    # first build ~5-10 min
docker compose ps               # wait for apiserver + scheduler "healthy"
```

Open http://localhost:8080. Both DAGs start and check the sources right away.

## 4. Each test session / the final run

1. EC2 → select `loansight-ingestion` → **Instance state → Start**.
2. Update `HostName` in your SSH config with the new public IP, then connect.
3. `cd loansight-ingestion && docker compose up -d`. The containers also restart
   by themselves on boot, so this just makes sure.
4. In Airflow, trigger `hmda_bronze` / `fannie_release` (or wait for the schedule).
   Watch Spark jobs at http://localhost:8081.
5. When done: `docker compose down`, then **Instance state → Stop** in the console.

Safety net against forgetting: `sudo shutdown -h +240` stops the server after
4 hours (an EC2 shutdown means *stop*, not delete).

## Cost

* t3.xlarge: billed per second only while running (us-east-1 on-demand is about $0.17/hour).
* 60 GB disk: billed while the server exists, even when stopped (about $5/month).
* S3 storage for bronze (a few GB): cents per month. EC2 → S3 transfer in the
  same region is free.
* After the final project: **Terminate** the instance (deletes the disk) and
  empty/delete the bucket if no longer needed.

## Troubleshooting

* **`Unable to locate credentials` / `403` from S3**: check the instance has the
  IAM role attached, the policy has your bucket name, and the metadata hop limit is
  2 (EC2 → Actions → Instance settings → Modify instance metadata options).
* **Bucket region error**: `AWS_DEFAULT_REGION` in `.env` must match the bucket's region.
* **Can't connect after a restart**: the public IP changed. Update `HostName`.
