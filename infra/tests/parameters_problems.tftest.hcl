# The parameters check in parameters.tf, with a mocked AWS provider: no AWS access needed.
# Production's API key and most pipeline settings missing, FANNIE_QUARTERS left over, a secret stored as String.
mock_provider "aws" {
  mock_data "aws_iam_policy" {
    defaults = { arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore" }
  }
  mock_data "aws_iam_policy_document" {
    defaults = { json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}" }
  }
  mock_data "aws_ssm_parameters_by_path" {
    defaults = {
      names = ["/loansight/pipeline/FANNIE_CLIENT_ID", "/loansight/pipeline/FANNIE_QUARTERS", "/loansight/api/staging/LOANSIGHT_API_KEY"]
      types = ["String", "String", "SecureString"]
    }
  }
}

variables {
  alert_email = "a@example.com"
}

run "problems" {
  command         = plan
  expect_failures = [check.parameters]
}
