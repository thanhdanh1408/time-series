param([string]$Experiment = 'baseline_replay')
$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    & "$PSScriptRoot\.venv\Scripts\python.exe" -m lab.cli start --experiment $Experiment
    if ($LASTEXITCODE -ne 0) { throw 'Server startup failed; inspect experiment runtime logs.' }
} finally { Pop-Location }
