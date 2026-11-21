[CmdletBinding()]
param(
    [switch]$SelfTest
)
$ErrorActionPreference = 'Stop'
& (Join-Path $PSScriptRoot 'replacement-deploy.ps1') -Action verify -Slot imm10 @PSBoundParameters
