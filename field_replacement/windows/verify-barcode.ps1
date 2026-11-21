[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$StationId,
    [string]$InstallRoot,
    [switch]$SelfTest
)
$ErrorActionPreference = 'Stop'
& (Join-Path $PSScriptRoot 'replacement-deploy.ps1') -Action verify -Slot barcode @PSBoundParameters
