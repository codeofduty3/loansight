# The parameters check in parameters.tf, with a mocked AWS provider: no AWS access needed.
# Everything required, the right types, plus optional ones.
mock_provider "aws" {
  mock_data "aws_iam_policy" {
    defaults = { arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore" }
  }
  mock_data "aws_iam_policy_document" {
    defaults = { json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}" }
  }
  mock_data "aws_ssm_parameters_by_path" {
    defaults = {
      names = [
        "/loansight/pipeline/FANNIE_CLIENT_ID", "/loansight/pipeline/FANNIE_CLIENT_SECRET",
        "/loansight/pipeline/AIRFLOW_JWT_SECRET", "/loansight/pipeline/FANNIE_TOKEN_URL",
        "/loansight/pipeline/SPARK_WORKER_CORES", "/loansight/pipeline/SPARK_WORKER_MEMORY",
        "/loansight/pipeline/SPARK_EXECUTOR_CORES", "/loansight/pipeline/SPARK_EXECUTOR_MEMORY",
        "/loansight/pipeline/SPARK_CORES_MAX", "/loansight/pipeline/SPARK_GOLD_CORES_MAX",
        "/loansight/pipeline/AIRFLOW__LOGGING__REMOTE_LOGGING", "/loansight/pipeline/AIRFLOW__LOGGING__REMOTE_BASE_LOG_FOLDER",
        "/loansight/pipeline/AIRFLOW__LOGGING__REMOTE_LOG_CONN_ID", "/loansight/pipeline/AIRFLOW_CONN_AWS_DEFAULT",
        "/loansight/api/staging/LOANSIGHT_API_KEY", "/loansight/api/staging/GROQ_API_KEY",
        "/loansight/api/production/LOANSIGHT_API_KEY", "/loansight/app/staging/access/reviewers",
        "/loansight/app/production/access/reviewers",
      ]

      types = [
        "SecureString", "SecureString", "SecureString", "String",
        "String", "String", "String", "String",
        "String", "String", "String", "String",
        "String", "String", "SecureString", "SecureString",
        "SecureString", "String", "String",
      ]
    }
  }
}

variables {
  alert_email = "a@example.com"
}

run "all_set" {
  command = plan
}
