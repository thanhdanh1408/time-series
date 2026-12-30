param([string]$Experiment = 'baseline_replay')
$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath $PSScriptRoot
try {
    & "$PSScriptRoot\.venv\Scripts\python.exe" -m lab.cli start --experiment $Experiment
    if ($LASTEXITCODE -ne 0) { throw 'Unified experiment system could not start.' }
    Write-Host 'Hệ thống: http://127.0.0.1:8765'
    Write-Host 'Thiết bị thật: http://127.0.0.1:8765/hardware/'
    Write-Host 'MQTT ESP32: TCP 18884. Đặt MQTT_BROKER thành IPv4 Wi-Fi của máy:'
    Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.InterfaceAlias -eq 'Wi-Fi' -and $_.IPAddress -notlike '169.254.*' } | Select-Object InterfaceAlias,IPAddress
} finally { Pop-Location }
