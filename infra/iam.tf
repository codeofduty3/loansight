# Team access. The users are existing IAM users; only their group memberships are managed here.
# LoansightDvcPush and loansight-dvc-writers were first created by hand (bootstrap/dvc_access.sh,
# since deleted) and imported in I1 (#38).

# --- DVC remote: list, read and write (no delete) under loansight/dvc/ ---------------------------

data "aws_iam_policy_document" "dvc_push" {
  statement {
    sid       = "ListLoansightDvc"
    actions   = ["s3:ListBucket"]
    resources = [data.aws_s3_bucket.data.arn]
    condition {
      test     = "StringLike"
      variable = "s3:prefix"
      values   = ["${var.data_prefix}/dvc", "${var.data_prefix}/dvc/*"]
    }
  }
  statement {
    sid       = "ReadWriteLoansightDvcObjects"
    actions   = ["s3:GetObject", "s3:PutObject", "s3:AbortMultipartUpload", "s3:ListMultipartUploadParts"]
    resources = ["${local.dvc_root}/*"]
  }
}

resource "aws_iam_policy" "dvc_push" {
  name        = "LoansightDvcPush"
  description = "LoanSight DVC remote: list, read, write (no delete) under ${var.data_prefix}/dvc/"
  policy      = data.aws_iam_policy_document.dvc_push.json
}

resource "aws_iam_group" "dvc_writers" {
  name = "loansight-dvc-writers"
}

resource "aws_iam_group_policy_attachment" "dvc_writers" {
  group      = aws_iam_group.dvc_writers.name
  policy_arn = aws_iam_policy.dvc_push.arn
}

# --- Developers: the data bucket and the processing instance -------------------------------------

resource "aws_iam_group" "developers" {
  name = "loansight-developers"
}

data "aws_iam_policy_document" "developers" {
  statement {
    sid       = "ListLoansight"
    actions   = ["s3:ListBucket"]
    resources = [data.aws_s3_bucket.data.arn]
    condition {
      test     = "StringLike"
      variable = "s3:prefix"
      values   = local.data_list_prefixes
    }
  }
  statement {
    sid       = "ReadWriteData"
    actions   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject", "s3:AbortMultipartUpload", "s3:ListMultipartUploadParts"]
    resources = ["${local.data_root}/*"]
  }
  # The Terraform state is changed only through Terraform, by an admin; the DVC remote keeps
  # every version a commit may name, so nothing in it is deleted.
  statement {
    sid       = "NoStateWrites"
    effect    = "Deny"
    actions   = ["s3:PutObject", "s3:DeleteObject"]
    resources = ["${local.data_root}/tfstate/*"]
  }
  statement {
    sid       = "NoDvcDeletes"
    effect    = "Deny"
    actions   = ["s3:DeleteObject"]
    resources = ["${local.dvc_root}/*"]
  }
  # Push an image of an unmerged branch to test it on the processing instance (make pipeline-image).
  statement {
    sid       = "EcrLogin"
    actions   = ["ecr:GetAuthorizationToken"]
    resources = ["*"]
  }
  statement {
    sid = "EcrPushPipeline"
    actions = [
      "ecr:BatchCheckLayerAvailability",
      "ecr:BatchGetImage",
      "ecr:CompleteLayerUpload",
      "ecr:DescribeImages",
      "ecr:GetDownloadUrlForLayer",
      "ecr:InitiateLayerUpload",
      "ecr:PutImage",
      "ecr:UploadLayerPart",
    ]
    resources = [aws_ecr_repository.pipeline.arn]
  }
  statement {
    sid       = "SeeInstances"
    actions   = ["ec2:DescribeInstances", "ec2:DescribeInstanceStatus", "ssm:DescribeInstanceInformation", "ssm:DescribeSessions", "ssm:GetConnectionStatus"]
    resources = ["*"]
  }
  statement {
    sid       = "StartStopProcessing"
    actions   = ["ec2:StartInstances", "ec2:StopInstances"]
    resources = [aws_instance.processing.arn]
  }
  # A shell on either instance, or a port forward: on the processing instance to the Airflow (8080)
  # and Spark (8081) UIs. A shell on the API instance can sudo, so it can change production outside
  # deploy.yml: use it to look and debug, and change what runs there through a PR and a deploy.
  statement {
    sid     = "SessionOnInstances"
    actions = ["ssm:StartSession"]
    resources = [
      aws_instance.processing.arn,
      aws_instance.api.arn,
      "arn:aws:ssm:${var.region}::document/AWS-StartPortForwardingSession",
      "arn:aws:ssm:${var.region}:${data.aws_caller_identity.current.account_id}:document/SSM-SessionManagerRunShell",
    ]
  }
  statement {
    sid       = "OwnSessions"
    actions   = ["ssm:TerminateSession", "ssm:ResumeSession"]
    resources = ["arn:aws:ssm:*:*:session/$${aws:username}-*"]
  }
}

# Session Manager now covers the API instance too. The description is left as it was: changing it replaces the policy.
resource "aws_iam_policy" "developers" {
  name        = "LoansightDevelopers"
  description = "LoanSight data under loansight/ (read and write), the processing instance (start, stop, Session Manager), push loansight-pipeline"
  policy      = data.aws_iam_policy_document.developers.json
}

resource "aws_iam_group_policy_attachment" "developers" {
  group      = aws_iam_group.developers.name
  policy_arn = aws_iam_policy.developers.arn
}

# Non-exclusive: groups added outside Terraform are left alone.
resource "aws_iam_user_group_membership" "team" {
  for_each = toset(var.developer_users)
  user     = each.key
  groups   = [aws_iam_group.dvc_writers.name, aws_iam_group.developers.name]
}
