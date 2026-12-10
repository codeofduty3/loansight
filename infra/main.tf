# Resources from proposal Section 5.3 (Infrastructure), added in issues I1 and I2:
#   s3.tf          data bucket, public access block, encryption, lifecycle rules
#   ecr.tf         loansight-api repository (keep the last 10 images)
#   api.tf         API instance, Elastic IP, security group (80/443 in), IAM role
#   processing.tf  processing instance, security group (no inbound), IAM role that can stop only itself
#   schedule.tf    EventBridge Scheduler: start the processing instance Mondays 06:00 UTC
#   github_oidc.tf role that GitHub Actions assumes to push images and deploy (no AWS keys in GitHub);
#                  import the OIDC provider and CI role from bootstrap/dvc_access.sh
#   budget.tf      monthly budget with an 80% email alert

data "aws_caller_identity" "current" {}
