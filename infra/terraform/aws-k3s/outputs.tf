# OUTPUTS: values Terraform prints after `apply` (and with `terraform output`).
output "public_ip" {
  description = "The machine's public IP address"
  value       = aws_instance.k3s.public_ip
}

output "instance_id" {
  description = "The machine's id (for SSM: shell and commands without SSH)"
  value       = aws_instance.k3s.id
}

output "mlflow_bucket" {
  description = "S3 bucket for MLflow's model files"
  value       = aws_s3_bucket.mlflow.bucket
}

output "allowed_cidr" {
  description = "The only address allowed to reach the cluster and the app"
  value       = local.allowed_cidr
}

output "shell" {
  description = "Open a shell on the machine (needs the AWS Session Manager plugin)"
  value       = "aws ssm start-session --profile ${var.aws_profile} --region ${var.region} --target ${aws_instance.k3s.id}"
}

output "ecr_registry" {
  description = "Image registry address: docker push <this>/taxi-ml/api:<commit>"
  value       = local.ecr_registry
}
