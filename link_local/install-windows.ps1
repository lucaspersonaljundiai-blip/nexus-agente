# Run interactively from repository root. No administrator privileges required.
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path -Parent $PSScriptRoot)
if (-not (Get-Command py -ErrorAction SilentlyContinue)) { throw 'Python launcher py not found' }
py -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -r link_local\requirements.txt
& .\.venv\Scripts\python.exe -m unittest discover -s link_local -p 'test_*.py' -v
if ($LASTEXITCODE -ne 0) { throw 'LINK tests failed. Installation halted.' }
Write-Host 'Tests passed. Generate a unique token for EACH real executor and configure LINK_AGENT_TOKENS_JSON securely.'
Write-Host 'Do not run until real executor identities are available. No automatic startup has been configured.'
