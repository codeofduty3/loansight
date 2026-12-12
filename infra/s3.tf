# LoanSight keeps its data under one prefix, loansight/, in the course team's existing bucket.
# Terraform doesn't create or configure that bucket: it also holds another project's public
# lantern/ folder, and public access, encryption, the bucket policy and lifecycle rules are
# bucket-wide settings. Every role here is limited to loansight/ instead.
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
