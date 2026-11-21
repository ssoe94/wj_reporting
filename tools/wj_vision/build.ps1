[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$CognexDir,
    [Parameter(Mandatory=$true)][string]$MvsDir,
    [Parameter(Mandatory=$true)][ValidateSet('x86','x64')][string]$Architecture,
    [Parameter(Mandatory=$true)][string]$OutputDir
)
$ErrorActionPreference = 'Stop'
$cognex = (Resolve-Path -LiteralPath $CognexDir).ProviderPath
$mvs = (Resolve-Path -LiteralPath $MvsDir).ProviderPath
$framework = if ($Architecture -eq 'x64') { 'Framework64' } else { 'Framework' }
$csc = Join-Path $env:WINDIR ('Microsoft.NET\' + $framework + '\v4.0.30319\csc.exe')
if (-not (Test-Path -LiteralPath $csc -PathType Leaf)) { throw 'The Windows .NET Framework compiler is required.' }
$release = (Get-ItemProperty -LiteralPath 'HKLM:\SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full').Release
if ($release -lt 528040) { throw '.NET Framework 4.8 or later is required.' }
$required = @(
    (Join-Path $cognex 'Cognex.VisionPro.dll'),
    (Join-Path $cognex 'Cognex.VisionPro.Core.dll'),
    (Join-Path $cognex 'Cognex.VisionPro.CorePlus.dll'),
    (Join-Path $cognex 'Cognex.VisionPro.ToolGroup.dll'),
    (Join-Path $mvs 'MvCamCtrl.NET.dll')
)
foreach ($dll in $required) {
    if (-not (Test-Path -LiteralPath $dll -PathType Leaf)) { throw ('Missing installed SDK assembly: ' + [IO.Path]::GetFileName($dll)) }
}
if (Test-Path -LiteralPath $OutputDir) { throw 'Choose a new trial output directory.' }
$dir = (New-Item -ItemType Directory -Path $OutputDir).FullName
$exe = Join-Path $dir 'WJ-Vision.exe'
$sources = @('Program.cs','MvsCamera.cs','VppInspection.cs','PlcResult.cs','ProtocolChecks.cs') | ForEach-Object { Join-Path $PSScriptRoot $_ }
$refs = @('System.dll','System.Core.dll','System.Drawing.dll','System.Windows.Forms.dll') + $required
$options = @('/nologo','/codepage:65001','/langversion:5','/target:winexe',('/platform:' + $Architecture),('/out:' + $exe))
$referenceArgs = @($refs | ForEach-Object { '/reference:' + $_ })
& $csc @options @referenceArgs @sources
if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $exe -PathType Leaf)) { throw 'Prototype compilation failed. Do not start either trial mode.' }
[IO.File]::WriteAllLines((Join-Path $dir 'sdk-paths.txt'), @($cognex,$mvs))
Write-Output 'WJ-Vision.exe compiled. Installed SDK assemblies remain in place. PLC output defaults to off.'
