#requires -Version 5.1
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$ConfigPath,
    [Parameter(Mandatory=$true)][string]$InventoryPath,
    [string]$FromDate,
    [string]$ThroughDate,
    [ValidateSet('Any','Cam1','Cam2')][string]$Camera = 'Any',
    [ValidateSet('OK','NG','Any')][string]$Verdict = 'OK',
    [switch]$IncludeScreenshots,
    [ValidateRange(1,200)][int]$MaxFiles = 40,
    [ValidateRange(1,1073741824)][long]$MaxBytes = 256MB,
    [ValidateRange(120,86400)][int]$MinimumAgeSeconds = 120,
    [switch]$Copy,
    [string]$InventorySha256,
    [string]$CopyDirectory
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$scanLimit = 25000
$culture = [Globalization.CultureInfo]::InvariantCulture
$utf8 = [Text.UTF8Encoding]::new($false, $true)
$rawLeaf = [string][char]0x539F + [char]0x56FE
$screenLeaf = [string][char]0x622A + [char]0x56FE
$settingsKeys = @('PicPath','PicSave_chk','PicOKSave_chk','PicNGSave_chk',
                  'PicDataSave_chk','PicOriSave_chk','PicNOSave_chk','PicSave_DeletePicDays')
$newline = [string][char]10

