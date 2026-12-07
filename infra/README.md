# `infra/`: Terraform

**Owners:** Dany (I1: S3, IAM, ECR, API instance, OIDC, budget), Julio (I2: processing instance, EventBridge)

Every AWS resource is defined here. The plan of files is in [`main.tf`](main.tf); the resource table is in [`docs/architecture.md`](../docs/architecture.md).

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

Never put secrets in `.tf` or `.tfvars` files. API keys for Fannie Mae, FFIEC and the LLM providers are environment variables on the instances (see [`docs/operations.md`](../docs/operations.md)).
