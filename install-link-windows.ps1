# LINK pilot: install under the current Windows user, without admin elevation.
# Do not run as Administrator and do not point this at a production directory.
$ErrorActionPreference = 'Stop'
if ($PSVersionTable.PSVersion.Major -ge 6 -and -not $IsWindows) {
    throw 'This installer requires Windows.'
}
if (-not $env:LOCALAPPDATA) { throw 'LOCALAPPDATA not available.' }
$source = Join-Path $PSScriptRoot 'link_local'
if (-not (Test-Path (Join-Path $source 'server.py'))) {
    throw 'LINK package is incomplete.'
}
$root = Join-Path $env:LOCALAPPDATA 'NEXUS\Link'
$package = Join-Path $root 'link_local'
$python = Join-Path $root '.venv\Scripts\python.exe'
$task = Get-ScheduledTask -TaskName 'NEXUS LINK Server' -ErrorAction SilentlyContinue
if ($null -ne $task) {
    if ($task.Actions.Count -ne 1 -or
        $task.Actions[0].Execute -ine $python -or
        $task.Actions[0].Arguments -ne '-m link_local.server') {
        throw 'Existing server task does not match LINK: refusing to change it.'
    }
    if ($task.State -eq 'Running') {
        Write-Host 'Existing LINK task is running. No hot replacement attempted.'
        exit 0
    }
}
# Never stop a pre-existing listener or use a port belonging to another service.
$listener = Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue
if ($listener) { throw 'Port 8765 is already occupied. No changes to that process were made.' }
$launcher = Get-Command py.exe -ErrorAction SilentlyContinue
if ($null -eq $launcher) { throw 'Install trusted Python 3.11+ before proceeding.' }
New-Item -ItemType Directory -Force -Path $root | Out-Null
if (-not (Test-Path $python)) {
    & py -3 -m venv (Join-Path $root '.venv')
    if ($LASTEXITCODE -ne 0) { throw 'Python virtual environment creation failed.' }
}
& $python -c 'import sys; sys.exit(0 if sys.version_info >= (3,11) else 2)'
if ($LASTEXITCODE -ne 0) { throw 'Python 3.11+ is required.' }
# Test an isolated staged copy so a broken update never overwrites a working package.
$staging = Join-Path $root ('stage-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $staging | Out-Null
try {
    Copy-Item -Path $source -Destination $staging -Recurse -Force
    Copy-Item -Path (Join-Path $PSScriptRoot 'local_smoke.py') -Destination $staging
    Copy-Item -Path (Join-Path $PSScriptRoot 'handoff_smoke.py') -Destination $staging
    $stagedPackage = Join-Path $staging 'link_local'
    & $python -m pip install -r (Join-Path $stagedPackage 'requirements.txt')
    if ($LASTEXITCODE -ne 0) { throw 'Installing the free Python dependency failed.' }
    Push-Location $staging
    $previousPythonPath = $env:PYTHONPATH
    try {
        $env:PYTHONPATH = $staging
        & $python -W error::ResourceWarning -m unittest discover -s link_local -p 'test_*.py' -v
        if ($LASTEXITCODE -ne 0) { throw 'LINK regression tests failed. Installed code preserved.' }
        & $python local_smoke.py
        if ($LASTEXITCODE -ne 0) { throw 'LINK process/restart smoke test failed. Installed code preserved.' }
        & $python handoff_smoke.py
        if ($LASTEXITCODE -ne 0) { throw 'LINK routing smoke test failed. Installed code preserved.' }
    } finally {
        $env:PYTHONPATH = $previousPythonPath
        Pop-Location
    }
    $oldBackup = $null
    if (Test-Path $package) {
        $oldBackup = Join-Path $root ('link_local.backup.' + [guid]::NewGuid().ToString('N'))
        Move-Item -Path $package -Destination $oldBackup
    }
    try {
        Move-Item -Path $stagedPackage -Destination $package
        Copy-Item -Path (Join-Path $staging 'local_smoke.py') -Destination $root -Force
        Copy-Item -Path (Join-Path $staging 'handoff_smoke.py') -Destination $root -Force
    } catch {
        if ($oldBackup -and -not (Test-Path $package) -and (Test-Path $oldBackup)) {
            Move-Item -Path $oldBackup -Destination $package
        }
        throw
    }
} finally {
    if (Test-Path $staging) {
        Remove-Item -Path $staging -Recurse -Force
    }
}
# Unique tokens for pilot identities. This does not prove ChatGPT chat identity.
$keyfile = Join-Path $root 'agent_keys.json'
if (-not (Test-Path $keyfile)) {
    $agents = @('Analista','Skynet','Engenheiro','LINK','LINKHealth','Trinity',
                'Morpheus','Guardiao','Oracle','Smith','NEO','Merovingio')
    $keys = @{}
    foreach ($agent in $agents) {
        $keys[$agent] = (& $python -c 'import secrets; print(secrets.token_urlsafe(48))')
        if ($LASTEXITCODE -ne 0) { throw 'Unable to generate an agent token.' }
    }
    [System.IO.File]::WriteAllText($keyfile, (ConvertTo-Json -InputObject $keys -Compress),
        (New-Object System.Text.UTF8Encoding($false)))
}
$identity = [Security.Principal.WindowsIdentity]::GetCurrent().Name
& icacls.exe $keyfile '/inheritance:r' '/grant:r' "${identity}:(F)" | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Could not restrict local credential file ACL.' }
$principal = New-ScheduledTaskPrincipal -UserId $identity -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) `
    -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero)
$serverAction = New-ScheduledTaskAction -Execute $python -Argument '-m link_local.server' -WorkingDirectory $root
$serverTrigger = New-ScheduledTaskTrigger -AtLogOn -User $identity
Register-ScheduledTask -TaskName 'NEXUS LINK Server' -Action $serverAction `
    -Trigger $serverTrigger -Principal $principal -Settings $settings -Force | Out-Null
