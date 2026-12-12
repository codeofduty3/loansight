# LoanSight keeps its data under one prefix, loansight/, in the course team's existing bucket.
# Terraform doesn't create the bucket or change its public access, encryption or policy: it also
# holds another project's public lantern/ folder, and those settings are bucket-wide. Every role
# here is limited to loansight/. The one bucket-wide setting managed here is the lifecycle
# configuration below, whose rules all stay under loansight/.
#
#   loansight/bronze/ silver/ gold/ serving/ rag/ models/ manifests/ logs/ backups/   the data
#   loansight/dvc/                                                                    the DVC remote (test fixture)
#   loansight/tfstate/                                                                this Terraform state

data "aws_s3_bucket" "data" {
  bucket = var.data_bucket
}

locals {
  data_root = "${data.aws_s3_bucket.data.arn}/${var.data_prefix}" # arn:aws:s3:::<bucket>/loansight
  dvc_root  = "${local.data_root}/dvc"
  # s3:prefix values for ListBucket limited to loansight/
  data_list_prefixes = [var.data_prefix, "${var.data_prefix}/*"]
}

# The bucket's one lifecycle configuration. S3 keeps a single configuration per bucket and this
# resource owns all of it, so every rule here is limited to loansight/. When it was added (Dec 12
# 2026) the bucket had no rules (get-bucket-lifecycle-configuration: NoSuchLifecycleConfiguration).
# A rule for another folder must be added here, not in the console, or the next apply removes it.
resource "aws_s3_bucket_lifecycle_configuration" "data" {
  bucket = data.aws_s3_bucket.data.id

  # Every release re-delivers every quarter, so only the latest release's zips are worth keeping.
  rule {
    id     = "loansight-bronze-zips-100-days"
    status = "Enabled"
    filter {
      prefix = "${var.data_prefix}/bronze/fannie_mae/zip/"
    }
    expiration {
      days = 100
    }
  }

  # Each review writes a timestamped copy of the SQLite file (P2).
  rule {
    id     = "loansight-backups-30-days"
    status = "Enabled"
    filter {
      prefix = "${var.data_prefix}/backups/"
    }
    expiration {
      days = 30
    }
  }

  # A failed multi-GB upload (a bronze zip, a serving file) otherwise leaves billed parts behind.
  rule {
    id     = "loansight-abort-incomplete-uploads"
    status = "Enabled"
    filter {
      prefix = "${var.data_prefix}/"
    }
    abort_incomplete_multipart_upload {
      days_after_initiation = 7
    }
  }
}
