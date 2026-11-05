# Read-only Windows diagnostic for the NEXUS local pilot.
# No installation, administrator privileges, environment dumps or network calls.
$ErrorActionPreference = 'Stop'
$report = [ordered]@{
    diagnostic = 'nexus-local-pilot-v1'
    windows = $null
    architecture = $null
    ram_gb = $null
    wsl_available = $false
    wsl_distributions = @()
    errors = @()
}
try {
    $osInfo = Get-CimInstance Win32_OperatingSystem
    $computerInfo = Get-CimInstance Win32_ComputerSystem
    $report.windows = $osInfo.Caption
    $report.architecture = $osInfo.OSArchitecture
    $report.ram_gb = [math]::Round($computerInfo.TotalPhysicalMemory / 1GB)
} catch {
    $report.errors += 'system_information_unavailable'
}
try {
    $wslCommand = Get-Command wsl.exe -CommandType Application -ErrorAction SilentlyContinue
    if ($null -ne $wslCommand) {
        $report.wsl_available = $true
        $wslOutput = & $wslCommand.Source --list --verbose 2>$null
        if ($LASTEXITCODE -eq 0) {
            $report.wsl_distributions = @($wslOutput | ForEach-Object { ($_ -replace "`0", '').TrimEnd() } | Where-Object { $_ })
        } else {
            $report.errors += 'wsl_list_unavailable'
        }
    }
} catch {
    $report.errors += 'wsl_list_unavailable'
}
$report | ConvertTo-Json -Depth 3
