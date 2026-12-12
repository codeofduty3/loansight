resource "aws_ecr_repository" "api" {
  name                 = "loansight-api"
  image_tag_mutability = "MUTABLE" # deploy.yml (I3) moves the production and staging tags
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
