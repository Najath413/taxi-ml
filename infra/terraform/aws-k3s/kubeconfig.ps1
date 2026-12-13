# Adds the AWS k3s cluster to this laptop's kubectl as context "aws-taxi" (run after `terraform apply`).
#
#   .\infra\terraform\aws-k3s\kubeconfig.ps1
#   kubectl config use-context aws-taxi     # now kubectl talks to AWS
#   kubectl config use-context kind-taxi    # ... and back to the laptop cluster
#
# How: there is no SSH. AWS Systems Manager (SSM) runs a command on the machine for us (allowed by
# the machine's IAM role) and returns its output: first wait until k3s is installed, then print
# k3s's admin kubeconfig. Its address 127.0.0.1 is replaced by the public IP, its names "default"
# by "aws-taxi", and it is merged into ~/.kube/config next to the kind cluster.
param(
    [string]$AwsProfile = 'taxi',
    [string]$Region = 'ap-south-1',
    [string]$Context = 'aws-taxi'
)
# Not 'Stop': Windows PowerShell treats any stderr text from aws/kubectl as an error. Problems
# are detected from the results and reported with `throw` instead.
$ErrorActionPreference = 'Continue'
Set-Location $PSScriptRoot
$aws = @('--profile', $AwsProfile, '--region', $Region, '--output', 'text')
$winget = Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Packages\Kubernetes.kubectl_Microsoft.Winget.Source_8wekyb3d8bbwe\kubectl.exe'
$kubectl = if (Test-Path $winget) { $winget } else { 'kubectl' }

$id = terraform output -raw instance_id
$ip = terraform output -raw public_ip
Write-Host "Machine $id at $ip"

# 1. Wait until the machine's SSM agent has started and registered with AWS (~1 min after boot).
$deadline = (Get-Date).AddMinutes(6)
do {
    $ping = aws ssm describe-instance-information @aws --filters "Key=InstanceIds,Values=$id" --query 'InstanceInformationList[0].PingStatus'
    if ($ping -eq 'Online') { break }
    Write-Host '  waiting for the SSM agent...'; Start-Sleep -Seconds 10
} while ((Get-Date) -lt $deadline)
if ($ping -ne 'Online') { throw 'The SSM agent did not come online in 6 minutes.' }

# 2. Run: wait for the first-boot script (k3s install) to finish, then print the kubeconfig.
#    The command is passed as a JSON file: no quoting problems.
$params = Join-Path $env:TEMP 'k3s-kubeconfig-params.json'
'{"commands":["cloud-init status --wait > /dev/null","cat /etc/rancher/k3s/k3s.yaml"]}' | Set-Content -Path $params -Encoding ascii
$cmd = aws ssm send-command @aws --instance-ids $id --document-name AWS-RunShellScript `
    --comment 'read k3s kubeconfig' --parameters "file://$params" --query 'Command.CommandId'
Remove-Item $params
do {
    Start-Sleep -Seconds 5
    $status = aws ssm get-command-invocation @aws --command-id $cmd --instance-id $id --query 'Status' 2>$null
    Write-Host "  k3s install: $status"
} while ($status -in @('Pending', 'InProgress', 'Delayed', $null, ''))
if ($status -ne 'Success') {
    aws ssm get-command-invocation @aws --command-id $cmd --instance-id $id --query 'StandardErrorContent'
    throw "Reading the kubeconfig failed: $status"
}
$yaml = aws ssm get-command-invocation @aws --command-id $cmd --instance-id $id --query 'StandardOutputContent'

# 3. Point it at the public IP and rename "default" -> aws-taxi (cluster, user and context).
$yaml = ($yaml -join "`n") -replace 'https://127\.0\.0\.1:6443', "https://$($ip):6443"
$yaml = $yaml -replace '(?m)^(\s*-?\s*(name|cluster|user|current-context)): default\s*$', "`$1: $Context"
$kubeDir = Join-Path $HOME '.kube'
New-Item -ItemType Directory -Force $kubeDir | Out-Null
$file = Join-Path $kubeDir "$Context.kubeconfig"   # holds the cluster's admin key: keep it private
[IO.File]::WriteAllText($file, $yaml + "`n")

# 4. Merge into ~/.kube/config (backup first). Old aws-taxi entries (from an earlier cluster) go first.
$config = Join-Path $kubeDir 'config'
if (Test-Path $config) {
    Copy-Item $config "$config.backup" -Force
    foreach ($kind in 'context', 'cluster', 'user') {
        & $kubectl config "delete-$kind" $Context *> $null
    }
    $env:KUBECONFIG = "$config;$file"
    $merged = & $kubectl config view --flatten
    Remove-Item Env:KUBECONFIG
    [IO.File]::WriteAllText($config, ($merged -join "`n") + "`n")
} else {
    Copy-Item $file $config
}
& $kubectl config use-context $Context
& $kubectl get nodes -o wide