function Get-LocalPath([string]$Value, [string]$RelativeTo = '') {
    if ([string]::IsNullOrWhiteSpace($Value) -or $Value -match '[\x00-\x1F]') { throw 'invalid_path' }
    $path = $Value.Replace('/', '\')
    if ($path -notmatch '^[A-Za-z]:\\') {
        if (-not $RelativeTo -or $path -match '^[\\]|[:*?"<>|]|(?:^|\\)\.\.(?:\\|$)') {
            throw 'path_not_absolute_local'
        }
        $path = [IO.Path]::Combine($RelativeTo, $path)
    }
    if ($path.Substring(2) -match '[:*?"<>|]|(?:^|\\)\.\.(?:\\|$)') { throw 'invalid_path_component' }
    $path = [IO.Path]::GetFullPath($path)
    $root = [IO.Path]::GetPathRoot($path)
    $drive = [IO.DriveInfo]::new($root)
    if (-not $drive.IsReady -or $drive.DriveType -notin @([IO.DriveType]::Fixed, [IO.DriveType]::Removable)) {
        throw 'drive_not_local'
    }
    if ($path.Length -gt 250) { throw 'windows_path_too_long' }
    if ($path.Length -gt $root.Length) { return $path.TrimEnd('\') }
    return $path
}

function Assert-PathChain([string]$Path, [switch]$MayBeMissing) {
    for ($itemPath = $Path; $itemPath; $itemPath = [IO.Path]::GetDirectoryName($itemPath)) {
        $item = Get-Item -LiteralPath $itemPath -Force -ErrorAction SilentlyContinue
        if ($null -eq $item) {
            if (-not $MayBeMissing) { throw 'local_path_missing' }
        } elseif (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
            throw 'reparse_path_rejected'
        }
    }
}

function Test-Inside([string]$Path, [string]$Parent) {
    $comparison = [StringComparison]::OrdinalIgnoreCase
    return $Path.Equals($Parent, $comparison) -or $Path.StartsWith($Parent.TrimEnd('\') + '\', $comparison)
}

function Assert-OutsideSource([string]$Path, [string]$Source) {
    if ((Test-Inside $Path $Source) -or (Test-Inside $Source $Path)) { throw 'output_overlaps_source' }
}

function Read-SmallFile([string]$Path, [int]$Limit) {
    $stream = [IO.File]::Open($Path, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::Read)
    try {
        if ($stream.Length -gt $Limit) { throw 'metadata_size_limit' }
        $reader = [IO.BinaryReader]::new($stream)
        try { return ,($reader.ReadBytes([int]$stream.Length)) } finally { $reader.Dispose() }
    } finally { $stream.Dispose() }
}

function Get-Sha256([byte[]]$Bytes) {
    $sha = [Security.Cryptography.SHA256]::Create()
    try { return ([BitConverter]::ToString($sha.ComputeHash($Bytes))).Replace('-', '').ToLowerInvariant() }
    finally { $sha.Dispose() }
}

function Read-VisionSettings([string]$Path) {
    Assert-PathChain $Path
    if ([IO.Path]::GetFileName($Path) -ine 'config.ini') { throw 'config_ini_required' }
    $bytes = Read-SmallFile $Path 262144
    if ($bytes.Length -ge 2 -and $bytes[0] -eq 255 -and $bytes[1] -eq 254) {
        $text = [Text.Encoding]::Unicode.GetString($bytes, 2, $bytes.Length - 2)
    } elseif ($bytes.Length -ge 2 -and $bytes[0] -eq 254 -and $bytes[1] -eq 255) {
        $text = [Text.Encoding]::BigEndianUnicode.GetString($bytes, 2, $bytes.Length - 2)
    } else {
        try { $text = $utf8.GetString($bytes).TrimStart([char]0xFEFF) }
        catch [Text.DecoderFallbackException] { $text = [Text.Encoding]::GetEncoding(936).GetString($bytes) }
    }
    $selected = @{}
    $system = $false
    foreach ($line in ($text -split '\r?\n')) {
        if ($line -match '^\s*\[([^]]+)\]\s*(?:[;#].*)?$') {
            $system = $Matches[1].Trim() -ieq 'SYSTEM'
        } elseif ($system -and $line -match '^\s*([A-Za-z0-9_]+)\s*=\s*(.*?)\s*$') {
            $key, $value = $Matches[1], $Matches[2]
            if ($key -notin $settingsKeys) { continue }
            if ($selected.ContainsKey($key)) { throw 'duplicate_picture_setting' }
            $selected[$key] = $value
        }
    }
    if (-not $selected.ContainsKey('PicPath')) { throw 'picture_path_key_missing' }
    $root = Get-LocalPath ($selected['PicPath'].Trim().Trim('"')) ([IO.Path]::GetDirectoryName($Path))
    Assert-PathChain $root
    if (-not [IO.Directory]::Exists($root) -or $root -eq [IO.Path]::GetPathRoot($root)) {
        throw 'picture_directory_required'
    }
    $flags = [ordered]@{}
    foreach ($key in $settingsKeys) {
        if ($key -eq 'PicPath') { continue }
        $value = $selected[$key]
        $flags[$key] = 'unknown'
        if ($key -eq 'PicSave_DeletePicDays') {
            if ($value -match '^\d{1,4}$') { $flags[$key] = [int]$value }
        } elseif ($value -match '^(?:true|1)$') {
            $flags[$key] = 'enabled'
        } elseif ($value -match '^(?:false|0)$') {
            $flags[$key] = 'disabled'
        }
    }
    $identity = Get-Sha256 ($utf8.GetBytes($Path.ToUpperInvariant() + $newline + $root.ToUpperInvariant()))
    return [pscustomobject]@{ Root = $root; SourceIdentity = $identity; DeclaredFlags = $flags }
}

function Read-Date([string]$Value, [string[]]$Formats) {
    [datetime]$parsed = [datetime]::MinValue
    if ([datetime]::TryParseExact($Value, $Formats, $culture, [Globalization.DateTimeStyles]::None, [ref]$parsed)) {
        return $parsed
    }
    return $null
}

function New-Filter([string]$First, [string]$Last, [string]$CameraFilter, [string]$VerdictFilter,
                    [bool]$Screenshots, [int]$FileLimit, [long]$ByteLimit, [int]$StableSeconds) {
    $start = Read-Date $First @('yyyy-MM-dd')
    $end = Read-Date $Last @('yyyy-MM-dd')
    if ($null -eq $start -or $null -eq $end -or $start -gt $end -or ($end - $start).Days -gt 6) {
        throw 'date_range_required_max_seven_days'
    }
    if ($CameraFilter -notin @('Any','Cam1','Cam2') -or $VerdictFilter -notin @('Any','OK','NG') -or
        $FileLimit -lt 1 -or $FileLimit -gt 200 -or $ByteLimit -lt 1 -or $ByteLimit -gt 1GB -or
        $StableSeconds -lt 120 -or $StableSeconds -gt 86400) { throw 'invalid_inventory_limits' }
    return [pscustomobject]@{ From = $start; Through = $end; Camera = $CameraFilter; Verdict = $VerdictFilter;
        Screenshots = $Screenshots; MaxFiles = $FileLimit; MaxBytes = $ByteLimit; MinimumAgeSeconds = $StableSeconds }
}

function Get-ImageKind([string]$Relative) {
    $parts = $Relative -split '\\'
    if ($parts.Count -lt 3 -or $parts.Count -gt 6) { return }
    if ($parts[-1] -notmatch '^(\d{14})_(\d{1,12})\.(bmp|png|jpg|jpeg)$') { return }
    $stamp, $counter, $extension = $Matches[1], $Matches[2], $Matches[3].ToLowerInvariant()
    $localTime = Read-Date $stamp @('yyyyMMddHHmmss')
    if ($null -eq $localTime) { return }
    $folders = $parts[0..($parts.Count - 2)]
    $position = 0
    if ($folders[0] -match '^\d{4}(?:[.-]\d{1,2}){2}$') {
        $day = Read-Date $folders[0] @('yyyy.M.d','yyyy-MM-dd')
        if ($null -eq $day -or $day -ne $localTime.Date) { return }
        $position++
    }
    $cameraName = $folders[$position]
    $position++
    if ($cameraName -notin @('Cam1','Cam2') -or $position -ge $folders.Count) { return }
    $kind = ''
    if ($folders[$position] -eq $rawLeaf) {
        $kind = 'original'
        $position++
    } elseif ($folders[$position] -in @($screenLeaf,'Printscreen','Screenshot')) {
        $kind = 'screen'
        $position++
    }
    if ($position -ge $folders.Count -or $folders[$position] -notin @('OK','NG')) { return }
    $result = $folders[$position].ToUpperInvariant()
    $position++
    if ($position -lt $folders.Count) {
        $day = Read-Date $folders[$position] @('yyyy.M.d','yyyy-MM-dd')
        if ($null -eq $day -or $day -ne $localTime.Date -or $position -ne $folders.Count - 1) { return }
    }
    if ($extension -eq 'bmp' -and $kind -ne 'screen') { $kind = 'original' }
    elseif ($extension -in @('png','jpg','jpeg') -and $kind -eq 'screen') { $kind = 'screen' }
    else { return }
    if ($cameraName -ieq 'Cam1') { $cameraName = 'Cam1' } else { $cameraName = 'Cam2' }
    return [pscustomobject]@{ Camera=$cameraName; Verdict=$result; Kind=$kind; LocalTime=$localTime; Counter=$counter }
}

function Get-Inventory([string]$Source, $Filter) {
    $all = [Collections.Generic.List[object]]::new()
    $pending = [Collections.Generic.Stack[string]]::new()
    $pending.Push($Source)
    $summary = [ordered]@{ Examined=0; ReparseSkipped=0; AppleDoubleSkipped=0;
        UnknownImages=0; Unreadable=0; RecentOrEmpty=0; EnumerationComplete=$true }
    $cutoff = [datetime]::UtcNow.AddSeconds(-$Filter.MinimumAgeSeconds)
    while ($pending.Count -gt 0 -and $summary.EnumerationComplete) {
        $folder = $pending.Pop()
        try {
            Assert-PathChain $folder
            foreach ($entry in ([IO.DirectoryInfo]::new($folder)).EnumerateFileSystemInfos()) {
                $summary.Examined++
                if ($summary.Examined -gt $scanLimit) { $summary.EnumerationComplete = $false; break }
                if ($entry.Name.StartsWith('._', [StringComparison]::Ordinal)) { $summary.AppleDoubleSkipped++; continue }
                if (($entry.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) { $summary.ReparseSkipped++; continue }
                $relative = $entry.FullName.Substring($Source.Length + 1)
                if ($entry -is [IO.DirectoryInfo]) {
                    $within = $true
                    if ($entry.Name -match '^\d{4}(?:[.-]\d{1,2}){2}$') {
                        $on = Read-Date $entry.Name @('yyyy.M.d','yyyy-MM-dd')
                        $within = $null -ne $on -and $on -ge $Filter.From -and $on -le $Filter.Through
                    }
                    if ($within -and ($relative -split '\\').Count -le 5 -and
                        ($entry.Name -in @('Cam1','Cam2','OK','NG','Printscreen','Screenshot',$rawLeaf,$screenLeaf) -or
                         $entry.Name -match '^\d{4}(?:[.-]\d{1,2}){2}$')) { $pending.Push($entry.FullName) }
                    continue
                }
                if ($entry.Extension -notin @('.bmp','.png','.jpg','.jpeg')) { continue }
                $kind = Get-ImageKind $relative
                if ($null -eq $kind) { $summary.UnknownImages++; continue }
                if ($kind.LocalTime.Date -lt $Filter.From -or $kind.LocalTime.Date -gt $Filter.Through) { continue }
                $size = $entry.Length
                $writeTime = $entry.LastWriteTimeUtc
                $stable = $size -gt 0 -and $writeTime -le $cutoff
                if (-not $stable) { $summary.RecentOrEmpty++ }
                $all.Add([pscustomobject]@{ RelativePath=$relative.Replace('\','/'); Camera=$kind.Camera;
                    Verdict=$kind.Verdict; Kind=$kind.Kind; CaptureLocal=$kind.LocalTime.ToString('s', $culture);
                    Counter=$kind.Counter; Bytes=$size; LastWriteTicks=$writeTime.Ticks.ToString($culture); LastWriteUtc=$writeTime.ToString('o', $culture); Stable=$stable })
            }
        } catch {
            $summary.Unreadable++
        }
    }
    if ($summary.Unreadable) { $summary.EnumerationComplete = $false }
    $counts = @($all | Group-Object -Property Camera,Verdict,Kind | ForEach-Object {
        $one = $_.Group[0]
        $first = $one.CaptureLocal
        $last = $first
        foreach ($member in $_.Group) {
            if ([string]::CompareOrdinal($member.CaptureLocal, $first) -lt 0) { $first = $member.CaptureLocal }
            if ([string]::CompareOrdinal($member.CaptureLocal, $last) -gt 0) { $last = $member.CaptureLocal }
        }
        [pscustomobject]@{ Camera=$one.Camera; Verdict=$one.Verdict; Kind=$one.Kind; Files=$_.Count;
                          Stable=@($_.Group | Where-Object Stable).Count; Bytes=[long](($_.Group | Measure-Object Bytes -Sum).Sum);
                          EarliestCaptureLocal=$first; LatestCaptureLocal=$last }
    })
    $selected = [Collections.Generic.List[object]]::new()
    [long]$bytes = 0
    $eligible = $all | Where-Object {
        $_.Stable -and ($Filter.Camera -eq 'Any' -or $Filter.Camera -eq $_.Camera) -and
        ($Filter.Verdict -eq 'Any' -or $Filter.Verdict -eq $_.Verdict) -and ($Filter.Screenshots -or $_.Kind -eq 'original')
    } | Sort-Object -Property @{Expression='CaptureLocal';Descending=$true},RelativePath
    foreach ($row in $eligible) {
        if ($selected.Count -ge $Filter.MaxFiles) { break }
        if ($row.Bytes -le $Filter.MaxBytes - $bytes) { $selected.Add($row); $bytes += $row.Bytes }
    }
    return [pscustomobject]@{ Summary=$summary; Counts=$counts; Selected=$selected.ToArray(); PlannedBytes=$bytes }
}

function Write-NewText([string]$Path, [string]$Text) {
    $stream = [IO.File]::Open($Path, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
    try {
        $bytes = $utf8.GetBytes($Text)
        $stream.Write($bytes, 0, $bytes.Length)
    } finally { $stream.Dispose() }
}

function Get-CheckedSource([string]$Root, $Row, $Filter) {
    $relative = [string]$Row.RelativePath
    if ($relative.Length -gt 180 -or $relative -match '[:\\<>*?"|]|(?:^|/)\.\.?(?:/|$)') {
        throw 'invalid_relative_image'
    }
    $native = $relative.Replace('/', '\')
    $kind = Get-ImageKind $native
    if ($null -eq $kind -or $kind.LocalTime.Date -lt $Filter.From -or $kind.LocalTime.Date -gt $Filter.Through -or
        ($Filter.Camera -ne 'Any' -and $Filter.Camera -ne $kind.Camera) -or
        ($Filter.Verdict -ne 'Any' -and $Filter.Verdict -ne $kind.Verdict) -or
        (-not $Filter.Screenshots -and $kind.Kind -ne 'original')) { throw 'entry_outside_approved_filter' }
    $path = Get-LocalPath ([IO.Path]::Combine($Root, $native))
    if (-not (Test-Inside $path $Root)) { throw 'entry_outside_picture_folder' }
    Assert-PathChain $path
    $info = [IO.FileInfo]::new($path)
    if (-not $info.Exists -or $info.Length -ne $Row.Bytes -or
        $info.LastWriteTimeUtc.Ticks.ToString($culture) -cne $Row.LastWriteTicks -or
        $info.LastWriteTimeUtc -gt [datetime]::UtcNow.AddSeconds(-$Filter.MinimumAgeSeconds)) {
        throw 'image_changed_since_inventory'
    }
    return $path
}

function Copy-VerifiedImage([string]$Source, [string]$Destination, [long]$ExpectedBytes) {
    $inputFile = [IO.File]::Open($Source, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::Read)
    try {
        if ($inputFile.Length -ne $ExpectedBytes) { throw 'image_length_changed' }
        $outputFile = [IO.File]::Open($Destination, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
        try {
            $sha = [Security.Cryptography.SHA256]::Create()
            try {
                $buffer = [byte[]]::new(131072)
                [long]$total = 0
                while (($read = $inputFile.Read($buffer, 0, $buffer.Length)) -gt 0) {
                    $total += $read
                    if ($total -gt $ExpectedBytes) { throw 'image_length_changed' }
                    $null = $sha.TransformBlock($buffer, 0, $read, $buffer, 0)
                    $outputFile.Write($buffer, 0, $read)
                }
                if ($total -ne $ExpectedBytes) { throw 'image_length_changed' }
                $null = $sha.TransformFinalBlock([byte[]]::new(0), 0, 0)
                $outputFile.Flush()
                $digest = ([BitConverter]::ToString($sha.Hash)).Replace('-', '').ToLowerInvariant()
            } finally { $sha.Dispose() }
        } finally { $outputFile.Dispose() }
        if ((Get-FileHash -LiteralPath $Destination -Algorithm SHA256).Hash.ToLowerInvariant() -cne $digest) {
            throw 'copied_checksum_mismatch'
        }
        return $digest
    } finally { $inputFile.Dispose() }
}

function Invoke-InventoryCopy($Plan, $Settings, [string]$Destination, [string]$ApprovedDigest) {
    if ($Plan.Schema -ne 1 -or $Plan.SourceIdentity -cne $Settings.SourceIdentity -or
        $Plan.Summary.EnumerationComplete -ne $true) { throw 'inventory_incomplete_or_mismatched' }
    if ($Plan.Filter.Screenshots -isnot [bool]) { throw 'invalid_inventory_limits' }
    $filter = New-Filter $Plan.Filter.From $Plan.Filter.Through $Plan.Filter.Camera $Plan.Filter.Verdict $Plan.Filter.Screenshots $Plan.Filter.MaxFiles $Plan.Filter.MaxBytes $Plan.Filter.MinimumAgeSeconds
    $rows = @($Plan.Selected)
    if ($rows.Count -lt 1 -or $rows.Count -gt $filter.MaxFiles) { throw 'inventory_has_no_bounded_selection' }
    [long]$bytes = 0
    $seen = @{}
    foreach ($row in $rows) {
        if (($row.Bytes -isnot [int] -and $row.Bytes -isnot [long]) -or $row.Bytes -lt 1 -or
            $row.Bytes -gt $filter.MaxBytes - $bytes -or $seen.ContainsKey($row.RelativePath)) {
            throw 'invalid_inventory_selection'
        }
        $seen[$row.RelativePath] = $true
        $bytes += $row.Bytes
        $null = Get-CheckedSource $Settings.Root $row $filter
    }
    if ($bytes -ne $Plan.PlannedBytes) { throw 'inventory_byte_count_mismatch' }
    Assert-OutsideSource $Destination $Settings.Root
    Assert-PathChain ([IO.Path]::GetDirectoryName($Destination))
    Assert-PathChain $Destination -MayBeMissing
    if (Test-Path -LiteralPath $Destination) { throw 'copy_destination_already_exists' }
    if (([IO.DriveInfo]::new([IO.Path]::GetPathRoot($Destination))).AvailableFreeSpace -lt $bytes + 512MB) {
        throw 'destination_free_space_below_margin'
    }
    $null = [IO.Directory]::CreateDirectory($Destination)
    $hashes = [Collections.Generic.List[string]]::new()
    foreach ($row in $rows) {
        $origin = Get-CheckedSource $Settings.Root $row $filter
        $relative = 'images/' + $row.RelativePath
        $target = Get-LocalPath ([IO.Path]::Combine($Destination, $relative.Replace('/','\')))
        $parent = [IO.Path]::GetDirectoryName($target)
        Assert-PathChain $parent -MayBeMissing
        $null = [IO.Directory]::CreateDirectory($parent)
        Assert-PathChain $parent
        $digest = Copy-VerifiedImage $origin $target $row.Bytes
        $null = Get-CheckedSource $Settings.Root $row $filter
        $hashes.Add($digest + '  ' + $relative)
    }
    Write-NewText ([IO.Path]::Combine($Destination,'SHA256SUMS')) (($hashes -join $newline) + $newline)
    $receipt = [ordered]@{ Schema=1; InventorySha256=$ApprovedDigest; Files=$rows.Count; Bytes=$bytes; Complete=$true }
    Write-NewText ([IO.Path]::Combine($Destination,'copy-receipt.json')) (($receipt | ConvertTo-Json -Compress) + $newline)
    return $receipt
}

$stage = 'settings'
try {
    $config = Get-LocalPath $ConfigPath
    $settings = Read-VisionSettings $config
    $inventory = Get-LocalPath $InventoryPath
    Assert-OutsideSource $inventory $settings.Root
    if ($inventory -ieq $config) { throw 'inventory_is_configuration' }
    if ($Copy) {
        $stage = 'reviewed_copy'
        if (-not $CopyDirectory -or $InventorySha256 -notmatch '^[A-Fa-f0-9]{64}$') { throw 'approved_inventory_sha_required' }
        Assert-PathChain $inventory
        $inventoryBytes = Read-SmallFile $inventory 4MB
        $digest = Get-Sha256 $inventoryBytes
        if ($digest -ine $InventorySha256) { throw 'inventory_sha_mismatch' }
        $plan = ConvertFrom-Json -InputObject ($utf8.GetString($inventoryBytes))
        $reply = Invoke-InventoryCopy $plan $settings (Get-LocalPath $CopyDirectory) $digest
        $reply | ConvertTo-Json -Compress
    } else {
        $stage = 'inventory'
        if ($CopyDirectory -or $InventorySha256) { throw 'copy_requires_explicit_switch' }
        $filter = New-Filter $FromDate $ThroughDate $Camera $Verdict $IncludeScreenshots.IsPresent $MaxFiles $MaxBytes $MinimumAgeSeconds
        Assert-PathChain ([IO.Path]::GetDirectoryName($inventory))
        Assert-PathChain $inventory -MayBeMissing
        $found = Get-Inventory $settings.Root $filter
        $plan = [ordered]@{ Schema=1; SourceIdentity=$settings.SourceIdentity; InventoryAtUtc=[datetime]::UtcNow.ToString('o');
            DeclaredFlags=$settings.DeclaredFlags; Filter=[ordered]@{
                From=$FromDate; Through=$ThroughDate; Camera=$Camera; Verdict=$Verdict; Screenshots=$IncludeScreenshots.IsPresent;
                MaxFiles=$MaxFiles; MaxBytes=$MaxBytes; MinimumAgeSeconds=$MinimumAgeSeconds
            }; Summary=$found.Summary; Counts=$found.Counts; Selected=$found.Selected; PlannedBytes=$found.PlannedBytes }
        $json = ($plan | ConvertTo-Json -Depth 7) + $newline
        Write-NewText $inventory $json
        [ordered]@{ Mode='inventory'; InventorySha256=(Get-Sha256 ($utf8.GetBytes($json)));
            Complete=$found.Summary.EnumerationComplete; Selected=$found.Selected.Count; PlannedBytes=$found.PlannedBytes;
            Counts=$found.Counts; DeclaredFlags=$settings.DeclaredFlags; Summary=$found.Summary } | ConvertTo-Json -Depth 5
    }
} catch {
    # Exception arguments can contain local paths or configuration values.
    $code = $_.Exception.Message
    if ($code -cnotmatch '^[a-z][a-z0-9_]{2,60}$') { $code = 'local_io_or_manifest_invalid' }
    [Console]::Error.WriteLine("VISION COLLECTION ERROR [$stage/$code]")
    exit 1
}
