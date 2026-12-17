# Settings and secrets live in SSM Parameter Store, one parameter per environment variable:
# - /loansight/pipeline/<VAR> for the pipeline (for example /loansight/pipeline/FANNIE_CLIENT_SECRET).
#   On every start the processing instance writes its .env from the template in the image with
#   these laid over it.
# - /loansight/api/<environment>/<VAR> for the API, environment staging or production (for example
#   /loansight/api/staging/LOANSIGHT_API_KEY). On every start, and on every deploy, the API instance
#   writes <environment>.secrets.env from them (templates/api-cloud-init.sh.tftpl).
# - /loansight/app/<environment>/<NAME> for the Streamlit app on the same instance: the team's
#   reviewer list ([access] in its secrets.toml).
#   The app's api_key is the API's LOANSIGHT_API_KEY, read from /loansight/api/<environment>/.
# Terraform holds only the permissions, not the secrets: values written here would sit in plain
# text in the state file. The team sets them with `aws ssm put-parameter` (docs/operations.md). The
# one exception is the four non-secret remote-logging settings, which logs.tf sets.

locals {
  parameter_arn_prefix = "arn:aws:ssm:${var.region}:${data.aws_caller_identity.current.account_id}:parameter"
  pipeline_parameter_arns = [
    "${local.parameter_arn_prefix}/loansight/pipeline",
    "${local.parameter_arn_prefix}/loansight/pipeline/*",
  ]
  api_parameter_arns = [
    "${local.parameter_arn_prefix}/loansight/api",
    "${local.parameter_arn_prefix}/loansight/api/*",
  ]
  app_parameter_arns = [
    "${local.parameter_arn_prefix}/loansight/app",
    "${local.parameter_arn_prefix}/loansight/app/*",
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

# The API instance reads both environments' settings, the API's and the app's: it runs the staging
# and production containers of both.
data "aws_iam_policy_document" "api_parameters" {
  statement {
    sid       = "ReadApiSettings"
    actions   = ["ssm:GetParametersByPath", "ssm:GetParameters", "ssm:GetParameter"]
    resources = concat(local.api_parameter_arns, local.app_parameter_arns)
  }
}

resource "aws_iam_role_policy" "api_parameters" {
  name   = "LoansightApiParameters"
  role   = aws_iam_role.api.id
  policy = data.aws_iam_policy_document.api_parameters.json
}

# The team writes and reads them.
data "aws_iam_policy_document" "developers_parameters" {
  statement {
    sid = "ManageSettings"
    actions = [
      "ssm:PutParameter",
      "ssm:GetParameter",
      "ssm:GetParameters",
      "ssm:GetParametersByPath",
      "ssm:DeleteParameter",
      "ssm:GetParameterHistory",
    ]
    resources = concat(local.pipeline_parameter_arns, local.api_parameter_arns, local.app_parameter_arns)
  }
  statement {
    sid       = "ListParameters"
    actions   = ["ssm:DescribeParameters"]
    resources = ["*"]
  }
}

# Covers /loansight/api/ and /loansight/app/ too. The description is left as it was: changing it replaces the policy.
resource "aws_iam_policy" "developers_parameters" {
  name        = "LoansightDevelopersParameters"
  description = "Read and write the pipeline settings under /loansight/pipeline/ in Parameter Store"
  policy      = data.aws_iam_policy_document.developers_parameters.json
}

resource "aws_iam_group_policy_attachment" "developers_parameters" {
  group      = aws_iam_group.developers.name
  policy_arn = aws_iam_policy.developers_parameters.arn
}

# --- The record: every parameter the instances read --------------------------------------------
# Terraform doesn't create, import or change these (logs.tf's four aside): values set here or
# imported would sit in its state, and an imported parameter would be overwritten by the next
# apply. It checks instead. On every plan and apply the check below compares Parameter Store with
# this list and warns about a required parameter that is missing, a parameter that isn't on the
# list, or one with the wrong type. It reads names and types only, never decrypted values.
# A PR that starts reading a new variable adds it here and to docs/operations.md.
locals {
  pipeline_parameters = {
    FANNIE_CLIENT_ID      = { type = "SecureString", required = true, purpose = "Fannie Mae API client ID" }
    FANNIE_CLIENT_SECRET  = { type = "SecureString", required = true, purpose = "Fannie Mae API client secret" }
    AIRFLOW_JWT_SECRET    = { type = "SecureString", required = true, purpose = "Signs Airflow's logins" }
    FANNIE_TOKEN_URL      = { type = "String", required = false, purpose = "Fannie Mae API value, as on a PC" }
    FANNIE_TOKEN_SCOPE    = { type = "String", required = false, purpose = "Fannie Mae API value, as on a PC" }
    FANNIE_API_BASE       = { type = "String", required = false, purpose = "Fannie Mae API value, as on a PC" }
    FANNIE_LIST_PATH      = { type = "String", required = false, purpose = "Fannie Mae API value, as on a PC" }
    FANNIE_FILE_URL_PATH  = { type = "String", required = false, purpose = "Fannie Mae API value, as on a PC" }
    FANNIE_EXTRA_HEADERS  = { type = "String", required = false, purpose = "Fannie Mae API value, as on a PC" }
    SPARK_WORKER_CORES    = { type = "String", required = true, purpose = "Spark size for the processing instance" }
    SPARK_WORKER_MEMORY   = { type = "String", required = true, purpose = "Spark size for the processing instance" }
    SPARK_EXECUTOR_CORES  = { type = "String", required = true, purpose = "Spark size for the processing instance" }
    SPARK_EXECUTOR_MEMORY = { type = "String", required = true, purpose = "Spark size for the processing instance" }
    SPARK_CORES_MAX       = { type = "String", required = true, purpose = "Spark size for the processing instance" }
    SPARK_DRIVER_MEMORY   = { type = "String", required = false, purpose = "Spark size for the processing instance" }
    SPARK_GOLD_CORES_MAX  = { type = "String", required = false, purpose = "Core cap for a gold build, which runs alone (unset = SPARK_CORES_MAX)" }
    # Staging's API, called after every export; production's, called only by promote_serving.
    API_RELOAD_URL            = { type = "String", required = false, purpose = "Staging API's /serving/reload, after each export (unset = timer only)" }
    API_RELOAD_KEY            = { type = "SecureString", required = false, purpose = "Staging API's LOANSIGHT_API_KEY, for API_RELOAD_URL" }
    API_RELOAD_PRODUCTION_URL = { type = "String", required = false, purpose = "Production API's /serving/reload, after a promotion (unset = timer only)" }
    API_RELOAD_PRODUCTION_KEY = { type = "SecureString", required = false, purpose = "Production API's LOANSIGHT_API_KEY, for API_RELOAD_PRODUCTION_URL" }
  }

  # Set for each environment, under /loansight/api/staging/ and /loansight/api/production/.
  api_parameters = {
    LOANSIGHT_API_KEY  = { type = "SecureString", required = true, purpose = "X-API-Key; start.sh doesn't start the environment without it" }
    OPENAI_API_KEY     = { type = "SecureString", required = false, purpose = "LLM provider for /ask and /explain (default, gpt-6-luna)" }
    GROQ_API_KEY       = { type = "SecureString", required = false, purpose = "LLM provider for /ask and /explain (alternative, gpt-oss)" }
    OPENROUTER_API_KEY = { type = "SecureString", required = false, purpose = "LLM provider for /ask and /explain (fallback)" }
  }

  # Set for each environment, under /loansight/app/staging/ and /loansight/app/production/.
  # Without the list, the app shows reviews as off.
  app_parameters = {
    "access/reviewers" = { type = "String", required = true, purpose = "Team reviewers, Name=email pairs separated by commas; the sidebar's Reviewing as list" }
  }

  expected_parameters = merge(
    { for k, v in local.pipeline_parameters : "/loansight/pipeline/${k}" => v },
    { for k in keys(local.airflow_remote_logging) : "/loansight/pipeline/${k}" => { type = "String", required = true, purpose = "Set by logs.tf" } },
    merge([for env in ["staging", "production"] : { for k, v in local.api_parameters : "/loansight/api/${env}/${k}" => v }]...),
    merge([for env in ["staging", "production"] : { for k, v in local.app_parameters : "/loansight/app/${env}/${k}" => v }]...),
  )
}

check "parameters" {
  # with_decryption = false: SecureString values come back encrypted, and only names and types are used.
  data "aws_ssm_parameters_by_path" "loansight" {
    path            = "/loansight/"
    recursive       = true
    with_decryption = false
  }

  assert {
    condition = alltrue([for name, p in local.expected_parameters : contains(data.aws_ssm_parameters_by_path.loansight.names, name) if p.required])
    error_message = "Required parameters missing from Parameter Store (set them as in docs/operations.md): ${join(", ", [
      for name, p in local.expected_parameters : name if p.required && !contains(data.aws_ssm_parameters_by_path.loansight.names, name)
    ])}"
  }

  assert {
    condition = alltrue([for name in data.aws_ssm_parameters_by_path.loansight.names : contains(keys(local.expected_parameters), name)])
    error_message = "Parameters in Parameter Store that aren't in infra/parameters.tf (add them to the list, or delete them): ${join(", ", [
      for name in data.aws_ssm_parameters_by_path.loansight.names : name if !contains(keys(local.expected_parameters), name)
    ])}"
  }

  # A name not on the list compares with its own type: the assertion above reports it. try(), not
  # `contains(...) && ...`: the Terraform CI runs (1.9) evaluates both sides of &&.
  assert {
    condition = alltrue([
      for i, name in data.aws_ssm_parameters_by_path.loansight.names :
      data.aws_ssm_parameters_by_path.loansight.types[i] == try(local.expected_parameters[name].type, data.aws_ssm_parameters_by_path.loansight.types[i])
    ])
    error_message = "Parameters with the wrong type (put them again with the type in infra/parameters.tf): ${join(", ", [
      for i, name in data.aws_ssm_parameters_by_path.loansight.names :
      "${name} is ${data.aws_ssm_parameters_by_path.loansight.types[i]}, not ${try(local.expected_parameters[name].type, "")}"
      if data.aws_ssm_parameters_by_path.loansight.types[i] != try(local.expected_parameters[name].type, data.aws_ssm_parameters_by_path.loansight.types[i])
    ])}"
  }
}
