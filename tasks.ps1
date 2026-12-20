# Windows equivalent of the Makefile.
# Usage:  .\tasks.ps1 setup | data | check | validate | prepare | train | tune | register | serve | lint | test | notebook
#         Kubernetes (infra/k8s/README.md):  cluster | cluster-delete | image | deploy | kubectl | traffic
# Extra options go to the script, e.g.:  .\tasks.ps1 train --model linreg   /   .\tasks.ps1 kubectl -n taxi get pods
param(
    [Parameter(Mandatory)][ValidateSet('setup', 'data', 'check', 'validate', 'prepare', 'train', 'tune', 'register', 'serve', 'lint', 'test', 'notebook',
        'cluster', 'cluster-delete', 'image', 'deploy', 'kubectl', 'traffic')][string]$Task,
    [Parameter(ValueFromRemainingArguments)][string[]]$Rest
)

# Don't use $ErrorActionPreference = 'Stop' here: Python tools (like MLflow) print normal
# INFO messages to stderr, and Windows PowerShell would treat them as errors.
# Success or failure is decided by the program's exit code instead (exit $LASTEXITCODE below).
Set-Location $PSScriptRoot
$py = '.\.venv\Scripts\python.exe'

# kind and kubectl were installed with winget. Docker Desktop ships an OLDER kubectl that comes
# first on the PATH, so prefer winget's copy when it exists.
function Find-Tool([string]$Name, [string]$WingetId) {
    $winget = Join-Path $env:LOCALAPPDATA "Microsoft\WinGet\Packages\$($WingetId)_Microsoft.Winget.Source_8wekyb3d8bbwe\$Name.exe"
    if (Test-Path $winget) { return $winget }
    return $Name
}
$kubectl = Find-Tool 'kubectl' 'Kubernetes.kubectl'
$kind = Find-Tool 'kind' 'Kubernetes.kind'
$apiImage = 'ghcr.io/najath413/taxi-ml/api'

switch ($Task) {
    'setup' {
        py -3.12 -m venv .venv
        & $py -m pip install --upgrade pip
        & $py -m pip install -r requirements-dev.txt
    }
    'data'     { & $py src/download_data.py @Rest }
    'check'    { & $py src/check_data.py }
    'validate' { & $py -m src.validate @Rest }
    'prepare'  { & $py -m src.prepare @Rest }
    'train'    { & $py -m src.train @Rest }
    'tune'     { & $py -m src.tune @Rest }
    'register' { & $py -m src.register @Rest }
    # API on the laptop, restarting on every code change. Port 8001: the Docker API uses 8000.
    'serve'    { & $py -m uvicorn serving.app:app --reload --port 8001 @Rest }
    # The same two checks CI runs on every push (.github/workflows/ci.yml)
    'lint'     { & $py -m ruff check . @Rest }
    'test'     { & $py -m pytest -q @Rest }
    'notebook' { & .\.venv\Scripts\jupyter.exe lab }

    # ---- Kubernetes (local kind cluster; see infra/k8s/README.md) ----
    'cluster' {
        & $kind create cluster --config infra/k8s/kind-cluster.yaml --wait 240s
        # The Pods reach MLflow (Docker Compose) as http://mlflow:5000: attach it to kind's network
        docker network connect kind mlflow 2>$null
        if ($LASTEXITCODE -ne 0) { Write-Host '(start MLflow, then: docker network connect kind mlflow)' }
    }
    'cluster-delete' { & $kind delete cluster --name taxi }
    # Build the API image for the CURRENT commit and copy it into the cluster's nodes. The tag says
    # "this exact commit", so refuse when the files that go into the image have uncommitted changes.
    'image' {
        git diff --quiet HEAD -- src serving requirements-serving.txt docker/api
        if ($LASTEXITCODE -ne 0) { Write-Host 'Commit your changes to src/, serving/ or docker/api first: the image tag must match the code.'; exit 1 }
        $sha = git rev-parse HEAD
        docker build -f docker/api/Dockerfile -t "$($apiImage):$sha" .
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        & $kind load docker-image "$($apiImage):$sha" --name taxi
        if ($LASTEXITCODE -eq 0) { Write-Host "`nTo deploy it: set  newTag: $sha  in infra/k8s/overlays/local/kustomization.yaml, then .\tasks.ps1 deploy" }
    }
    'deploy' {
        & $kubectl apply -k infra/k8s/overlays/local
        if ($LASTEXITCODE -eq 0) { & $kubectl -n taxi rollout status deployment/taxi-api --timeout=600s }
    }
    'kubectl' { & $kubectl @Rest }
    'traffic' { & $py infra/k8s/traffic.py @Rest }
}
exit $LASTEXITCODE
