# Which Terraform and which PROVIDERS this code needs (the same as infra/terraform/aws-k3s).
terraform {
  required_version = ">= 1.11"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.75"
    }
    http = {
      source  = "hashicorp/http"
      version = "~> 3.6" # only to look up this laptop's public IP address
    }
  }

  # STATE: a local file again (terraform.tfstate, gitignored). Teams keep it in S3 with locking,
  # so several people and CI share one copy.
}

provider "aws" {
  region  = var.region
  profile = var.aws_profile

  default_tags {
    tags = {
      Project     = "taxi-mlops"
      Environment = "aws-eks"
      ManagedBy   = "terraform"
    }
  }
}
