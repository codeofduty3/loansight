# `infra/`: Terraform

**Owners:** Dany (I1: S3, IAM, ECR, the API and processing instances, OIDC, budget), Julio (I2: EventBridge schedule)

Every AWS resource LoanSight uses is defined here. The file plan is in [`main.tf`](main.tf); the table of resources, with what each is for, is in [Architecture: AWS resources](../docs/architecture.md#aws-resources-terraform).

CI runs `terraform fmt -check`, `terraform validate` (without the backend) and `terraform test` ([`tests/`](tests/), with a mocked AWS provider) on every PR that touches `infra/`. It never runs `apply`: an admin applies from a laptop, after the PR is merged, with their own credentials (`aws login`).

## Apply a change

You need Terraform 1.9 or newer, admin credentials for account 910869613869 and `infra/terraform.tfvars` (copy [`terraform.tfvars.example`](terraform.tfvars.example)).

```bash
cd infra
terraform init -backend-config="bucket=damg7245-codeofduty3"
```

```bash
terraform plan
```

```bash
terraform apply
```

Check: a second `terraform plan` says `No changes`.

## First apply

LoanSight's data, its DVC remote and this Terraform state all live under `loansight/` in the course team's existing bucket, `damg7245-codeofduty3` ([`s3.tf`](s3.tf)). Terraform doesn't create or configure that bucket, so there is nothing to create first.

1. Initialize. The state goes to `loansight/tfstate/loansight.tfstate`.

   ```bash
   terraform init -backend-config="bucket=damg7245-codeofduty3"
   ```

2. Apply. The first apply in this account (Dec 12 2026) also imported the DVC access that was created by hand before Terraform (the OIDC provider, `loansight-ci-dvc-read`, `LoansightDvcPush`, `loansight-dvc-writers` and its members), through a one-time `imports.tf` that was then deleted. In a new account Terraform creates them.

   ```bash
   terraform apply
   ```

3. Set the repository variables CI uses: one to pull the fixture (if it isn't set yet), one to push the pipeline image.

   ```bash
   gh variable set AWS_CI_ROLE_ARN --repo codeofduty3/loansight --body "$(terraform output -raw ci_dvc_read_role_arn)"
   ```

   ```bash
   gh variable set AWS_PIPELINE_PUSH_ROLE_ARN --repo codeofduty3/loansight --body "$(terraform output -raw ci_pipeline_push_role_arn)"
   ```

4. Push the first `staging` pipeline image from an up-to-date `staging` checkout (needs Docker). After this, every merge to `staging` that changes `pipeline/` or `common/` pushes it through [`pipeline-image.yml`](../.github/workflows/pipeline-image.yml). The processing instance pulls it when it is next started.

   ```bash
   make pipeline-image TAG=staging
   ```

Check: `terraform plan` says `No changes`, and `terraform output api_urls` lists the two API hostnames.

## What isn't here

- The bucket `damg7245-codeofduty3` itself. It belongs to the course team and also holds another project's public `lantern/` folder, so its public access settings, encryption and policy stay as they are. Terraform gives roles access to `loansight/` only, and owns the bucket's lifecycle configuration, whose rules are all under `loansight/`: add a rule for another folder in [`s3.tf`](s3.tf), never in the console, or the next apply removes it.
- The IAM users themselves. Terraform manages only their group memberships (`developer_users` in [`variables.tf`](variables.tf)).
- Secrets. Never put them in `.tf` or `.tfvars` files. They go in Parameter Store, set with `aws ssm put-parameter`: the pipeline's under `/loansight/pipeline/` ([Pipeline settings](../docs/operations.md#pipeline-settings)), the API key and the LLM keys under `/loansight/api/<environment>/`, the Streamlit app's password hash under `/loansight/app/<environment>/` ([Secrets](../docs/operations.md#secrets)). Terraform doesn't import or create them, but [`parameters.tf`](parameters.tf) lists every one, and on each `plan` and `apply` its `parameters` check warns about a required parameter that is missing, one that isn't on the list, or one with the wrong type. A PR that reads a new variable adds it to that list. Terraform grants access to them but never holds the values, which would otherwise sit in plain text in its state.
