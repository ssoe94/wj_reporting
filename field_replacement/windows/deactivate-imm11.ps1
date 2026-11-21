[CmdletBinding()]
param([switch]$RequestStop)
$ErrorActionPreference = 'Stop'
& (Join-Path $PSScriptRoot 'replacement-deploy.ps1') -Action deactivate -Slot imm11 @PSBoundParameters
