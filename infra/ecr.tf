resource "aws_ecr_repository" "api" {
  name                 = "loansight-api"
  image_tag_mutability = "MUTABLE" # deploy.yml moves the production and staging tags
  force_delete         = true      # `terraform destroy` removes the images with the repository

  image_scanning_configuration {
    scan_on_push = true
  }
}

resource "aws_ecr_lifecycle_policy" "api" {
  repository = aws_ecr_repository.api.name
  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "Keep the last 10 images"
      selection = {
        tagStatus   = "any"
        countType   = "imageCountMoreThan"
        countNumber = 10
      }
      action = { type = "expire" }
    }]
  })
}

# The Streamlit app image. deploy.yml pushes it; the API instance runs one container per environment.
resource "aws_ecr_repository" "app" {
  name                 = "loansight-app"
  image_tag_mutability = "MUTABLE" # deploy.yml moves the production and staging tags
  force_delete         = true

  image_scanning_configuration {
    scan_on_push = true
  }
}

resource "aws_ecr_lifecycle_policy" "app" {
  repository = aws_ecr_repository.app.name
  policy     = aws_ecr_lifecycle_policy.api.policy
}

# The pipeline image: Airflow, Spark and the pipeline code, with its Compose file inside.
# .github/workflows/pipeline-image.yml pushes it; the processing instance runs it.
resource "aws_ecr_repository" "pipeline" {
  name                 = "loansight-pipeline"
  image_tag_mutability = "MUTABLE" # the staging and main tags move with each merge
  force_delete         = true

  image_scanning_configuration {
    scan_on_push = true
  }
}

resource "aws_ecr_lifecycle_policy" "pipeline" {
  repository = aws_ecr_repository.pipeline.name
  policy     = aws_ecr_lifecycle_policy.api.policy
}
