provider "aws" {
  region = var.region

  default_tags {
    tags = {
      Project     = "loansight"
      Environment = var.environment
      ManagedBy   = "terraform"
    }
  }
}
