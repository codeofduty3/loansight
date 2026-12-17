# The API instance: always on, Caddy (HTTPS) in front of four containers, the API and the Streamlit
# app for production and for staging, one hostname each. The loansight-api service starts them on
# every boot and deploy.yml runs its start.sh through SSM to deploy an image; secrets come from
# Parameter Store (parameters.tf).

resource "aws_eip" "api" {
  domain = "vpc"
  tags   = { Name = "loansight-api" }
}

locals {
  # <ip>.sslip.io resolves to <ip>, so Caddy can get certificates with no DNS records to set up.
  api_base_domain = var.api_domain != "" ? var.api_domain : "${replace(aws_eip.api.public_ip, ".", "-")}.sslip.io"
  api_hosts = {
    production = "api.${local.api_base_domain}"
    staging    = "staging-api.${local.api_base_domain}"
  }
  app_hosts = {
    production = "app.${local.api_base_domain}"
    staging    = "staging-app.${local.api_base_domain}"
  }
  ecr_registry = split("/", aws_ecr_repository.api.repository_url)[0]
}

resource "aws_security_group" "api" {
  name        = "loansight-api"
  description = "LoanSight API: HTTP and HTTPS in (Caddy); no SSH"
  vpc_id      = aws_vpc.main.id
}

resource "aws_vpc_security_group_ingress_rule" "api" {
  for_each          = toset(["80", "443"])
  security_group_id = aws_security_group.api.id
  description       = each.key == "80" ? "HTTP: certificate challenge, redirect to HTTPS" : "HTTPS"
  ip_protocol       = "tcp"
  from_port         = tonumber(each.key)
  to_port           = tonumber(each.key)
  cidr_ipv4         = "0.0.0.0/0"
}

# HTTPS for S3, ECR, SSM, Let's Encrypt and the LLM providers; HTTP for the Ubuntu package mirror.
resource "aws_vpc_security_group_egress_rule" "api" {
  for_each          = toset(["80", "443"])
  security_group_id = aws_security_group.api.id
  ip_protocol       = "tcp"
  from_port         = tonumber(each.key)
  to_port           = tonumber(each.key)
  cidr_ipv4         = "0.0.0.0/0"
}

resource "aws_iam_role" "api" {
  name               = "loansight-api"
  description        = "LoanSight API instance"
  assume_role_policy = data.aws_iam_policy_document.ec2_trust.json
}

data "aws_iam_policy_document" "api" {
  # HeadBucket for /health needs ListBucket on the bucket itself, with no prefix.
  statement {
    sid       = "ListDataBucket"
    actions   = ["s3:ListBucket"]
    resources = [data.aws_s3_bucket.data.arn]
  }
  statement {
    sid     = "ReadServing"
    actions = ["s3:GetObject"]
    resources = [
      "${local.data_root}/serving/*",
      "${local.data_root}/rag/*",
      "${local.data_root}/gold/*",
      # A loan off the list: its 36-month payment history (P2).
      "${local.data_root}/silver/fannie_performance/*",
      # Production's own copy (promote_serving): its serving file, gold and payment history.
      "${local.data_root}/production/serving/*",
      "${local.data_root}/production/gold/*",
      "${local.data_root}/production/silver/fannie_performance/*",
    ]
  }
  statement {
    sid     = "NoHmdaContext"
    effect  = "Deny"
    actions = ["s3:GetObject"]
    resources = [
      "${local.data_root}/gold/hmda_context/*",
      "${local.data_root}/production/gold/hmda_context/*",
    ]
  }
  # Written after each review and nightly, read to restore on startup (P2).
  statement {
    sid       = "Backups"
    actions   = ["s3:GetObject", "s3:PutObject"]
    resources = ["${local.data_root}/backups/*"]
  }
  statement {
    sid       = "EcrLogin"
    actions   = ["ecr:GetAuthorizationToken"]
    resources = ["*"]
  }
  statement {
    sid       = "EcrPullApiAndApp"
    actions   = ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer", "ecr:BatchCheckLayerAvailability"]
    resources = [aws_ecr_repository.api.arn, aws_ecr_repository.app.arn]
  }
}

resource "aws_iam_role_policy" "api" {
  name   = "LoansightApi"
  role   = aws_iam_role.api.id
  policy = data.aws_iam_policy_document.api.json
}

resource "aws_iam_role_policy_attachment" "api_ssm" {
  role       = aws_iam_role.api.name
  policy_arn = data.aws_iam_policy.ssm_core.arn
}

resource "aws_iam_instance_profile" "api" {
  name = "loansight-api"
  role = aws_iam_role.api.name
}

resource "aws_instance" "api" {
  ami                    = data.aws_ssm_parameter.ubuntu_ami.insecure_value
  instance_type          = var.api_instance_type
  subnet_id              = aws_subnet.public.id
  vpc_security_group_ids = [aws_security_group.api.id]
  iam_instance_profile   = aws_iam_instance_profile.api.name

  # Gzipped: EC2 takes at most 16 KB of user data, and the script is over that with the app's
  # parts (tests/test_api_instance.py checks the compressed size). cloud-init unpacks it.
  user_data_base64 = base64gzip(templatefile("${path.module}/templates/api-cloud-init.sh.tftpl", {
    region              = var.region
    ecr_registry        = local.ecr_registry
    ecr_repository      = aws_ecr_repository.api.repository_url
    ecr_app_repository  = aws_ecr_repository.app.repository_url
    bucket              = data.aws_s3_bucket.data.bucket
    data_prefix         = var.data_prefix
    production_host     = local.api_hosts.production
    staging_host        = local.api_hosts.staging
    app_production_host = local.app_hosts.production
    app_staging_host    = local.app_hosts.staging
    api_mem_limit       = var.api_container_memory
    app_mem_limit       = var.app_container_memory
    acme_email          = var.acme_email != "" ? var.acme_email : var.alert_email
    log_group           = aws_cloudwatch_log_group.this["api"].name
  }))

  root_block_device {
    volume_type = "gp3"
    volume_size = 30
    encrypted   = true
  }

  # IMDSv2 only; hop limit 2 so the containers can use the instance role.
  metadata_options {
    http_tokens                 = "required"
    http_put_response_hop_limit = 2
  }

  tags = { Name = "loansight-api" }

  # The first boot installs packages, so the route to the internet must exist first.
  # Docker won't start a container whose log group doesn't exist.
  depends_on = [aws_route_table_association.public, aws_cloudwatch_log_group.this]

  lifecycle {
    # A newer Ubuntu image must not replace a running instance; rebuild it on purpose with -replace.
    ignore_changes = [ami]
  }
}

resource "aws_eip_association" "api" {
  instance_id   = aws_instance.api.id
  allocation_id = aws_eip.api.id
}
