[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$StationId,
    [string]$InstallRoot
)
$ErrorActionPreference = 'Stop'
& (Join-Path $PSScriptRoot 'replacement-deploy.ps1') -Action activate -Slot barcode @PSBoundParameters
