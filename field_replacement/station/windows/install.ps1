# Bundle install and one-component updates. Owner registration happens separately.
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$InstallRoot,
    [Parameter(Mandatory=$true)][string]$PackageZip,
    [Parameter(Mandatory=$true)][string]$PackageSha256,
    [string]$OperatorSid,
    [ValidateSet('barcode','vision','vision_barcode','weigh','vision_weigh','custom')][string]$Preset='custom',
    [ValidateSet('barcode','weigh','vision','companion')][string[]]$Modules,
    [ValidateSet('barcode','weigh','vision','companion')][string]$Module,
    [string]$BarcodeData,[string]$WeighData,[string]$VisionData,[string]$CompanionData,
    [string]$CompanionStationId,[string]$CompanionLegacyExe,
    [string]$CompanionRecordDirectory,[string]$CompanionImageDirectory,
    [string]$StationId,[ValidateSet('ko','zh')][string]$Language='zh'
)
& (Join-Path $PSScriptRoot 'station-deploy.ps1') -Action install @PSBoundParameters
