# Which Terraform and which PROVIDERS (plugins that talk to a cloud) this code needs.
# `terraform init` downloads them into .terraform/ and records the exact versions in
# .terraform.lock.hcl (committed), so everyone gets the same ones.
terraform {
  required_version = ">= 1.11"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.75" # any 6.x from 6.75 on, never 7.0 (major versions can break things)
    }
    http = {
      source  = "hashicorp/http"
      version = "~> 3.6" # only to look up this laptop's public IP address
    }
  }

  # STATE: Terraform's record of what it created (ids of the VPC, machine, bucket ...). Here it
  # is a local file, terraform.tfstate (gitignored). Teams keep it in an S3 bucket with locking
  # instead, so several people and CI share one copy; we do that when we move to EKS.
}

provider "aws" {
  region  = var.region
  profile = var.aws_profile # the `aws configure sso --profile taxi` login

  # Put these tags on EVERY resource: the AWS bill and console can then be filtered by them,
  # and anything left over is easy to recognise.
  default_tags {
    tags = {
      Project     = "taxi-mlops"
      Environment = "aws-k3s"
      ManagedBy   = "terraform"
    }
  }
}
