# Windows equivalent of the Makefile.
# Usage:  .\tasks.ps1 setup | data | check | notebook
param([Parameter(Mandatory)][ValidateSet('setup', 'data', 'check', 'notebook')][string]$Task)

$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$py = '.\.venv\Scripts\python.exe'

switch ($Task) {
    'setup' {
        py -3.12 -m venv .venv
        & $py -m pip install --upgrade pip
        & $py -m pip install -r requirements.txt
    }
    'data'     { & $py src/download_data.py }
    'check'    { & $py src/check_data.py }
    'notebook' { & .\.venv\Scripts\jupyter.exe lab }
}
