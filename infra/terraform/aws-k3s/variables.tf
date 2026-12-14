# INPUTS: values you can change without editing the code, e.g.
#   terraform apply -var instance_type=t3.large
variable "region" {
  description = "AWS region (data centre location). ap-south-1 = Mumbai."
  type        = string
  default     = "ap-south-1"
}

variable "aws_profile" {
  description = "Which login from ~/.aws/config to use."
  type        = string
  default     = "taxi"
}

variable "name" {
  description = "Prefix for the names of everything created here."
  type        = string
  default     = "taxi-k3s"
}

variable "instance_type" {
  description = "EC2 machine size. t3.medium = 2 vCPU, 4 GB RAM: k3s + MLflow + 2 API copies."
  type        = string
  default     = "t3.medium"
}

variable "k3s_version" {
  description = "k3s release to install (Kubernetes 1.37, like the laptop's kind cluster)."
  type        = string
  default     = "v1.37.3+k3s1"
}

variable "ecr_provider_version" {
  description = "ecr-credential-provider release (github.com/kubernetes/cloud-provider-aws), matching Kubernetes 1.37."
  type        = string
  default     = "v1.37.1"
}

variable "allowed_cidr" {
  description = "Who may reach the cluster's API and the app. Empty = only this laptop's current public IP."
  type        = string
  default     = ""
}
