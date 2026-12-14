# GitHub Actions signs in to AWS through OIDC, so GitHub holds no AWS keys.
# The provider and loansight-ci-dvc-read were first created by hand (bootstrap/dvc_access.sh, since
# deleted) and imported in I1 (#38).

locals {
  oidc_host = "token.actions.githubusercontent.com"
  # Subjects of this repository's workflows, in both forms: the immutable one the repo uses
  # (owner and repo IDs) and the plain name, in case that setting is turned off.
  github_subjects = [var.github_oidc_subject_prefix, "repo:${var.github_repository}"]
}

resource "aws_iam_openid_connect_provider" "github" {
  url            = "https://${local.oidc_host}"
  client_id_list = ["sts.amazonaws.com"]
}

data "aws_iam_policy_document" "github_trust_any" {
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]
    principals {
      type        = "Federated"
      identifiers = [aws_iam_openid_connect_provider.github.arn]
    }
    condition {
      test     = "StringEquals"
      variable = "${local.oidc_host}:aud"
      values   = ["sts.amazonaws.com"]
    }
    condition {
      test     = "StringLike"
      variable = "${local.oidc_host}:sub"
      values   = [for s in local.github_subjects : "${s}:*"]
    }
  }
}

# --- CI: read the DVC remote (the test fixture) --------------------------------------------------

resource "aws_iam_role" "ci_dvc_read" {
  name                 = "loansight-ci-dvc-read"
  description          = "GitHub Actions in ${var.github_repository}: read the DVC remote"
  max_session_duration = 3600
  assume_role_policy   = data.aws_iam_policy_document.github_trust_any.json
}

data "aws_iam_policy_document" "dvc_read" {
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
    sid       = "ReadLoansightDvcObjects"
    actions   = ["s3:GetObject"]
    resources = ["${local.dvc_root}/*"]
  }
}

resource "aws_iam_role_policy" "ci_dvc_read" {
  name   = "LoansightDvcRead"
  role   = aws_iam_role.ci_dvc_read.id
  policy = data.aws_iam_policy_document.dvc_read.json
}

# --- Deploy: push the API and app images and restart the containers (deploy.yml) -------------------

data "aws_iam_policy_document" "github_trust_deploy" {
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]
    principals {
      type        = "Federated"
      identifiers = [aws_iam_openid_connect_provider.github.arn]
    }
    condition {
      test     = "StringEquals"
      variable = "${local.oidc_host}:aud"
      values   = ["sts.amazonaws.com"]
    }
    # Only jobs that run in the staging or production GitHub environment (production needs approval).
    condition {
      test     = "StringLike"
      variable = "${local.oidc_host}:sub"
      values = flatten([for s in local.github_subjects : [
        "${s}:environment:staging",
        "${s}:environment:production",
      ]])
    }
  }
}

resource "aws_iam_role" "github_deploy" {
  name                 = "loansight-github-deploy"
  description          = "GitHub Actions in ${var.github_repository} (staging and production environments): push the API and app images, restart them"
  max_session_duration = 3600
  assume_role_policy   = data.aws_iam_policy_document.github_trust_deploy.json
}

data "aws_iam_policy_document" "github_deploy" {
  statement {
    sid       = "EcrLogin"
    actions   = ["ecr:GetAuthorizationToken"]
    resources = ["*"]
  }
  statement {
    sid = "EcrPushApiAndApp"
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
    resources = [aws_ecr_repository.api.arn, aws_ecr_repository.app.arn]
  }
  statement {
    sid     = "RunDeployOnApiInstance"
    actions = ["ssm:SendCommand"]
    resources = [
      aws_instance.api.arn,
      "arn:aws:ssm:${var.region}::document/AWS-RunShellScript",
    ]
  }
  statement {
    sid       = "ReadCommandResults"
    actions   = ["ssm:GetCommandInvocation", "ssm:ListCommandInvocations"]
    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "github_deploy" {
  name   = "LoansightDeploy"
  role   = aws_iam_role.github_deploy.id
  policy = data.aws_iam_policy_document.github_deploy.json
}

# --- Pipeline image: push loansight-pipeline on merges to staging and main ------------------------

data "aws_iam_policy_document" "github_trust_branches" {
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]
    principals {
      type        = "Federated"
      identifiers = [aws_iam_openid_connect_provider.github.arn]
    }
    condition {
      test     = "StringEquals"
      variable = "${local.oidc_host}:aud"
      values   = ["sts.amazonaws.com"]
    }
    condition {
      test     = "StringLike"
      variable = "${local.oidc_host}:sub"
      values = flatten([for s in local.github_subjects : [
        "${s}:ref:refs/heads/staging",
        "${s}:ref:refs/heads/main",
      ]])
    }
  }
}

resource "aws_iam_role" "ci_pipeline_push" {
  name                 = "loansight-ci-pipeline-push"
  description          = "GitHub Actions in ${var.github_repository} (staging and main): push the pipeline image"
  max_session_duration = 3600
  assume_role_policy   = data.aws_iam_policy_document.github_trust_branches.json
}

data "aws_iam_policy_document" "pipeline_push" {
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
}

resource "aws_iam_role_policy" "ci_pipeline_push" {
  name   = "LoansightPipelinePush"
  role   = aws_iam_role.ci_pipeline_push.id
  policy = data.aws_iam_policy_document.pipeline_push.json
}
