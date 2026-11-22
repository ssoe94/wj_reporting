# Read-only payload verification. Self-tests use synthetic data only.
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$InstallRoot,
    [switch]$SelfTest
)
& (Join-Path $PSScriptRoot 'station-deploy.ps1') -Action verify @PSBoundParameters
