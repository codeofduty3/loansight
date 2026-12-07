terraform {
  required_version = ">= 1.9"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }

  # State lives in the data bucket under tfstate/ (proposal Section 5.3).
  # The bucket must exist before the first `terraform init` with this backend; see infra/README.md.
  backend "s3" {
    key          = "tfstate/loansight.tfstate"
    region       = "us-east-1"
    use_lockfile = true
    encrypt      = true
    # bucket is passed at init time: terraform init -backend-config="bucket=<data bucket>"
  }
}
