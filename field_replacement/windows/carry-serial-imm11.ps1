[CmdletBinding()]
param([switch]$Apply)
$ErrorActionPreference = 'Stop'
& (Join-Path $PSScriptRoot 'replacement-deploy.ps1') -Action carry -Slot imm11 -ApplyLegacySerial:$Apply
