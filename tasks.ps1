# Windows equivalent of the Makefile.
# Usage:  .\tasks.ps1 setup | data | check | prepare | train | test | notebook
# Extra options go to the script, e.g.:  .\tasks.ps1 train --model linreg
param(
    [Parameter(Mandatory)][ValidateSet('setup', 'data', 'check', 'prepare', 'train', 'test', 'notebook')][string]$Task,
    [Parameter(ValueFromRemainingArguments)][string[]]$Rest
)

$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$py = '.\.venv\Scripts\python.exe'

switch ($Task) {
    'setup' {
        py -3.12 -m venv .venv
        & $py -m pip install --upgrade pip
        & $py -m pip install -r requirements.txt
    }
    'data'     { & $py src/download_data.py @Rest }
    'check'    { & $py src/check_data.py }
    'prepare'  { & $py -m src.prepare @Rest }
    'train'    { & $py -m src.train @Rest }
    'test'     { & $py -m pytest -q @Rest }
    'notebook' { & .\.venv\Scripts\jupyter.exe lab }
}
