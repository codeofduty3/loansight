variable "region" {
  description = "AWS region for every resource."
  type        = string
  default     = "us-east-1"
}

variable "environment" {
  description = "Deployment environment tag."
  type        = string
  default     = "production"

  validation {
    condition     = contains(["staging", "production"], var.environment)
    error_message = "environment must be staging or production."
  }
}

variable "data_bucket_name" {
  description = "The one S3 bucket for bronze/, silver/, gold/, serving/, rag/, models/, manifests/, logs/, backups/ and tfstate/."
  type        = string
}

variable "budget_limit_usd" {
  description = "Monthly AWS budget; an email alert goes out at 80%."
  type        = number
  default     = 100
}

variable "alert_email" {
  description = "Where budget alerts go."
  type        = string
}

variable "github_repository" {
  description = "owner/name of the repository whose Actions may deploy through OIDC."
  type        = string
  default     = "codeofduty3/loansight"
}
