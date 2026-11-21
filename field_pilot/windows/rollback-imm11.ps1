[CmdletBinding()]
param([switch]$RequestStop)
$ErrorActionPreference = 'Stop'
& (Join-Path $PSScriptRoot 'pilot-deploy.ps1') -Action rollback -Slot imm11 @PSBoundParameters
