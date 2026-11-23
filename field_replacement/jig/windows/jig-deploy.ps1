# Uses the already approved on-PC Python. No automatic start or system configuration.
# Verify SHA256SUMS and this dispatcher's checksum together before first use.
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][ValidateSet('Install','Verify','Rollback','Start','Stop','ImportConnection')][string]$Action,
    [Parameter(Mandatory=$true)][string]$InstallRoot,
    [Parameter(Mandatory=$true)][string]$PythonExe,
    [string]$PackageZip,
    [string]$PackageSha256,
    [string]$AravisBin,
    [string]$OriginalRoot,
    [string]$DataDir,
    [string]$ConnectionFile,
    [string]$ExpectedStation,
    [switch]$Production,
    [switch]$NoBrowser
)
$ErrorActionPreference = 'Stop'
if ($PythonExe -notmatch '^[A-Za-z]:\\[^:]' -or
    -not (Test-Path -LiteralPath $PythonExe -PathType Leaf) -or
    [IO.Path]::GetFileName($PythonExe) -ine 'python.exe') {
    throw 'Choose the approved absolute Python 3.12 executable.'
}
$operation = switch ($Action) {
    'ImportConnection' { 'import-connection' }
    default { $Action.ToLowerInvariant() }
}
$command = @($operation,'--root',$InstallRoot)
if ($Action -eq 'Install') {
    if (-not $PackageZip -or $PackageSha256 -cnotmatch '^[a-f0-9]{64}$' -or
        -not $AravisBin -or -not $OriginalRoot -or -not $DataDir) {
        throw 'Supply the package, verified SHA256, approved Aravis, original root and copied data root.'
    }
    $command += @('--package',$PackageZip,'--sha256',$PackageSha256,'--python',$PythonExe,
                  '--aravis',$AravisBin,'--legacy',$OriginalRoot,'--data',$DataDir)
}
if ($Action -eq 'ImportConnection') {
    if (-not $ConnectionFile -or -not $ExpectedStation) {
        throw 'Supply the local owner connection file and expected station ID.'
    }
    $command += @('--connection',$ConnectionFile,'--expected-station',$ExpectedStation)
}
if ($Action -eq 'Start') {
    if ($Production) { $command += '--production' }
    if ($NoBrowser) { $command += '--no-browser' }
}
$dispatcher = Join-Path $PSScriptRoot 'jig-deploy.py'
& $PythonExe -B -I $dispatcher @command
if ($LASTEXITCODE -ne 0) { throw 'Jig deployment action stopped. Review its status.' }
