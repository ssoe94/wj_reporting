[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
& (Join-Path $PSScriptRoot 'pilot-deploy.ps1') -Action verify -Slot imm11 @PSBoundParameters
