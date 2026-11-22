# Switch one module to its previous code release, or disable the station launcher.
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$InstallRoot,
    [ValidateSet('barcode','weigh','vision','companion')][string]$Module
)
& (Join-Path $PSScriptRoot 'station-deploy.ps1') -Action rollback @PSBoundParameters
