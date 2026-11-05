# Install LINK on the CURRENT Windows user's computer. No administrator elevation.
# Run in PowerShell from the extracted LINK package.
$ErrorActionPreference = 'Stop'
if (-not $IsWindows -and $PSVersionTable.PSVersion.Major -ge 6) { throw 'Windows required.' }
if (-not $env:LOCALAPPDATA) { throw 'LOCALAPPDATA not set' }
$source = Join-Path $PSScriptRoot 'link_local'
if (-not (Test-Path (Join-Path $source 'server.py'))) { throw 'LINK package incomplete' }
$root = Join-Path $env:LOCALAPPDATA 'NEXUS\Link'
$package = Join-Path $root 'link_local'
$existingTask = Get-ScheduledTask -TaskName 'NEXUS LINK Server' -ErrorAction SilentlyContinue
if ($null -ne $existingTask) {
    $expectedExe = Join-Path $root '.venv\Scripts\python.exe'
    if ($existingTask.Actions[0].Execute -ine $expectedExe -or
        $existingTask.Actions[0].Arguments -ne '-m link_local.server') {
        throw 'Different existing LINK scheduled task detected. Preserve it; review before installing another.'
    }
    if ($existingTask.State -eq 'Running') {
        Write-Host 'Existing LINK broker is running. Installation skipped to avoid replacing live code.'
        exit 0
    }
}
# Avoid colliding with a pre-existing channel on the same port, even if it is not ours.
$listener = Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue
if ($listener) { throw 'Port 8765 already in use; inspect/reuse the existing channel before installing.' }
New-Item -ItemType Directory -Force -Path $root,$package | Out-Null
Copy-Item -Path (Join-Path $source '*') -Destination $package -Recurse -Force
$pycmd = Get-Command 'py.exe' -ErrorAction SilentlyContinue
if ($null -eq $pycmd) { throw 'Install Python 3.11+ first; Python launcher py.exe not found' }
& py -3 -m venv (Join-Path $root '.venv')
if ($LASTEXITCODE -ne 0) { throw 'Failed creating Python virtual environment' }
$python = Join-Path $root '.venv\Scripts\python.exe'
& $python -m pip install -r (Join-Path $package 'requirements.txt')
if ($LASTEXITCODE -ne 0) { throw 'Failed installing the free websockets dependency' }
Push-Location $root
try {
    & $python -m unittest discover -s link_local -p 'test_*.py' -v
    if ($LASTEXITCODE -ne 0) { throw 'LINK tests failed; installation halted' }
} finally { Pop-Location }

# Generate and preserve strong, unique keys; credentials NEVER go to GitHub/logs.
$keyfile = Join-Path $root 'agent_keys.json'
if (-not (Test-Path $keyfile)) {
    $agents = @('Analista','Skynet','Engenheiro','LINK','LINKHealth','Trinity','Morpheus',
                'Guardiao','Oracle','Smith','NEO','Merovingio')
    $keys = @{}
    foreach ($agent in $agents) {
        $keys[$agent] = (& $python -c 'import secrets; print(secrets.token_urlsafe(48))')
    }
    $json = ConvertTo-Json -InputObject $keys -Compress
    [System.IO.File]::WriteAllText($keyfile, $json,
        (New-Object System.Text.UTF8Encoding($false)))
}
$identity = [Security.Principal.WindowsIdentity]::GetCurrent().Name
& icacls.exe $keyfile '/inheritance:r' '/grant:r' "${identity}:(F)" | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Failed restricting permissions on the agent token file' }

# Scheduled processes run as this user, with NO admin elevation.
$principal = New-ScheduledTaskPrincipal -UserId $identity -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) `
    -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero)
$serverAction = New-ScheduledTaskAction -Execute $python -Argument '-m link_local.server' -WorkingDirectory $root
$serverTrigger = New-ScheduledTaskTrigger -AtLogOn -User $identity
Register-ScheduledTask -TaskName 'NEXUS LINK Server' -Action $serverAction `
    -Trigger $serverTrigger -Principal $principal -Settings $settings -Force | Out-Null

$hourly = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(2) `
    -RepetitionInterval (New-TimeSpan -Hours 1) -RepetitionDuration (New-TimeSpan -Days 3650)
$healthAction = New-ScheduledTaskAction -Execute $python -Argument '-m link_local.heartbeat' -WorkingDirectory $root
Register-ScheduledTask -TaskName 'NEXUS LINK Health' -Action $healthAction `
    -Trigger $hourly -Principal $principal -Force | Out-Null
Start-ScheduledTask -TaskName 'NEXUS LINK Server'
Start-Sleep -Seconds 3
Push-Location $root
try {
    & $python -m link_local.heartbeat
    if ($LASTEXITCODE -ne 0) { throw 'LINK broker did not pass the live heartbeat check' }
} finally { Pop-Location }
Write-Host 'LINK broker and hourly heartbeat configured under current Windows user.'
Write-Host ('Local data folder: ' + $root)
Write-Host 'Security: this install tests ONLY the transport, not the real ChatGPT agents.'
