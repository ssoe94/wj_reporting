[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
& (Join-Path $PSScriptRoot 'replacement-deploy.ps1') -Action activate -Slot imm10 @PSBoundParameters
