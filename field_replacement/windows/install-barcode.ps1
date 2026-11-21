[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$PackageZip,
    [Parameter(Mandatory=$true)][string]$PackageSha256,
    [Parameter(Mandatory=$true)][string]$StationId,
    [Parameter(Mandatory=$true)][string]$OperatorSid,
    [Parameter(Mandatory=$true)][string]$LegacyRoot,
    [string]$InstallRoot,
    [string]$ScannerPortA,
    [string]$ScannerPortB,
    [string]$OperatorDesktop,
    [string]$VisionLegacyExe,
    [string]$VisionRecordDirectory,
    [string]$VisionImageDirectory,
    [ValidateSet('ko','zh')][string]$Language='zh'
)
$ErrorActionPreference = 'Stop'
& (Join-Path $PSScriptRoot 'replacement-deploy.ps1') -Action install -Slot barcode @PSBoundParameters
