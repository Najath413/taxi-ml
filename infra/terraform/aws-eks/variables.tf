# INPUTS: values you can change without editing the code, e.g.
#   terraform apply -var node_count=3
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
  description = "The cluster's name, and the prefix for everything else created here."
  type        = string
  default     = "taxi-eks"
}

variable "kubernetes_version" {
  description = "Kubernetes version of the cluster (1.37, like the laptop's kind cluster and k3s)."
  type        = string
  default     = "1.37"
}

variable "node_instance_type" {
  description = "EC2 size of each worker node. t3.medium = 2 vCPU, 4 GB RAM."
  type        = string
  default     = "t3.medium"
}

variable "node_count" {
  description = "How many worker nodes. 2 = the API's two copies can run on different machines."
  type        = number
  default     = 2
}

variable "allowed_cidr" {
  description = "Who may reach the cluster's API (kubectl) and the app. Empty = only this laptop's current public IP."
  type        = string
  default     = ""
}
