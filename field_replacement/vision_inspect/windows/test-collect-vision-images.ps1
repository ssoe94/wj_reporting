#requires -Version 5.1
# Windows-only smoke test. Creates a small isolated synthetic tree under TEMP.
[CmdletBinding()]
param()
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$root = [IO.Path]::Combine([IO.Path]::GetTempPath(), 'wj-vision-test-' + [guid]::NewGuid().ToString('N').Substring(0,10))
$pic = Join-Path $root 'Pic'
$raw = [string][char]0x539F + [char]0x56FE
$screen = [string][char]0x622A + [char]0x56FE
$utf8 = [Text.UTF8Encoding]::new($false)
$collector = Join-Path $PSScriptRoot 'collect-vision-images.ps1'
$engine = Join-Path $PSHOME 'powershell.exe'

function New-SyntheticFile([string]$Relative, [int]$Size, [bool]$Old = $true) {
    $path = Join-Path $pic $Relative
    $null = [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($path))
    $bytes = [byte[]]::new($Size)
    $bytes[0] = 66
    $bytes[1] = 77
    [IO.File]::WriteAllBytes($path, $bytes)
    if ($Old) { [IO.File]::SetLastWriteTimeUtc($path, [datetime]::UtcNow.AddHours(-1)) }
    return $path
}

function Assert-True([bool]$Value, [string]$Message) {
    if (-not $Value) { throw $Message }
}

function Invoke-Collector([string[]]$Arguments, [bool]$ExpectSuccess = $true) {
    # The child process uses paths inside this synthetic fixture only.
    $ErrorActionPreference = 'Continue'
    $result = & $engine -NoProfile -NonInteractive -File $collector @Arguments 2>$null
    if ($ExpectSuccess) {
        Assert-True ($LASTEXITCODE -eq 0) 'Collector unexpectedly rejected a synthetic fixture.'
        return ($result -join [char]10)
    }
    Assert-True ($LASTEXITCODE -ne 0) 'Collector should have rejected the synthetic fixture.'
}

$chosen = New-SyntheticFile ('2026.1.2\Cam1\' + $raw + '\OK\20260102090001_1.bmp') 16
$null = New-SyntheticFile ('2026.1.2\Cam1\' + $raw + '\OK\20260102090002_2.bmp') 28
$null = New-SyntheticFile ('2026.1.2\Cam2\' + $raw + '\OK\20260102090003_3.bmp') 16 $false
$null = New-SyntheticFile ('2026.1.2\Cam2\' + $raw + '\NG\20260102090004_4.bmp') 16
$null = New-SyntheticFile ('2026.1.2\Cam1\' + $screen + '\OK\20260102090001_1.png') 16
$null = New-SyntheticFile ('2026.1.2\Cam1\' + $raw + '\OK\._20260102090001_1.bmp') 16
$null = New-SyntheticFile 'Cam1\OK\2026-01-01\20260101090001_7.bmp' 16
$null = New-SyntheticFile 'Cam1\OK\unexpected.bmp' 16
$config = Join-Path $root 'config.ini'
[IO.File]::WriteAllText($config, (@('[SYSTEM]','PicPath=.\Pic','PicDataSave_chk=true','PicOKSave_chk=true',
    '[DATABASE]','Password=SYNTHETIC_NOT_FOR_OUTPUT') -join [char]10), $utf8)
$configHash = (Get-FileHash -LiteralPath $config).Hash
$originalHash = (Get-FileHash -LiteralPath $chosen).Hash

$junction = Join-Path $pic '2026-01-02'
try {
    $null = New-Item -ItemType Junction -Path $junction -Target (Join-Path $pic '2026.1.2')
    $junctionAdded = $true
} catch { $junctionAdded = $false }

$inventory = Join-Path $root 'inventory.json'
$paths = @('-ConfigPath',$config,'-InventoryPath',$inventory)
$day = @('-FromDate','2026-01-02','-ThroughDate','2026-01-02')
$options = @('-MaxFiles','1','-MaxBytes','16')
$rawReport = Invoke-Collector ($paths + $day + $options)
$report = ConvertFrom-Json -InputObject $rawReport
$rawInventory = [IO.File]::ReadAllText($inventory, $utf8)
$plan = ConvertFrom-Json -InputObject $rawInventory
Assert-True ($report.Complete -and $plan.Summary.EnumerationComplete) 'Expected complete inventory.'
Assert-True ($plan.Summary.AppleDoubleSkipped -eq 1 -and $plan.Summary.UnknownImages -eq 1) 'Unexpected ignored file counters.'
if ($junctionAdded) { Assert-True ($plan.Summary.ReparseSkipped -eq 1) 'Junction should be skipped.' }
Assert-True (@($plan.Selected).Count -eq 1 -and $plan.PlannedBytes -eq 16) 'Copy budget or size fallback did not match.'
Assert-True ($plan.Selected[0].RelativePath.EndsWith('20260102090001_1.bmp')) 'Wrong image selected.'
Assert-True ($plan.DeclaredFlags.PicOKSave_chk -eq 'enabled') 'Declared setting not parsed.'
Assert-True ($rawInventory -notlike '*SYNTHETIC_NOT_FOR_OUTPUT*' -and
    $rawInventory -notlike ('*' + $root.Replace('\','\\') + '*')) 'Unexpected source data in inventory.'

$dest = Join-Path $root 'copy'
$hash = $report.InventorySha256
Invoke-Collector ($paths + @('-Copy','-InventorySha256',('0' * 64),'-CopyDirectory',$dest)) $false
Assert-True (-not (Test-Path -LiteralPath $dest)) 'Invalid approval must not create output.'
Invoke-Collector ($paths + @('-Copy','-InventorySha256',$hash,'-CopyDirectory',(Join-Path $pic 'forbidden'))) $false
Invoke-Collector ($paths + @('-Copy','-InventorySha256',$hash,'-CopyDirectory',$dest)) | Out-Null
$target = Join-Path (Join-Path $dest 'images') $plan.Selected[0].RelativePath.Replace('/','\')
Assert-True ((Get-FileHash -LiteralPath $target).Hash -eq $originalHash) 'Copied checksum mismatch.'
$receipt = ConvertFrom-Json -InputObject ([IO.File]::ReadAllText((Join-Path $dest 'copy-receipt.json'), $utf8))
Assert-True ($receipt.Complete -and $receipt.Files -eq 1 -and $receipt.Bytes -eq 16) 'Incomplete receipt.'
Assert-True ((Get-FileHash -LiteralPath $config).Hash -eq $configHash -and
    (Get-FileHash -LiteralPath $chosen).Hash -eq $originalHash) 'Source modified by the collector.'

[IO.File]::SetLastWriteTimeUtc($chosen, [datetime]::UtcNow)
$other = Join-Path $root 'stale'
Invoke-Collector ($paths + @('-Copy','-InventorySha256',$hash,'-CopyDirectory',$other)) $false
Assert-True (-not (Test-Path -LiteralPath $other)) 'Changed source was not stopped in preflight.'
$long = Join-Path $root 'too-long.json'
Invoke-Collector @('-ConfigPath',$config,'-InventoryPath',$long,'-FromDate','2026-01-01','-ThroughDate','2026-01-08') $false
Write-Output ('VISION COLLECTION SYNTHETIC SMOKE OK; fixture retained in TEMP; junction_checked=' + $junctionAdded)
