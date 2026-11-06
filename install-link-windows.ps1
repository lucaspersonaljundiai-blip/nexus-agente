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
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
if ((New-Object Security.Principal.WindowsPrincipal($identity)).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Open a normal, non-administrator PowerShell session for this pilot installer.'
}
$currentSid = $identity.User.Value
$originalTasks = @{}
$changedTasks = @()
$serverStartAttempted = $false
$promoted = $false
$oldBackup = $null
$originalFiles = @{}
function Assert-LinkTaskOwner($Task, [string]$Module) {
    $sid = $null
    try {
        [xml]$taskXml = Export-ScheduledTask -TaskName $Task.TaskName -TaskPath $Task.TaskPath -ErrorAction Stop
        $principalXml = $taskXml.SelectSingleNode('/*[local-name()="Task"]/*[local-name()="Principals"]/*[local-name()="Principal"]')
        $owner = $principalXml.SelectSingleNode('*[local-name()="UserId"]').InnerText
        $logonType = $principalXml.SelectSingleNode('*[local-name()="LogonType"]').InnerText
        $runLevel = $principalXml.SelectSingleNode('*[local-name()="RunLevel"]').InnerText
        if ($owner -match '^S-1-') { $sid = $owner }
        else { $sid = ([Security.Principal.NTAccount]$owner).Translate([Security.Principal.SecurityIdentifier]).Value }
    } catch { throw 'Cannot identify the existing LINK task owner. Nothing was changed.' }
    $role = if ($Module -eq 'link_local.server') { 'server' } else { 'health' }
    $legacyArguments = '-m ' + $Module
    $pinnedArguments = '-E -s -m link_local.installed_runtime ' + $role
    if (@($Task.Actions).Count -ne 1 -or
        $Task.Actions[0].Execute -ine $python -or
        ($Task.Actions[0].Arguments -ne $legacyArguments -and
         $Task.Actions[0].Arguments -ne $pinnedArguments) -or
        $Task.Actions[0].WorkingDirectory -ine $root -or
        $sid -ne $currentSid -or $logonType -ne 'InteractiveToken' -or
        $runLevel -ne 'LeastPrivilege') {
        throw 'Existing task does not match this limited-user LINK installation. Nothing was changed.'
    }
}
# Validate BOTH tasks before writes: a matching name does not establish ownership.
$knownTasks = @(Get-ScheduledTask -TaskPath '\' -ErrorAction Stop)
foreach ($entry in @(@('NEXUS LINK Server','link_local.server'), @('NEXUS LINK Health','link_local.heartbeat'))) {
    $matches = @($knownTasks | Where-Object { $_.TaskName -eq $entry[0] })
    if ($matches.Count -gt 1) { throw 'Ambiguous LINK task identity. Nothing was changed.' }
    if ($matches.Count -eq 1) {
        $task = $matches[0]
        Assert-LinkTaskOwner $task $entry[1]
        if ($task.State -eq 'Running') {
            throw 'Existing LINK task is running. No files, credentials, dependencies or tasks were changed.'
        }
        $originalTasks[$entry[0]] = Export-ScheduledTask -TaskName $entry[0] -TaskPath '\' -ErrorAction Stop
    }
}
# Never stop a pre-existing listener or use a port belonging to another service.
$listener = Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue
if ($listener) { throw 'Port 8765 is already occupied. No changes to that process were made.' }
$launcher = Get-Command py.exe -ErrorAction SilentlyContinue
if ($null -eq $launcher) { throw 'Install trusted Python 3.11+ before proceeding.' }
New-Item -ItemType Directory -Force -Path $root | Out-Null
$hasPreviousRuntime = (Test-Path $package) -or $originalTasks.Count -gt 0
if ($hasPreviousRuntime -and -not (Test-Path $python)) {
    throw 'Existing installation has no valid interpreter. Refusing to rebuild its environment in place.'
}
if (-not (Test-Path $python)) {
    & py -3 -m venv (Join-Path $root '.venv')
    if ($LASTEXITCODE -ne 0) { throw 'Python virtual environment creation failed.' }
}
& $python -c 'import sys; sys.exit(0 if sys.version_info >= (3,11) else 2)'
if ($LASTEXITCODE -ne 0) { throw 'Python 3.11+ is required.' }
# An upgrade must not pip-install into the working environment before validation.
if ($hasPreviousRuntime) {
    & $python -c 'import importlib.metadata as m,sys; sys.exit(0 if m.version("websockets")=="16.0" else 2)'
    if ($LASTEXITCODE -ne 0) { throw 'Dependency change requires a separately staged environment; existing runtime preserved.' }
}
# Test an isolated staged copy so a broken update never overwrites a working package.
$staging = Join-Path $root ('stage-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $staging | Out-Null
try {
    Copy-Item -Path $source -Destination $staging -Recurse -Force
    Copy-Item -Path (Join-Path $PSScriptRoot 'local_smoke.py') -Destination $staging
    Copy-Item -Path (Join-Path $PSScriptRoot 'handoff_smoke.py') -Destination $staging
    $stagedPackage = Join-Path $staging 'link_local'
    if ((Get-Content (Join-Path $stagedPackage 'requirements.txt') -Raw).Trim() -ne 'websockets==16.0') {
        throw 'Unexpected dependency manifest. Existing runtime preserved.'
    }
    if (-not $hasPreviousRuntime) {
        & $python -m pip install -r (Join-Path $stagedPackage 'requirements.txt')
        if ($LASTEXITCODE -ne 0) { throw 'Installing the free Python dependency failed.' }
    }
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
    if (Test-Path $package) {
        $oldBackup = Join-Path $root ('link_local.backup.' + [guid]::NewGuid().ToString('N'))
        Move-Item -Path $package -Destination $oldBackup
    }
    try {
        foreach ($file in @('local_smoke.py','handoff_smoke.py','collect-link-windows.ps1','verify-windows.ps1')) {
            $target = Join-Path $root $file
            $originalFiles[$file] = if (Test-Path -LiteralPath $target) { ,([IO.File]::ReadAllBytes($target)) } else { $null }
        }
        Move-Item -Path $stagedPackage -Destination $package
        $promoted = $true
        Copy-Item -Path (Join-Path $staging 'local_smoke.py') -Destination $root -Force
        Copy-Item -Path (Join-Path $staging 'handoff_smoke.py') -Destination $root -Force
        Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'collect-link-windows.ps1') -Destination $root -Force
        $verifierSource = Join-Path $PSScriptRoot 'verify-windows.ps1'
        if (-not (Test-Path $verifierSource)) { $verifierSource = Join-Path $PSScriptRoot 'verify-link-windows.ps1' }
        Copy-Item -LiteralPath $verifierSource -Destination (Join-Path $root 'verify-windows.ps1') -Force
    } catch {
        if ($oldBackup -and -not (Test-Path $package) -and (Test-Path $oldBackup)) {
            Move-Item -Path $oldBackup -Destination $package
        }
        throw
    }
# The outer try continues through the registration/live check.
# Unique tokens for pilot identities. This does not prove ChatGPT chat identity.
$keyfile = Join-Path $root 'agent_keys.json'
$createKeys = -not (Test-Path -LiteralPath $keyfile)
if ($createKeys) { New-Item -ItemType File -Path $keyfile -ErrorAction Stop | Out-Null }
$acl = New-Object Security.AccessControl.FileSecurity
$acl.SetAccessRuleProtection($true,$false)
$acl.SetOwner($identity.User)
$acl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule($identity.User,'FullControl','Allow')))
Set-Acl -LiteralPath $keyfile -AclObject $acl -ErrorAction Stop
if ($createKeys) {
    $agents = @('Analista','Skynet','Engenheiro','LINK','LINKHealth','Trinity',
                'Morpheus','Guardiao','Oracle','Smith','NEO','Merovingio')
    $keys = @{}
    foreach ($agent in $agents) {
        $keys[$agent] = (& $python -c 'import secrets; print(secrets.token_urlsafe(48))')
        if ($LASTEXITCODE -ne 0) { throw 'Unable to generate an agent token.' }
    }
    [IO.File]::WriteAllText($keyfile, (ConvertTo-Json -InputObject $keys -Compress),
        (New-Object Text.UTF8Encoding($false)))
}
$principal = New-ScheduledTaskPrincipal -UserId $identity.Name -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) `
    -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero)
$serverAction = New-ScheduledTaskAction -Execute $python -Argument '-E -s -m link_local.installed_runtime server' -WorkingDirectory $root
$serverTrigger = New-ScheduledTaskTrigger -AtLogOn -User $identity.Name
$changedTasks += 'NEXUS LINK Server'
Register-ScheduledTask -TaskName 'NEXUS LINK Server' -TaskPath '\' -Action $serverAction `
    -Trigger $serverTrigger -Principal $principal -Settings $settings -Force | Out-Null
