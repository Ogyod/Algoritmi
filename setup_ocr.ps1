$ErrorActionPreference = 'Stop'
& (Join-Path $PSScriptRoot 'start.ps1') -SetupOnly
exit $LASTEXITCODE
