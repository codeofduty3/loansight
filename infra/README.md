# `infra/`: Terraform

**Owners:** Dany (I1: S3, IAM, ECR, API instance, OIDC, budget), Julio (I2: processing instance, EventBridge)

Every AWS resource is defined here, except the DVC access below, which was created before Terraform. The plan of files is in [`main.tf`](main.tf); the resource table is in [`docs/architecture.md`](../docs/architecture.md).

```bash
cd infra
cp terraform.tfvars.example terraform.tfvars
# First time only: the state bucket must exist. If it doesn't yet:
#   aws s3 mb s3://<data bucket> --region us-east-1
terraform init -backend-config="bucket=<data bucket>"
terraform plan
terraform apply
```

CI runs `terraform fmt -check` and `terraform validate` (without the backend) on every PR that touches `infra/`. It never runs `apply`; apply from a laptop with your own AWS credentials, after the PR is merged.

## Created by hand, to import

[`bootstrap/dvc_access.sh`](bootstrap/dvc_access.sh) creates access to the DVC remote `s3://damg7245-codeofduty3/loansight/dvc/` (the test fixture, [`tests/fixtures/README.md`](../tests/fixtures/README.md)) before Terraform exists. An admin runs it once with `aws login`; rerunning it changes nothing that already exists. I1 should import these resources into `github_oidc.tf` and the IAM files, then delete the script:

| Resource | Name | Access |
|---|---|---|
| IAM policy and group | `LoansightDvcPush`, `loansight-dvc-writers` (Kahan, Julio) | List, read and write under `loansight/dvc/`; no delete |
| OIDC identity provider | `token.actions.githubusercontent.com` | Lets GitHub Actions sign in without AWS keys |
| IAM role | `loansight-ci-dvc-read` | Read under `loansight/dvc/`; only workflows in `codeofduty3/loansight` can assume it |
| Repo variable | `AWS_CI_ROLE_ARN` | The role's ARN; CI pulls the fixture when it is set |

The bucket belongs to the course team and also holds another project's public `lantern/` folder; the script doesn't change the bucket policy or anything under `lantern/`.

Never put secrets in `.tf` or `.tfvars` files. API keys for Fannie Mae, FFIEC and the LLM providers are environment variables on the instances (see [`docs/operations.md`](../docs/operations.md)).
