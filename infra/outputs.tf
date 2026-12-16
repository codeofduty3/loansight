output "account_id" {
  description = "AWS account the resources are created in."
  value       = data.aws_caller_identity.current.account_id
}

output "data_root" {
  description = "Where LoanSight's data lives: the course bucket and the loansight/ prefix."
  value       = "s3://${data.aws_s3_bucket.data.bucket}/${var.data_prefix}"
}

output "ecr_repository_url" {
  description = "Where deploy.yml pushes the API image."
  value       = aws_ecr_repository.api.repository_url
}

output "app_repository_url" {
  description = "Where deploy.yml pushes the Streamlit app image."
  value       = aws_ecr_repository.app.repository_url
}

output "pipeline_repository_url" {
  description = "Where the pipeline image is pushed; the processing instance pulls it."
  value       = aws_ecr_repository.pipeline.repository_url
}

output "ci_pipeline_push_role_arn" {
  description = "Role pipeline-image.yml assumes (repository variable AWS_PIPELINE_PUSH_ROLE_ARN)."
  value       = aws_iam_role.ci_pipeline_push.arn
}

output "api_public_ip" {
  description = "The API instance's Elastic IP."
  value       = aws_eip.api.public_ip
}

output "api_urls" {
  description = "The production and staging API, served by Caddy with HTTPS."
  value       = { for env, host in local.api_hosts : env => "https://${host}" }
}

output "app_urls" {
  description = "The production and staging Streamlit apps, served by Caddy with HTTPS. No password; reviewers pick their name in the app."
  value       = { for env, host in local.app_hosts : env => "https://${host}" }
}

output "api_instance_id" {
  description = "The API instance (deploy.yml runs its commands here through SSM)."
  value       = aws_instance.api.id
}

output "processing_instance_id" {
  description = "The processing instance (start it, connect with Session Manager)."
  value       = aws_instance.processing.id
}

output "processing_schedule" {
  description = "The daily start of the processing instance and whether it is on."
  value       = "${aws_scheduler_schedule.processing_daily.name}: ${aws_scheduler_schedule.processing_daily.schedule_expression} UTC, ${aws_scheduler_schedule.processing_daily.state}"
}

output "github_deploy_role_arn" {
  description = "Role deploy.yml assumes through OIDC."
  value       = aws_iam_role.github_deploy.arn
}

output "ci_dvc_read_role_arn" {
  description = "Role CI assumes to pull the fixture (repository variable AWS_CI_ROLE_ARN)."
  value       = aws_iam_role.ci_dvc_read.arn
}
