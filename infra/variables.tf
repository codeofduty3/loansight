variable "region" {
  description = "AWS region for every resource."
  type        = string
  default     = "us-east-1"
}

variable "availability_zone" {
  description = "Zone of the public subnet both instances run in. r6i.2xlarge and t3.medium are offered in us-east-1a."
  type        = string
  default     = "us-east-1a"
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

variable "data_bucket" {
  description = "The course team's existing bucket. LoanSight uses only data_prefix in it; Terraform doesn't manage the bucket itself."
  type        = string
  default     = "damg7245-codeofduty3"
}

variable "data_prefix" {
  description = "LoanSight's folder in data_bucket: bronze/, silver/, gold/, serving/, rag/, models/, manifests/, logs/, backups/, dvc/ and tfstate/ go under it."
  type        = string
  default     = "loansight"
}

variable "budget_limit_usd" {
  description = "Monthly AWS budget in USD; an email alert goes out at 80% ($48 at 60)."
  type        = number
  default     = 60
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

variable "github_oidc_subject_prefix" {
  description = "The repository's immutable OIDC subject (gh api repos/codeofduty3/loansight/actions/oidc/customization/sub). Trust policies accept it and the plain repo:owner/name form."
  type        = string
  default     = "repo:codeofduty3@333109906/loansight@1483809169"
}

variable "api_instance_type" {
  description = "API instance: Caddy, and the API and Streamlit app containers for production and staging."
  type        = string
  default     = "t3.medium"
}

# Compose mem_limit for each container on the API instance: four containers share its memory
# (t3.medium: 4 GiB). Measured use and how these were chosen: docs/operations.md#api-instance-memory.
variable "api_container_memory" {
  description = "Memory limit of each API container (Compose mem_limit, such as 1536m)."
  type        = string
  default     = "1536m"
}

variable "app_container_memory" {
  description = "Memory limit of each Streamlit app container (Compose mem_limit, such as 512m)."
  type        = string
  default     = "512m"
}

variable "processing_instance_type" {
  description = "Processing instance: Airflow and Spark in Docker Compose. Confirmed for the download in D2 (#14)."
  type        = string
  default     = "r6i.2xlarge"
}

variable "processing_disk_gb" {
  description = "Processing instance disk, in GB. Estimated peak about 75 GB before Spark's temporary files: the OS and image (about 8), all 30 zips (16.7, D2) and the two largest quarters unzipped at once (about 50, D2). A disk can grow but never shrink; raise this and apply to grow it (docs/operations.md)."
  type        = number
  default     = 150
}

variable "pipeline_image_tag" {
  description = "Tag of loansight-pipeline the processing instance runs on its first boot (staging: the last merge to staging). Change it on the instance in /opt/loansight/pipeline/image-tag."
  type        = string
  default     = "staging"
}

variable "processing_schedule_enabled" {
  description = "Start the processing instance every day at 06:00 UTC (schedule.tf). On since Dec 15 2026 (I2, #39): D7's daily_run stops the instance after each run. false turns it off, for example while a long manual run needs the instance to itself."
  type        = bool
  default     = true
}

variable "log_retention_days" {
  description = "How long CloudWatch keeps the /loansight/* logs."
  type        = number
  default     = 30
}

variable "api_domain" {
  description = "Domain for the API and app hostnames (api.<domain>, staging-api.<domain>, app.<domain>, staging-app.<domain>). Empty: <ip>.sslip.io, which resolves to the Elastic IP with no DNS setup."
  type        = string
  default     = ""
}

variable "acme_email" {
  description = "Email Let's Encrypt sends certificate notices to. Empty: alert_email."
  type        = string
  default     = ""
}

variable "developer_users" {
  description = "Existing IAM users in loansight-developers (data bucket, processing instance) and loansight-dvc-writers (DVC remote)."
  type        = list(string)
  default     = ["jsepulveda1818", "kahanjash15"]
}
