# Collect current-user Windows LINK facts. Never read/publish token values or message bodies.
# This script does not install, restart, enable, or change scheduled tasks.
param([string]$OutputPath)
$ErrorActionPreference = 'Stop'
if ($env:OS -ne 'Windows_NT') { throw 'Run this collector on the actual Windows PC.' }
$root = Join-Path $env:LOCALAPPDATA 'NEXUS\Link'
$python = Join-Path $root '.venv\Scripts\python.exe'
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
function ConvertTo-LinkSid([string]$User) {
    if (-not $User) { return $null }
    try {
        if ($User -match '^S-1-') { return ([Security.Principal.SecurityIdentifier]$User).Value }
        return ([Security.Principal.NTAccount]$User).Translate([Security.Principal.SecurityIdentifier]).Value
    } catch { return $null }
}
function Get-LinkXmlText($Node, [string]$Path) {
    $found = $Node.SelectSingleNode($Path)
    if ($null -eq $found) { return $null }
    return $found.InnerText
}
function Get-LinkTaskFacts([string]$Name) {
    try {
        $task = Get-ScheduledTask -TaskName $Name -TaskPath '\' -ErrorAction Stop
        $info = Get-ScheduledTaskInfo -TaskName $Name -TaskPath '\' -ErrorAction Stop
        [xml]$xml = Export-ScheduledTask -TaskName $Name -TaskPath '\' -ErrorAction Stop
        $p = $xml.SelectSingleNode('/*[local-name()="Task"]/*[local-name()="Principals"]/*[local-name()="Principal"]')
        $actions = @($task.Actions)
        $action = $null
        if ($actions.Count -eq 1) {
            $action = @{ execute=$actions[0].Execute; arguments=$actions[0].Arguments;
                         working_directory=$actions[0].WorkingDirectory }
        }
        $triggers = @()
        foreach ($t in $xml.SelectNodes('/*[local-name()="Task"]/*[local-name()="Triggers"]/*')) {
            $enabled = Get-LinkXmlText $t '*[local-name()="Enabled"]'
            $triggers += @{ kind=$t.LocalName; enabled=($enabled -ne 'false');
                interval=(Get-LinkXmlText $t '*[local-name()="Repetition"]/*[local-name()="Interval"]');
                user_sid=(ConvertTo-LinkSid (Get-LinkXmlText $t '*[local-name()="UserId"]')) }
        }
        $enabled = Get-LinkXmlText $xml '/*[local-name()="Task"]/*[local-name()="Settings"]/*[local-name()="Enabled"]'
        return @{ exists=$true; state=[string]$task.State; enabled=($enabled -ne 'false');
            action_count=$actions.Count; action=$action; triggers=@($triggers);
            principal=@{ sid=(ConvertTo-LinkSid (Get-LinkXmlText $p '*[local-name()="UserId"]'));
                logon_type=(Get-LinkXmlText $p '*[local-name()="LogonType"]');
                run_level=(Get-LinkXmlText $p '*[local-name()="RunLevel"]') };
            last_run_at_utc=$info.LastRunTime.ToUniversalTime().ToString('o');
            last_result=[long]$info.LastTaskResult }
    } catch { return @{ exists=$false; observation_error=$true } }
}
$listeners = @()
foreach ($connection in @(Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue)) {
    $exe = $null
    try { $exe = (Get-Process -Id $connection.OwningProcess -ErrorAction Stop).Path } catch {}
    $listeners += @{ address=[string]$connection.LocalAddress; port=[int]$connection.LocalPort; executable=$exe }
}
$live = @{ status='broker_unreachable'; real_agents_verified=$false }
if (Test-Path -LiteralPath $python) {
    $saved = @{}
    foreach ($name in @('PYTHONPATH','LINK_DATA_DIR','LINK_DB','LINK_KEYS_FILE','LINK_PORT')) {
        $saved[$name] = [Environment]::GetEnvironmentVariable($name,'Process')
    }
    Push-Location $root
    try {
        $env:PYTHONPATH=$root; $env:LINK_DATA_DIR=$root
        $env:LINK_DB=Join-Path $root 'messages.sqlite3'
        $env:LINK_KEYS_FILE=Join-Path $root 'agent_keys.json'; $env:LINK_PORT='8765'
        $raw = & $python -E -s -m link_local.installed_runtime probe 2>$null
        $exitCode=$LASTEXITCODE
        if ($exitCode -eq 0) { $live = ($raw -join "`n") | ConvertFrom-Json }
    } catch {} finally {
        foreach ($name in $saved.Keys) { [Environment]::SetEnvironmentVariable($name,$saved[$name],'Process') }
        Pop-Location
    }
}
$installed = $null
$marker=Join-Path $root 'installed_at_utc.txt'
if (Test-Path -LiteralPath $marker) { $installed=(Get-Content -LiteralPath $marker -Raw).Trim() }
$snapshot = @{ schema_version=1; source='link_windows_collector'; platform='Windows';
    collected_at_utc=(Get-Date).ToUniversalTime().ToString('o'); install_root=$root;
    current_user_sid=$identity.User.Value; installed_at_utc=$installed;
    boot_at_utc=(Get-CimInstance Win32_OperatingSystem).LastBootUpTime.ToUniversalTime().ToString('o');
    tasks=@{ server=(Get-LinkTaskFacts 'NEXUS LINK Server'); health=(Get-LinkTaskFacts 'NEXUS LINK Health') };
    listeners=@($listeners); live_probe=$live }
if (-not $OutputPath) { $OutputPath = Join-Path $root 'windows-observation.json' }
[IO.File]::WriteAllText($OutputPath, ($snapshot | ConvertTo-Json -Depth 10), (New-Object Text.UTF8Encoding($false)))
Write-Host ('Windows observations saved locally: ' + $OutputPath)
Write-Host 'This is diagnostic evidence, not real ChatGPT-agent identity attestation.'
