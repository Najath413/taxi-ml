# Pushes the API and MLflow images to this AWS account's ECR (run after `terraform apply`).
# The versions are the ones the chosen overlay asks for: infra/k8s/overlays/<Overlay>/kustomization.yaml
#
#   .\infra\terraform\push-images.ps1 -Overlay aws    # k3s on EC2 (infra/terraform/aws-k3s)
#   .\infra\terraform\push-images.ps1 -Overlay eks    # EKS        (infra/terraform/aws-eks)
#
# Login: no `docker login`. Docker Desktop ships AWS's helper "docker-credential-ecr-login"; a
# temporary Docker config tells Docker to ask it for a fresh ECR password (from your `taxi` AWS
# login) whenever needed. (A plain `docker login` fails on Windows: ECR passwords are too long
# for the Windows credential store.)
param(
    [ValidateSet('aws', 'eks')]
    [string]$Overlay = 'aws',
    [string]$AwsProfile = 'taxi',
    [string]$Region = 'ap-south-1'
)
$ErrorActionPreference = 'Continue'
$account = aws sts get-caller-identity --profile $AwsProfile --query Account --output text
if ($LASTEXITCODE -ne 0) { throw "Not logged in to AWS: run  aws sso login --profile $AwsProfile" }
$registry = "$account.dkr.ecr.$Region.amazonaws.com"

# Which versions? Read them from the overlay, so what is pushed is what will be deployed.
$kustFile = Join-Path $PSScriptRoot "..\k8s\overlays\$Overlay\kustomization.yaml"
$kust = Get-Content $kustFile -Raw
$apiTag = [regex]::Match($kust, '(?s)taxi-ml/api\s+newTag:\s*(\S+)').Groups[1].Value
$mlflowTag = [regex]::Match($kust, '(?s)taxi-ml/mlflow\s+newTag:\s*(\S+)').Groups[1].Value
if (-not $apiTag -or -not $mlflowTag) { throw "Could not read the image tags from overlays/$Overlay/kustomization.yaml" }

# local image name -> ECR repository:tag
$images = [ordered]@{
    "ghcr.io/najath413/taxi-ml/api:$apiTag" = "taxi-ml/api:$apiTag"           # build: .\tasks.ps1 image
    "taxi-mlops/mlflow:$mlflowTag"          = "taxi-ml/mlflow:$mlflowTag"     # build: docker compose build mlflow
}

$config = Join-Path $env:TEMP 'docker-ecr-config'
New-Item -ItemType Directory -Force $config | Out-Null
"{`"credHelpers`": {`"$registry`": `"ecr-login`"}}" | Set-Content -Path (Join-Path $config 'config.json') -Encoding ascii
$env:DOCKER_CONFIG = $config; $env:AWS_PROFILE = $AwsProfile; $env:AWS_REGION = $Region
try {
    foreach ($local in $images.Keys) {
        docker image inspect $local *> $null
        if ($LASTEXITCODE -ne 0) { throw "Image $local is not on this laptop. Build it first (see the comment above)." }
        $remote = "$registry/$($images[$local])"
        Write-Host "Pushing $($images[$local]) ..."
        docker tag $local $remote
        docker push -q $remote
        if ($LASTEXITCODE -ne 0) { throw "Push failed: $remote (an IMMUTABLE tag that already exists cannot be pushed again)" }
    }
} finally {
    Remove-Item Env:DOCKER_CONFIG, Env:AWS_PROFILE, Env:AWS_REGION -ErrorAction SilentlyContinue
    Remove-Item -Recurse -Force $config
}
$context = @{ aws = 'aws-taxi'; eks = 'aws-eks' }[$Overlay]
Write-Host "Done. Deploy: kubectl --context $context apply -k infra/k8s/overlays/$Overlay"
