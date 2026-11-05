# Wrapper for historical install path. Use the reviewed root installer.
$ErrorActionPreference = 'Stop'
& (Join-Path (Split-Path -Parent $PSScriptRoot) 'install-link-windows.ps1')
