terraform {
  required_version = ">= 1.9"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }

  # State lives in the data bucket under loansight/tfstate/ (proposal Section 5.3: tfstate/ in the data bucket).
  backend "s3" {
    key          = "loansight/tfstate/loansight.tfstate"
    region       = "us-east-1"
    use_lockfile = true
    encrypt      = true
    # bucket is passed at init time: terraform init -backend-config="bucket=damg7245-codeofduty3"
  }
}
