[CmdletBinding()]
param(
    [switch]$RequestStop
)
$ErrorActionPreference = 'Stop'
& (Join-Path $PSScriptRoot 'replacement-deploy.ps1') -Action rollback -Slot imm10 @PSBoundParameters
