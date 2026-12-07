output "account_id" {
  description = "AWS account the resources are created in."
  value       = data.aws_caller_identity.current.account_id
}
