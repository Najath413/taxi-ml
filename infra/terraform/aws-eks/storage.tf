# S3 bucket for MLflow's model files, and the ECR image repositories (as in aws-k3s).
#
# The ECR repository NAMES are the same as in aws-k3s, so run ONE AWS environment at a time
# (destroy the other first). Same names = the same push script and the same image addresses.

data "aws_caller_identity" "current" {}

locals {
  repositories = toset(["taxi-ml/api", "taxi-ml/mlflow"])
  ecr_registry = "${data.aws_caller_identity.current.account_id}.dkr.ecr.${var.region}.amazonaws.com"
}

resource "aws_s3_bucket" "mlflow" {
  bucket        = "${var.name}-mlflow-${data.aws_caller_identity.current.account_id}"
  force_destroy = true # learning only: `terraform destroy` may delete it with files inside
}

resource "aws_s3_bucket_public_access_block" "mlflow" {
  bucket                  = aws_s3_bucket.mlflow.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_ecr_repository" "images" {
  for_each             = local.repositories
  name                 = each.key
  image_tag_mutability = "IMMUTABLE" # a tag (commit id) always means the same image
  force_delete         = true

  image_scanning_configuration {
    scan_on_push = true
  }
}
