param([string]$Experiment = 'baseline_replay')
$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath $PSScriptRoot
try {
    & "$PSScriptRoot\.venv\Scripts\python.exe" -m lab.cli start --experiment $Experiment
    if ($LASTEXITCODE -ne 0) { throw 'Unified experiment system could not start.' }
    Write-Host 'Kết quả IF/LSTM SHT31: http://127.0.0.1:8765/hardware/model/'
} finally { Pop-Location }
