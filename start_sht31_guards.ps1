$ErrorActionPreference = 'Stop'
$guardRoot = $PSScriptRoot
$guardRuntime = Join-Path $guardRoot 'experiments\sht31_guards_dev_20261117\live'
$guardScope = Join-Path $guardRoot 'experiments\sht31_guards_dev_20261117\scope_status.json'
if (Test-Path -LiteralPath $guardScope) {
    $guardScopeState = Get-Content -LiteralPath $guardScope -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($guardScopeState.status -eq 'deferred_to_future_work') {
        Write-Output 'Frozen-data/EWMA experiments are archived as future work and excluded from the main prototype.'
        exit 0
    }
}
if (Get-NetTCPConnection -LocalPort 8771 -State Listen -ErrorAction SilentlyContinue) {
    $guardHealth = Invoke-RestMethod -Uri 'http://127.0.0.1:8771/api/guards/health' -TimeoutSec 5
    if ($guardHealth.application -ne 'sht31_guards') { throw 'Port 8771 belongs to another application.' }
    Write-Output 'Guard service already running: http://127.0.0.1:8771'
    exit 0
}
if (-not (Test-Path -LiteralPath (Join-Path $guardRoot 'experiments\sht31_guards_dev_20261117\guard_lock.json'))) {
    throw 'Guard calibration lock missing. Run the development experiment first.'
}
New-Item -ItemType Directory -Path $guardRuntime -Force | Out-Null
$guardProcess = Start-Process -FilePath (Join-Path $guardRoot '.venv\Scripts\python.exe') -ArgumentList @('-m','lab.sht31_guards_service') -WorkingDirectory $guardRoot -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $guardRuntime 'server.out.log') -RedirectStandardError (Join-Path $guardRuntime 'server.err.log')
@{pid=$guardProcess.Id;started_at=(Get-Date -Format o);module='lab.sht31_guards_service'} | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $guardRuntime 'server.json') -Encoding UTF8
Write-Output 'Starting experimental checks: http://127.0.0.1:8771'
