# The processing instance: Airflow and Spark in Docker Compose. No inbound ports; the team connects
# with Session Manager. It holds no code: on every boot the loansight-pipeline service pulls the
# pipeline image from ECR and starts the Compose stack inside it. Stopped except during runs: the
# first boot installs Docker and powers off, and a shutdown from inside stops it, not terminates it.
# Moved here from I2 so the pipeline could be tested on AWS (D2, #14); schedule.tf (I2) starts it daily.

resource "aws_security_group" "processing" {
  name        = "loansight-processing"
  description = "LoanSight processing: no inbound"
  vpc_id      = aws_vpc.main.id
}

# HTTPS for S3, SSM, the Fannie Mae and HMDA APIs and image registries; HTTP for the Ubuntu mirror.
resource "aws_vpc_security_group_egress_rule" "processing" {
  for_each          = toset(["80", "443"])
  security_group_id = aws_security_group.processing.id
  ip_protocol       = "tcp"
  from_port         = tonumber(each.key)
  to_port           = tonumber(each.key)
  cidr_ipv4         = "0.0.0.0/0"
}

resource "aws_iam_role" "processing" {
  name               = "loansight-processing"
  description        = "LoanSight processing instance"
  assume_role_policy = data.aws_iam_policy_document.ec2_trust.json
}

data "aws_iam_policy_document" "processing" {
  # The pipeline checks the bucket with HeadBucket (check_bucket), which needs ListBucket with no prefix.
  statement {
    sid       = "ListDataBucket"
    actions   = ["s3:ListBucket", "s3:GetBucketLocation"]
    resources = [data.aws_s3_bucket.data.arn]
  }
  statement {
    sid       = "ReadWriteData"
    actions   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject", "s3:AbortMultipartUpload", "s3:ListMultipartUploadParts"]
    resources = ["${local.data_root}/*"]
  }
  statement {
    sid       = "NoStateOrDvcWrites"
    effect    = "Deny"
    actions   = ["s3:PutObject", "s3:DeleteObject"]
    resources = ["${local.data_root}/tfstate/*", "${local.dvc_root}/*"]
  }
  statement {
    sid       = "EcrLogin"
    actions   = ["ecr:GetAuthorizationToken"]
    resources = ["*"]
  }
  statement {
    sid       = "EcrPullPipeline"
    actions   = ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer", "ecr:BatchCheckLayerAvailability"]
    resources = [aws_ecr_repository.pipeline.arn]
  }
  statement {
    sid       = "StopOnlyItself"
    actions   = ["ec2:StopInstances"]
    resources = [aws_instance.processing.arn]
  }
}

resource "aws_iam_role_policy" "processing" {
  name   = "LoansightProcessing"
  role   = aws_iam_role.processing.id
  policy = data.aws_iam_policy_document.processing.json
}

resource "aws_iam_role_policy_attachment" "processing_ssm" {
  role       = aws_iam_role.processing.name
  policy_arn = data.aws_iam_policy.ssm_core.arn
}

resource "aws_iam_instance_profile" "processing" {
  name = "loansight-processing"
  role = aws_iam_role.processing.name
}

resource "aws_instance" "processing" {
  ami                                  = data.aws_ssm_parameter.ubuntu_ami.insecure_value
  instance_type                        = var.processing_instance_type
  subnet_id                            = aws_subnet.public.id
  vpc_security_group_ids               = [aws_security_group.processing.id]
  iam_instance_profile                 = aws_iam_instance_profile.processing.name
  instance_initiated_shutdown_behavior = "stop"

  user_data = templatefile("${path.module}/templates/processing-cloud-init.sh.tftpl", {
    ecr_registry = local.ecr_registry
    image_repo   = aws_ecr_repository.pipeline.repository_url
    image_tag    = var.pipeline_image_tag
    region       = var.region
    log_group    = aws_cloudwatch_log_group.this["processing"].name
  })

  root_block_device {
    volume_type = "gp3"
    volume_size = var.processing_disk_gb
    encrypted   = true
  }

  # IMDSv2 only; hop limit 2 so the Airflow and Spark containers can use the instance role.
  metadata_options {
    http_tokens                 = "required"
    http_put_response_hop_limit = 2
  }

  tags = { Name = "loansight-processing" }

  # The first boot installs packages, so the route to the internet must exist first.
  # Docker won't start a container whose log group doesn't exist.
  depends_on = [aws_route_table_association.public, aws_cloudwatch_log_group.this]

  lifecycle {
    ignore_changes = [ami]
  }
}
