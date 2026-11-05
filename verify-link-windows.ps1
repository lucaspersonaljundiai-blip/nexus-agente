# Verify an existing Windows LINK installation. No production changes.
$ErrorActionPreference = 'Stop'
$root = Join-Path $env:LOCALAPPDATA 'NEXUS\Link'
$python = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path $python)) { throw 'LINK Python not installed.' }
$server = Get-ScheduledTask -TaskName 'NEXUS LINK Server' -ErrorAction Stop
$monitor = Get-ScheduledTask -TaskName 'NEXUS LINK Health' -ErrorAction Stop
if ($server.State -ne 'Running') { throw ('LINK server task is not running: ' + $server.State) }
if ($monitor.State -eq 'Disabled') { throw 'Hourly health task is disabled.' }
$boot = (Get-CimInstance Win32_OperatingSystem).LastBootUpTime
$serverInfo = Get-ScheduledTaskInfo -TaskName 'NEXUS LINK Server'
if ($serverInfo.LastRunTime -lt $boot) { throw 'No evidence the server started after Windows boot.' }
$markerPath = Join-Path $root 'installed_at_utc.txt'
$rebootVerified = $false
if (Test-Path $markerPath) {
    $installedAt = [datetime]::Parse((Get-Content $markerPath -Raw), `
        [System.Globalization.CultureInfo]::InvariantCulture, `
        [System.Globalization.DateTimeStyles]::RoundtripKind)
    $rebootVerified = $boot.ToUniversalTime() -gt $installedAt.ToUniversalTime()
}
Push-Location $root
try {
    & $python -W error::ResourceWarning -m unittest discover -s link_local -p 'test_*.py' -q
    if ($LASTEXITCODE -ne 0) { throw 'LINK tests failed.' }
    & $python local_smoke.py
    if ($LASTEXITCODE -ne 0) { throw 'LINK restart/replay smoke failed.' }
    & $python handoff_smoke.py
    if ($LASTEXITCODE -ne 0) { throw 'LINK coordinator/worker handoff smoke failed.' }
    & $python -m link_local.heartbeat
    if ($LASTEXITCODE -ne 0) { throw 'LIVE LINK hourly notification check failed.' }
} finally { Pop-Location }
Write-Host 'PASS: running scheduled server; hourly trigger present; isolated tests; broker/Analista/Engenheiro fixture handoff; live heartbeat.'
if ($rebootVerified) {
    Write-Host 'PASS: Windows reboot occurred after LINK installation and scheduled broker started after boot.'
} else {
    Write-Host 'PENDING: restart Windows after installation to verify post-reboot recovery.'
}
Write-Host 'NOT VERIFIED: actual ChatGPT agents or provider-hosted integrations.'
