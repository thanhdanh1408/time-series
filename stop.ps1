param([string]$Experiment = 'baseline_replay')
$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    & "$PSScriptRoot\.venv\Scripts\python.exe" -m lab.cli stop --experiment $Experiment
    if ($LASTEXITCODE -ne 0) { throw 'Server stop failed; inspect process metadata.' }
} finally { Pop-Location }
