# Adds the EKS cluster to kubectl as the context "aws-eks" (run after `terraform apply`).
#
#   .\infra\terraform\aws-eks\kubeconfig.ps1
#
# Unlike k3s, there is no admin file to copy and no password in ~/.kube/config: each time kubectl
# runs, it asks the AWS CLI for a 15-minute token from your `taxi` login, and EKS checks that
# login against its "access entries" (Terraform made your login cluster admin).
$ErrorActionPreference = 'Continue'
$cmd = terraform "-chdir=$PSScriptRoot" output -raw kubeconfig
if ($LASTEXITCODE -ne 0) { throw 'No Terraform output: run terraform apply first.' }
Invoke-Expression $cmd               # aws eks update-kubeconfig ... --alias aws-eks
kubectl --context aws-eks get nodes -o wide
