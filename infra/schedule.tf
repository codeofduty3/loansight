# EventBridge Scheduler starts the processing instance every day at 06:00 UTC (1:00 AM EST). Daily,
# not weekly as in the proposal: the team moved to a daily check for a new Fannie Mae release. The
# pipeline starts by itself when the instance boots (processing.tf); D7's daily_run stops the
# instance at the end of every run, including the runs that find no new release.
#
# Created off, because before D7 (#19) nothing stopped the instance and each scheduled start would
# have run it all day (about $0.50 an hour). On since Dec 15 2026 (I2, #39), after D7's first
# complete run; processing_schedule_enabled = false turns it off.

resource "aws_iam_role" "scheduler" {
  name               = "loansight-scheduler"
  description        = "EventBridge Scheduler: start the LoanSight processing instance"
  assume_role_policy = data.aws_iam_policy_document.scheduler_trust.json
}

data "aws_iam_policy_document" "scheduler_trust" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["scheduler.amazonaws.com"]
    }
    # Only schedules in this account may use the role.
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [data.aws_caller_identity.current.account_id]
    }
  }
}

# The root disk uses the AWS managed key aws/ebs, whose key policy lets any principal in the
# account use it through EC2, so starting the instance needs no KMS permission.
data "aws_iam_policy_document" "scheduler" {
  statement {
    sid       = "StartOnlyProcessing"
    actions   = ["ec2:StartInstances"]
    resources = [aws_instance.processing.arn]
  }
}

resource "aws_iam_role_policy" "scheduler" {
  name   = "LoansightStartProcessing"
  role   = aws_iam_role.scheduler.id
  policy = data.aws_iam_policy_document.scheduler.json
}

resource "aws_scheduler_schedule" "processing_daily" {
  name                         = "loansight-processing-daily"
  description                  = "Start the LoanSight processing instance; the daily_run DAG stops it"
  schedule_expression          = "cron(0 6 * * ? *)"
  schedule_expression_timezone = "UTC"
  state                        = var.processing_schedule_enabled ? "ENABLED" : "DISABLED"

  flexible_time_window {
    mode = "OFF"
  }

  # The universal target calls EC2 StartInstances directly. Starting a running instance does
  # nothing, so a long manual run isn't disturbed.
  target {
    arn      = "arn:aws:scheduler:::aws-sdk:ec2:startInstances"
    role_arn = aws_iam_role.scheduler.arn
    input    = jsonencode({ InstanceIds = [aws_instance.processing.id] })

    retry_policy {
      maximum_event_age_in_seconds = 3600
      maximum_retry_attempts       = 3
    }
  }
}