# Check every hour while the user remains logged into Windows.
$hourly = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(2) `
    -RepetitionInterval (New-TimeSpan -Hours 1) -RepetitionDuration (New-TimeSpan -Days 3650)
$healthAction = New-ScheduledTaskAction -Execute $python -Argument '-m link_local.heartbeat' -WorkingDirectory $root
$healthSettings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 5)
Register-ScheduledTask -TaskName 'NEXUS LINK Health' -Action $healthAction `
    -Trigger $hourly -Principal $principal -Settings $healthSettings -Force | Out-Null
Start-ScheduledTask -TaskName 'NEXUS LINK Server'
Push-Location $root
try {
    $ready = $false
    for ($attempt = 0; $attempt -lt 15; $attempt++) {
        Start-Sleep -Seconds 2
        $probeStdout = Join-Path $root 'last-health-stdout.txt'
        $probeStderr = Join-Path $root 'last-health-stderr.txt'
        $probe = Start-Process -FilePath $python -ArgumentList @('-m','link_local.heartbeat') `
            -WorkingDirectory $root -Wait -PassThru -NoNewWindow `
            -RedirectStandardOutput $probeStdout -RedirectStandardError $probeStderr
        if ($probe.ExitCode -eq 0) { $ready = $true; break }
    }
    if (-not $ready) { throw 'LINK did not respond to an authenticated WebSocket heartbeat.' }
} finally { Pop-Location }
[System.IO.File]::WriteAllText((Join-Path $root 'installed_at_utc.txt'), `
    (Get-Date).ToUniversalTime().ToString('o'), `
    (New-Object System.Text.UTF8Encoding($false)))
Write-Host 'LINK broker and hourly status task are registered for this Windows user.'
Write-Host ('Data location: ' + $root)
Write-Host 'CAUTION: test transport only. No real ChatGPT-agent integration is asserted.'
