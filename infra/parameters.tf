# Pipeline settings and secrets live in SSM Parameter Store under /loansight/pipeline/, one
# parameter per .env variable (for example /loansight/pipeline/FANNIE_CLIENT_SECRET). On every start
# the processing instance writes its .env from the template in the image with these laid over it.
# Terraform holds only the permissions, not the secrets: values written here would sit in plain
# text in the state file. The team sets them with `aws ssm put-parameter` (docs/operations.md). The
# one exception is the four non-secret remote-logging settings, which logs.tf sets.

locals {
  pipeline_parameter_arns = [
    "arn:aws:ssm:${var.region}:${data.aws_caller_identity.current.account_id}:parameter/loansight/pipeline",
    "arn:aws:ssm:${var.region}:${data.aws_caller_identity.current.account_id}:parameter/loansight/pipeline/*",
  ]
}

# The instance reads them. SecureString values use the AWS managed key aws/ssm, whose key policy
# lets any principal in the account decrypt through Parameter Store, so no KMS permission is needed.
data "aws_iam_policy_document" "processing_parameters" {
  statement {
    sid       = "ReadPipelineSettings"
    actions   = ["ssm:GetParametersByPath", "ssm:GetParameters", "ssm:GetParameter"]
    resources = local.pipeline_parameter_arns
  }
}

resource "aws_iam_role_policy" "processing_parameters" {
  name   = "LoansightProcessingParameters"
  role   = aws_iam_role.processing.id
  policy = data.aws_iam_policy_document.processing_parameters.json
}

# The team writes and reads them.
data "aws_iam_policy_document" "developers_parameters" {
  statement {
    sid = "ManagePipelineSettings"
    actions = [
      "ssm:PutParameter",
      "ssm:GetParameter",
      "ssm:GetParameters",
      "ssm:GetParametersByPath",
      "ssm:DeleteParameter",
      "ssm:GetParameterHistory",
    ]
    resources = local.pipeline_parameter_arns
  }
  statement {
    sid       = "ListParameters"
    actions   = ["ssm:DescribeParameters"]
    resources = ["*"]
  }
}

resource "aws_iam_policy" "developers_parameters" {
  name        = "LoansightDevelopersParameters"
  description = "Read and write the pipeline settings under /loansight/pipeline/ in Parameter Store"
  policy      = data.aws_iam_policy_document.developers_parameters.json
}

resource "aws_iam_group_policy_attachment" "developers_parameters" {
  group      = aws_iam_group.developers.name
  policy_arn = aws_iam_policy.developers_parameters.arn
}
