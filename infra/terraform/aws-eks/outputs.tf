# OUTPUTS: values Terraform prints after `apply` (and with `terraform output`).
output "cluster_name" {
  value = aws_eks_cluster.main.name
}

output "cluster_endpoint" {
  description = "The Kubernetes API server's address (kubectl talks to it)"
  value       = aws_eks_cluster.main.endpoint
}

output "mlflow_bucket" {
  description = "S3 bucket for MLflow's model files"
  value       = aws_s3_bucket.mlflow.bucket
}

output "allowed_cidr" {
  description = "The only address allowed to reach the cluster's API and the app"
  value       = local.allowed_cidr
}

output "ecr_registry" {
  description = "Image registry address"
  value       = local.ecr_registry
}

output "kubeconfig" {
  description = "Add this cluster to kubectl, as the context aws-eks"
  value       = "aws eks update-kubeconfig --name ${aws_eks_cluster.main.name} --region ${var.region} --profile ${var.aws_profile} --alias aws-eks"
}
