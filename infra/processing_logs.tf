# The processing instance's CloudWatch agent: it sends start.log and cloud-init's output to
# /loansight/processing. Two Systems Manager associations keep it installed and configured on the
# instance, including one built before this was in Terraform (cloud-init installs it only on first
# boot). Each association runs when the instance is online, so a stopped instance waits for its next
# start; the schedule re-checks it every 30 minutes.

resource "aws_ssm_parameter" "processing_agent_config" {
  name = "/loansight/agent/processing"
  type = "String"
  value = jsonencode({
    logs = {
      logs_collected = {
        files = {
          collect_list = [
            {
              file_path       = "/var/log/loansight/start.log"
              log_group_name  = aws_cloudwatch_log_group.this["processing"].name
              log_stream_name = "{instance_id}/start"
            },
            {
              file_path       = "/var/log/cloud-init-output.log"
              log_group_name  = aws_cloudwatch_log_group.this["processing"].name
              log_stream_name = "{instance_id}/cloud-init"
            },
          ]
        }
      }
    }
  })
}

# Installs the CloudWatch agent package if it is missing; a no-op when it is already installed.
resource "aws_ssm_association" "processing_agent_install" {
  name                = "AWS-ConfigureAWSPackage"
  association_name    = "loansight-processing-agent-install"
  schedule_expression = "rate(30 minutes)"

  targets {
    key    = "InstanceIds"
    values = [aws_instance.processing.id]
  }

  parameters = {
    action  = "Install"
    name    = "AmazonCloudWatchAgent"
    version = "latest"
  }
}

# Configures the agent from the parameter above and restarts it when the config changes.
resource "aws_ssm_association" "processing_agent_configure" {
  name                = "AmazonCloudWatch-ManageAgent"
  association_name    = "loansight-processing-agent-configure"
  schedule_expression = "rate(30 minutes)"

  targets {
    key    = "InstanceIds"
    values = [aws_instance.processing.id]
  }

  parameters = {
    action                        = "configure"
    mode                          = "ec2"
    optionalConfigurationSource   = "ssm"
    optionalConfigurationLocation = aws_ssm_parameter.processing_agent_config.name
    optionalRestart               = "yes"
  }

  depends_on = [aws_ssm_association.processing_agent_install]
}
