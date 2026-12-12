# `infra/`: Terraform

**Owners:** Dany (I1: S3, IAM, ECR, the API and processing instances, OIDC, budget), Julio (I2: EventBridge schedule)

Every AWS resource LoanSight uses is defined here. The file plan is in [`main.tf`](main.tf); the table of resources, with what each is for, is in [Architecture: AWS resources](../docs/architecture.md#aws-resources-terraform).

CI runs `terraform fmt -check` and `terraform validate` (without the backend) on every PR that touches `infra/`. It never runs `apply`: an admin applies from a laptop, after the PR is merged, with their own credentials (`aws login`).

## Apply a change

You need Terraform 1.9 or newer, admin credentials for account 910869613869 and `infra/terraform.tfvars` (copy [`terraform.tfvars.example`](terraform.tfvars.example)).

```bash
cd infra
terraform init -backend-config="bucket=loansight-team10-data"
```

```bash
terraform plan
```

```bash
terraform apply
```

Check: a second `terraform plan` says `No changes`.

## First apply in a new account

The state is kept in the data bucket itself (`tfstate/loansight.tfstate`), so the bucket has to exist before `terraform init`, and Terraform takes it over with an import.

1. Create the bucket.

   ```bash
   aws s3 mb s3://loansight-team10-data --region us-east-1
   ```

2. Initialize, then import the bucket.

   ```bash
   terraform init -backend-config="bucket=loansight-team10-data"
   ```

   ```bash
   terraform import aws_s3_bucket.data loansight-team10-data
   ```

3. Apply. [`imports.tf`](imports.tf) imports the DVC access that was created by hand before Terraform (the OIDC provider, `loansight-ci-dvc-read`, `LoansightDvcPush`, `loansight-dvc-writers` and its members). In an account where those don't exist, delete `imports.tf` first.

   ```bash
   terraform apply
   ```

4. Set the repository variables CI uses: one to pull the fixture (if it isn't set yet), one to push the pipeline image.

   ```bash
   gh variable set AWS_CI_ROLE_ARN --repo codeofduty3/loansight --body "$(terraform output -raw ci_dvc_read_role_arn)"
   ```

   ```bash
   gh variable set AWS_PIPELINE_PUSH_ROLE_ARN --repo codeofduty3/loansight --body "$(terraform output -raw ci_pipeline_push_role_arn)"
   ```

5. Push the first `staging` pipeline image from an up-to-date `staging` checkout (needs Docker). After this, every merge to `staging` that changes `pipeline/` or `common/` pushes it through [`pipeline-image.yml`](../.github/workflows/pipeline-image.yml). The processing instance pulls it when it is next started.

   ```bash
   make pipeline-image TAG=staging
   ```

Check: `terraform plan` says `No changes`, and `terraform output api_urls` lists the two API hostnames.

## What isn't here

- The DVC bucket `damg7245-codeofduty3` belongs to the course team and also holds another project's public `lantern/` folder. Terraform manages only the IAM access to `loansight/dvc/` in it, never the bucket or its policy.
- The IAM users themselves. Terraform manages only their group memberships (`developer_users` in [`variables.tf`](variables.tf)).
- Secrets. Never put them in `.tf` or `.tfvars` files. The API key and the LLM keys reach the API instance through `deploy.yml` (I3); the Fannie Mae keys go in `/opt/loansight/pipeline/.env` on the processing instance (see [`docs/operations.md`](../docs/operations.md)).
- The Streamlit apps, set up in Streamlit Community Cloud.