# Check every hour while the user remains logged into Windows.
$hourly = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(2) `
    -RepetitionInterval (New-TimeSpan -Hours 1) -RepetitionDuration (New-TimeSpan -Days 3650)
$healthAction = New-ScheduledTaskAction -Execute $python -Argument '-E -s -m link_local.installed_runtime health' -WorkingDirectory $root
$healthSettings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 5) -StartWhenAvailable
$changedTasks += 'NEXUS LINK Health'
Register-ScheduledTask -TaskName 'NEXUS LINK Health' -TaskPath '\' -Action $healthAction `
    -Trigger $hourly -Principal $principal -Settings $healthSettings -Force | Out-Null
$serverStartAttempted = $true
Start-ScheduledTask -TaskName 'NEXUS LINK Server' -TaskPath '\'
Push-Location $root
try {
    $ready = $false
    for ($attempt = 0; $attempt -lt 15; $attempt++) {
        Start-Sleep -Seconds 2
        $probeStdout = Join-Path $root 'last-health-stdout.txt'
        $probeStderr = Join-Path $root 'last-health-stderr.txt'
        $probe = Start-Process -FilePath $python -ArgumentList @('-E','-s','-m','link_local.installed_runtime','probe') `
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

} catch {
    $failure = $_
    if ($serverStartAttempted) {
        try {
            $current = Get-ScheduledTask -TaskName 'NEXUS LINK Server' -TaskPath '\' -ErrorAction Stop
            Assert-LinkTaskOwner $current 'link_local.server'
            Stop-ScheduledTask -TaskName 'NEXUS LINK Server' -TaskPath '\' -ErrorAction Stop
        } catch { Write-Warning 'Rollback could not verify/stop the new broker. Manual inspection required.' }
    }
    foreach ($name in $changedTasks) {
        try {
            $current = Get-ScheduledTask -TaskName $name -TaskPath '\' -ErrorAction SilentlyContinue
            if ($null -ne $current) {
                $module = if ($name -eq 'NEXUS LINK Server') { 'link_local.server' } else { 'link_local.heartbeat' }
                Assert-LinkTaskOwner $current $module
            }
            if ($originalTasks.ContainsKey($name)) {
                Register-ScheduledTask -TaskName $name -TaskPath '\' -Xml $originalTasks[$name] -Force -ErrorAction Stop | Out-Null
            } elseif ($null -ne $current) {
                Unregister-ScheduledTask -TaskName $name -TaskPath '\' -Confirm:$false -ErrorAction Stop
            }
        } catch { Write-Warning ('Could not restore task; manual inspection required: ' + $name) }
    }
    if ($promoted) {
        try {
            # Never hot-swap code if the newly started process could not be stopped.
            $stillRunning = Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue
            if ($stillRunning) { throw 'Port is still occupied; code rollback stopped for safety.' }
            if (Test-Path -LiteralPath $package) {
                Move-Item -LiteralPath $package -Destination (Join-Path $root ('link_local.failed.' + [guid]::NewGuid().ToString('N')))
            }
            if ($oldBackup -and (Test-Path -LiteralPath $oldBackup)) { Move-Item -LiteralPath $oldBackup -Destination $package }
            foreach ($file in $originalFiles.Keys) {
                $target = Join-Path $root $file
                if ($null -ne $originalFiles[$file]) { [IO.File]::WriteAllBytes($target,$originalFiles[$file]) }
                elseif (Test-Path -LiteralPath $target) { Remove-Item -LiteralPath $target -Force }
            }
        } catch { Write-Warning 'Code rollback incomplete. Preserved backup/failed copies require inspection.' }
    }
    # Retain databases and credentials, including on first-install failure.
    throw $failure
} finally {
    if (Test-Path -LiteralPath $staging) { Remove-Item -LiteralPath $staging -Recurse -Force }
}
