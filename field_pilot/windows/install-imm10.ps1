[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$PackageZip,
    [Parameter(Mandatory=$true)][string]$PackageSha256,
    [Parameter(Mandatory=$true)][string]$StationId,
    [Parameter(Mandatory=$true)][string]$OperatorSid,
    [string]$OperatorDesktop,
    [ValidateSet('ko','zh')][string]$Language='ko',
    [ValidateRange(1024,65535)][int]$Port=8774,
    [string]$BarcodeDb,
    [string]$BarcodeLog,
    [string]$WeighScans,
    [string]$WeighLogs,
    [string]$WeighProduction,
    [string]$VisionRoot
)
$ErrorActionPreference = 'Stop'
$PSBoundParameters['Port'] = $Port
& (Join-Path $PSScriptRoot 'pilot-deploy.ps1') -Action install -Slot imm10 @PSBoundParameters
