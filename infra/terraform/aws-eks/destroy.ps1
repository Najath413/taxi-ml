# Deletes the whole EKS environment, in the right order.
#
#   .\infra\terraform\aws-eks\destroy.ps1
#
# Why not just `terraform destroy`? Two AWS things were created by KUBERNETES, not by Terraform,
# so Terraform does not know them:
#   - the Network Load Balancer (from the Service type LoadBalancer)
#   - the EBS volume for MLflow's database (from the PersistentVolumeClaim)
# Left behind, they keep costing money, and the load balancer even blocks deleting the VPC.
# So: first delete the Kubernetes objects (Kubernetes then deletes those AWS things), wait until
# they are gone, THEN let Terraform delete the cluster and everything else.
$ErrorActionPreference = 'Continue'

kubectl --context aws-eks get namespace taxi *> $null
if ($LASTEXITCODE -eq 0) {
    Write-Host '1/3 Deleting the app (Kubernetes removes the load balancer and the EBS volume) ...'
    kubectl --context aws-eks delete -k (Join-Path $PSScriptRoot '..\..\k8s\overlays\eks') --ignore-not-found --wait=true --timeout=5m
    Write-Host '2/3 Waiting until the EBS volume is really deleted ...'
    for ($i = 0; $i -lt 30; $i++) {
        $pvs = kubectl --context aws-eks get pv -o name
        if (-not $pvs) { break }
        Start-Sleep -Seconds 10
    }
} else {
    Write-Host '1-2/3 The app is not deployed (or the cluster is unreachable): skipping.'
}

Write-Host '3/3 terraform destroy ...'
terraform "-chdir=$PSScriptRoot" destroy -auto-approve -input=false
