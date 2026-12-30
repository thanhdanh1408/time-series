param([string]$Python = 'python')
$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    & $Python -c "import sys; assert sys.version_info[:2] == (3,12), 'Python 3.12 is required'"
    if ($LASTEXITCODE -ne 0) { throw 'Select a working Python 3.12 interpreter.' }
    if (-not (Test-Path -LiteralPath '.venv\Scripts\python.exe')) {
        & $Python -m venv .venv
        if ($LASTEXITCODE -ne 0) { throw 'Unable to create .venv.' }
    }
    & '.\.venv\Scripts\python.exe' -m pip install -r requirements.lock.txt
    if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
    & '.\.venv\Scripts\python.exe' -m pip check
    if ($LASTEXITCODE -ne 0) { throw 'Dependency verification failed.' }
    & '.\.venv\Scripts\python.exe' -m lab.cli doctor
    if ($LASTEXITCODE -ne 0) { throw 'Environment verification failed.' }
} finally { Pop-Location }
