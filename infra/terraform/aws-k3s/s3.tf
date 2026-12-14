# S3 bucket for MLflow's model files in AWS (the laptop uses RustFS for the same job).
# Bucket names are unique across ALL of AWS, so the account id is part of the name. The name stays
# the same after destroy + apply, so the Kubernetes manifests can name it (overlays/aws).
resource "aws_s3_bucket" "mlflow" {
  bucket        = "${var.name}-mlflow-${data.aws_caller_identity.current.account_id}"
  force_destroy = true # `terraform destroy` may delete it with files inside: fine for learning, never in production
}

# Never public, whatever a later setting says. (New buckets are private and encrypted by default;
# saying it explicitly documents it and guards against changes.)
resource "aws_s3_bucket_public_access_block" "mlflow" {
  bucket                  = aws_s3_bucket.mlflow.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}
