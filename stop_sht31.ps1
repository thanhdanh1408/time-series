param([string]$Experiment = 'baseline_replay')
$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath $PSScriptRoot
try {
    & "$PSScriptRoot\.venv\Scripts\python.exe" -m lab.cli stop --experiment $Experiment
    if ($LASTEXITCODE -ne 0) { throw 'Unified experiment system could not stop.' }
} finally { Pop-Location }
