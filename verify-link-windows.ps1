# Non-destructive Windows verification after installation or reboot.
$ErrorActionPreference = 'Stop'
$root = Join-Path $env:LOCALAPPDATA 'NEXUS\Link'
$python = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path $python)) { throw 'LINK Python environment not installed' }
$broker = Get-ScheduledTask -TaskName 'NEXUS LINK Server' -ErrorAction Stop
$monitor = Get-ScheduledTask -TaskName 'NEXUS LINK Health' -ErrorAction Stop
if ($broker.State -ne 'Running') { throw ('LINK broker task not running: ' + $broker.State) }
if ($monitor.State -eq 'Disabled') { throw 'Hourly LINK health check disabled' }
Push-Location $root
try {
    & $python -m link_local.heartbeat
    if ($LASTEXITCODE -ne 0) { throw 'LINK live heartbeat failed' }
    & $python -m unittest discover -s link_local -p 'test_*.py' -q
    if ($LASTEXITCODE -ne 0) { throw 'LINK regression suite failed' }
} finally { Pop-Location }
Write-Host 'PASS: broker running, hourly task present, live heartbeat and regression tests'
Write-Host 'NOT CHECKED: actual Skynet, Analista or other ChatGPT-agent integrations.'
