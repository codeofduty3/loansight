# Resources from proposal Section 5.3 (Infrastructure). The table of what each one is and why is in
# docs/architecture.md (AWS resources).
#   s3.tf          the existing course bucket, looked up; lifecycle rules under loansight/
#   ecr.tf         loansight-api and loansight-pipeline repositories (keep the last 10 images each)
#   network.tf     VPC, public subnet, internet gateway; Ubuntu image, shared EC2 trust and SSM policy
#   api.tf         API instance, Elastic IP, security group (80/443 in), IAM role; Caddy + Compose
#   processing.tf  processing instance (runs the pipeline image), security group (no inbound), IAM role
#                  that can pull the image and stop only itself
#   schedule.tf    (I2) EventBridge Scheduler: start the processing instance Mondays 06:00 UTC
#   github_oidc.tf OIDC provider; CI roles that read the DVC remote and push the pipeline image;
#                  role GitHub Actions deploys the API with
#   iam.tf         groups loansight-dvc-writers and loansight-developers, and their members
#   logs.tf        CloudWatch log groups for both instances and Airflow tasks; who can write and read
#   parameters.tf  who can read and write the pipeline settings in Parameter Store (not the values)
#   budget.tf      monthly budget with an 80% email alert
#   imports.tf     one-time imports of the DVC access created by hand (deleted after the first apply)

data "aws_caller_identity" "current" {}
