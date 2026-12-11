# Windows equivalent of the Makefile.
# Usage:  .\tasks.ps1 setup | data | check | validate | prepare | train | tune | register | serve | lint | test | notebook
# Extra options go to the script, e.g.:  .\tasks.ps1 train --model linreg
param(
    [Parameter(Mandatory)][ValidateSet('setup', 'data', 'check', 'validate', 'prepare', 'train', 'tune', 'register', 'serve', 'lint', 'test', 'notebook')][string]$Task,
    [Parameter(ValueFromRemainingArguments)][string[]]$Rest
)

# Don't use $ErrorActionPreference = 'Stop' here: Python tools (like MLflow) print normal
# INFO messages to stderr, and Windows PowerShell would treat them as errors.
# Success or failure is decided by the program's exit code instead (exit $LASTEXITCODE below).
Set-Location $PSScriptRoot
$py = '.\.venv\Scripts\python.exe'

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
}
exit $LASTEXITCODE
