# Run interactively from repository root. No administrator privileges required.
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path -Parent $PSScriptRoot)
if (-not (Get-Command py -ErrorAction SilentlyContinue)) { throw 'Python launcher py not found' }
py -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -r link_local\requirements.txt
& .\.venv\Scripts\python.exe -m unittest discover -s link_local -p 'test_*.py' -v
if ($LASTEXITCODE -ne 0) { throw 'LINK tests failed. Installation halted.' }
Write-Host 'Tests passed. To start server, set LINK_TOKEN in this session and run:'
Write-Host '  $env:LINK_TOKEN = (& .\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(48))")'
Write-Host '  $env:LINK_DB = "$env:LOCALAPPDATA\NEXUS\link-messages.sqlite3"'
Write-Host '  New-Item -ItemType Directory -Force "$env:LOCALAPPDATA\NEXUS" | Out-Null'
Write-Host '  & .\.venv\Scripts\python.exe link_local\server.py'
Write-Host 'Keep LINK_TOKEN private; a new token after restart will invalidate existing clients.'
