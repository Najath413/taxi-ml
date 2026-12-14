# Opens the API's load balancer to YOUR IP only, and waits until it answers.
# Run after  kubectl --context aws-eks apply -k infra/k8s/overlays/eks  (that apply closes it again).
#
#   .\infra\terraform\aws-eks\open-api.ps1
#
# How: sets the Service's loadBalancerSourceRanges to Terraform's allowed_cidr (your IP/32).
# Kubernetes then adds a rule for that IP to the nodes' security group, on the Service's NodePort.
$ErrorActionPreference = 'Continue'
$cidr = terraform "-chdir=$PSScriptRoot" output -raw allowed_cidr
if ($LASTEXITCODE -ne 0) { throw 'No Terraform output: run terraform apply first.' }
# The patch goes through a FILE: Windows PowerShell 5.1 drops the " characters inside arguments
# it passes to programs, and kubectl would get invalid JSON.
$patchFile = New-TemporaryFile
'{"spec":{"loadBalancerSourceRanges":["' + $cidr + '"]}}' | Set-Content $patchFile -Encoding ascii
kubectl --context aws-eks -n taxi patch service taxi-api --type merge --patch-file $patchFile
$patched = $LASTEXITCODE
Remove-Item $patchFile
if ($patched -ne 0) { throw 'Could not change the Service (is the app deployed? kubectl --context aws-eks -n taxi get svc)' }

# The load balancer's address appears once AWS has created it (~1 min); it answers after its
# health checks pass and its DNS name spreads (often 2-4 min more).
for ($i = 0; $i -lt 60; $i++) {
    $lbHost = kubectl --context aws-eks -n taxi get service taxi-api -o jsonpath='{.status.loadBalancer.ingress[0].hostname}'
    if ($lbHost) {
        try {
            $health = Invoke-RestMethod "http://$lbHost/health" -TimeoutSec 5
            Write-Host "Open to $cidr  ->  http://$lbHost/docs"
            $health
            return
        } catch { }
    }
    Start-Sleep -Seconds 10
}
throw "The load balancer did not answer within 10 minutes (host: '$lbHost')."
