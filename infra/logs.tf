# CloudWatch log groups. Docker on each instance sends every container's output to its instance's
# group (the awslogs driver, set in /etc/docker/daemon.json by the first-boot scripts), one stream
# per container. Docker keeps only a small capped local copy, so logs never fill a disk.
# Airflow sends its task logs to the airflow-tasks group itself (remote logging, I2): the settings
# that turn it on are the parameters at the end of this file.

locals {
  log_groups = {
    api           = "/loansight/api"           # Caddy, and the production and staging API and app containers
    processing    = "/loansight/processing"    # Airflow, Spark and Postgres containers
    airflow_tasks = "/loansight/airflow-tasks" # one stream per Airflow task try
  }
}

resource "aws_cloudwatch_log_group" "this" {
  for_each          = local.log_groups
  name              = each.value
  retention_in_days = var.log_retention_days
}

# What a role needs to write to a group. Airflow's handler also reads its streams back to show them
# in the UI, and checks that its group exists.
data "aws_iam_policy_document" "api_logs" {
  statement {
    sid       = "WriteApiLogs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogStreams"]
    resources = ["${aws_cloudwatch_log_group.this["api"].arn}:*"]
  }
}

resource "aws_iam_role_policy" "api_logs" {
  name   = "LoansightApiLogs"
  role   = aws_iam_role.api.id
  policy = data.aws_iam_policy_document.api_logs.json
}

data "aws_iam_policy_document" "processing_logs" {
  statement {
    sid     = "WriteProcessingLogs"
    actions = ["logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogStreams", "logs:GetLogEvents"]
    resources = [
      "${aws_cloudwatch_log_group.this["processing"].arn}:*",
      "${aws_cloudwatch_log_group.this["airflow_tasks"].arn}:*",
    ]
  }
  statement {
    sid       = "AirflowChecksItsGroup"
    actions   = ["logs:CreateLogGroup", "logs:DescribeLogGroups"]
    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "processing_logs" {
  name   = "LoansightProcessingLogs"
  role   = aws_iam_role.processing.id
  policy = data.aws_iam_policy_document.processing_logs.json
}

# The team reads every LoanSight log group (console, aws logs tail, Logs Insights).
data "aws_iam_policy_document" "developers_logs" {
  statement {
    sid       = "ListLogGroups"
    actions   = ["logs:DescribeLogGroups"]
    resources = ["*"]
  }
  statement {
    sid = "ReadLoansightLogs"
    actions = [
      "logs:DescribeLogStreams",
      "logs:GetLogEvents",
      "logs:FilterLogEvents",
      "logs:StartQuery",
      "logs:StartLiveTail",
    ]
    resources = [for g in aws_cloudwatch_log_group.this : "${g.arn}:*"]
  }
  statement {
    sid       = "QueryResults"
    actions   = ["logs:GetQueryResults", "logs:StopQuery", "logs:StopLiveTail"]
    resources = ["*"]
  }
}

resource "aws_iam_policy" "developers_logs" {
  name        = "LoansightDevelopersLogs"
  description = "Read the /loansight/* CloudWatch log groups"
  policy      = data.aws_iam_policy_document.developers_logs.json
}

resource "aws_iam_group_policy_attachment" "developers_logs" {
  group      = aws_iam_group.developers.name
  policy_arn = aws_iam_policy.developers_logs.arn
}

# Remote logging for Airflow on the processing instance (I2). These are settings, not secrets, so
# Terraform keeps them; the instance lays every /loansight/pipeline/ parameter over .env on each start
# (parameters.tf), and Compose passes .env to every Airflow container. Only the instance gets them: a
# PC's .env has none, so local task logs stay in pipeline/logs/. aws_default has no keys, so Airflow
# uses the instance role; defining it saves a "connection not found" warning on every upload.
locals {
  airflow_remote_logging = {
    AIRFLOW__LOGGING__REMOTE_LOGGING         = "True"
    AIRFLOW__LOGGING__REMOTE_BASE_LOG_FOLDER = "cloudwatch://${aws_cloudwatch_log_group.this["airflow_tasks"].arn}"
    AIRFLOW__LOGGING__REMOTE_LOG_CONN_ID     = "aws_default"
    AIRFLOW_CONN_AWS_DEFAULT                 = jsonencode({ conn_type = "aws", extra = { region_name = var.region } })
  }
}

resource "aws_ssm_parameter" "airflow_remote_logging" {
  for_each       = local.airflow_remote_logging
  name           = "/loansight/pipeline/${each.key}"
  description    = "Airflow task logs to CloudWatch (infra/logs.tf)"
  type           = "String"
  insecure_value = each.value
}
