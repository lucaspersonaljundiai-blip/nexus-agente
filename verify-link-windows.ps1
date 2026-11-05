# Evaluate real Windows observations, not test fixtures. No task configuration changes.
param([switch]$RunTests)
$ErrorActionPreference = 'Stop'
if ($env:OS -ne 'Windows_NT') { throw 'Run this verifier on the actual Windows PC.' }
$root=Join-Path $env:LOCALAPPDATA 'NEXUS\Link'
$python=Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) { throw 'LINK is not installed under this Windows user.' }
$collector=Join-Path $PSScriptRoot 'collect-link-windows.ps1'
if (-not (Test-Path -LiteralPath $collector)) { throw 'LINK evidence collector is missing.' }
$observation=Join-Path $root 'windows-observation.json'
$report=Join-Path $root 'windows-verification.json'
& $collector -OutputPath $observation
Push-Location $root
try {
    if ($RunTests) {
        & $python -W error::ResourceWarning -m unittest discover -s link_local -p 'test_*.py' -v
        if ($LASTEXITCODE -ne 0) { throw 'LINK regression tests failed.' }
        & $python local_smoke.py
        if ($LASTEXITCODE -ne 0) { throw 'LINK process smoke failed.' }
        & $python handoff_smoke.py
        if ($LASTEXITCODE -ne 0) { throw 'LINK handoff smoke failed.' }
        # Refresh the timestamp and observations after the optional tests.
        & $collector -OutputPath $observation
    }
    & $python -m link_local.windows_evidence $observation --output $report
    $verificationCode=$LASTEXITCODE
} finally { Pop-Location }
Write-Host ('Verification report: ' + $report)
Write-Host 'Real Skynet/Analista/Engenheiro chats remain a separate acceptance gate.'
# 0 = local transport evidence, 3 = pending reboot/scheduled run, 2 = failed checks.
exit $verificationCode
