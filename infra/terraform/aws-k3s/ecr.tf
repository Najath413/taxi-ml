# ECR: AWS's own container image registry (like ghcr.io, inside your AWS account).
# The cluster pulls the API and MLflow images from here with the MACHINE's IAM role, through
# the kubelet plugin "ecr-credential-provider" (installed by user_data.sh.tftpl): exactly how
# EKS nodes pull images. No registry password anywhere.
locals {
  repositories = toset(["taxi-ml/api", "taxi-ml/mlflow"])
  ecr_registry = "${data.aws_caller_identity.current.account_id}.dkr.ecr.${var.region}.amazonaws.com"
}

data "aws_caller_identity" "current" {}

resource "aws_ecr_repository" "images" {
  for_each = local.repositories # one repository per name in the list above
  name     = each.key

  # IMMUTABLE: a tag, once pushed, can never point to different content. Our tags are commit ids,
  # so "api:213d8ab..." means one exact image forever, in every environment.
  image_tag_mutability = "IMMUTABLE"
  force_delete         = true # `terraform destroy` may delete it with images inside (learning only)

  image_scanning_configuration {
    scan_on_push = true # AWS checks every pushed image for known vulnerabilities (free basic scan)
  }
}
