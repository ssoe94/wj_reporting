[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$StationId,
    [string]$InstallRoot,
    [switch]$RequestStop
)
$ErrorActionPreference = 'Stop'
& (Join-Path $PSScriptRoot 'replacement-deploy.ps1') -Action deactivate -Slot barcode @PSBoundParameters
