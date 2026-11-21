# Windows PowerShell 5.1. Close this script without changes when a precondition fails.
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][ValidateSet('install','verify','rollback')][string]$Action,
    [Parameter(Mandatory=$true)][ValidateSet('imm10','imm11')][string]$Slot,
    [string]$PackageZip,
    [string]$PackageSha256,
    [string]$StationId,
    [string]$OperatorSid,
    [string]$OperatorDesktop,
    [ValidateSet('ko','zh')][string]$Language='ko',
    [ValidateRange(1024,65535)][int]$Port=8774,
    [string]$BarcodeDb,
    [string]$BarcodeLog,
    [string]$WeighScans,
    [string]$WeighLogs,
    [string]$WeighProduction,
    [string]$VisionRoot,
    [switch]$RequestStop
)

$ErrorActionPreference = 'Stop'
$prefix = 'C:\WJ'
$root = Join-Path $prefix ('FieldPilot-' + $Slot)
$marker = '.wj-field-pilot.json'
$encoding = [Text.UTF8Encoding]::new($false)
$shortcutName = 'WJ Field Pilot ' + $Slot + '.lnk'
$systemSid = [Security.Principal.SecurityIdentifier]::new('S-1-5-18')
$adminSid = [Security.Principal.SecurityIdentifier]::new('S-1-5-32-544')

function Test-Inside([string]$Child, [string]$Parent) {
    return $Child.StartsWith(($Parent.TrimEnd('\') + '\'), [StringComparison]::OrdinalIgnoreCase)
}

function Get-LocalPath([string]$Path, [bool]$MustExist=$true, [string]$Kind='any') {
    if (-not $Path -or $Path -notmatch '^[A-Za-z]:\\[^:]' -or $Path.Substring(2).Contains(':')) {
        throw 'A fully qualified local path is required.'
    }
    $full = [IO.Path]::GetFullPath($Path).TrimEnd('\')
    $drive = [IO.DriveInfo]::new([IO.Path]::GetPathRoot($full))
    if ($drive.DriveType -ne [IO.DriveType]::Fixed) { throw 'Only a local fixed disk is allowed.' }
    $probe = $full
    while ($probe -and $probe.Length -gt 2) {
        try {
            $attrs = [IO.File]::GetAttributes($probe)
            if ($attrs -band [IO.FileAttributes]::ReparsePoint) { throw 'Reparse paths are rejected.' }
        } catch [IO.FileNotFoundException] {} catch [IO.DirectoryNotFoundException] {}
        $probe = [IO.Path]::GetDirectoryName($probe)
    }
    if ($MustExist) {
        if ($Kind -eq 'file' -and -not [IO.File]::Exists($full)) { throw 'Required file is missing.' }
        if ($Kind -eq 'directory' -and -not [IO.Directory]::Exists($full)) { throw 'Required folder is missing.' }
        if ($Kind -eq 'any' -and -not ([IO.File]::Exists($full) -or [IO.Directory]::Exists($full))) {
            throw 'Required path is missing.'
        }
    }
    return $full
}

function Get-Operator([string]$SidText, [string]$DesktopOverride) {
    if ($SidText -notmatch '^S-1-5-21-(?:\d+-){3}\d+$' -and $SidText -notmatch '^S-1-12-1-(?:\d+-){3}\d+$') {
        throw 'Supply the SID of the intended operator profile.'
    }
    $sid = [Security.Principal.SecurityIdentifier]::new($SidText)
    $profiles = @(Get-CimInstance -ClassName Win32_UserProfile -Filter "SID='$SidText'" -OperationTimeoutSec 6)
    if ($profiles.Count -ne 1 -or $profiles[0].Special) { throw 'Exactly one ordinary operator profile is required.' }
    $profile = Get-LocalPath $profiles[0].LocalPath $true 'directory'
    $desktopCandidate = Join-Path $profile 'Desktop'
    if ($DesktopOverride) { $desktopCandidate = $DesktopOverride }
    $desktop = Get-LocalPath $desktopCandidate $true 'directory'
    if (-not (Test-Inside $desktop $profile)) { throw 'Operator Desktop must be inside the selected profile.' }
    return [pscustomobject]@{ Sid=$sid; Desktop=$desktop }
}

function Set-PilotDirectoryAcl([string]$Path, [Security.Principal.SecurityIdentifier]$Sid, [bool]$WritableByOperator) {
    $acl = [Security.AccessControl.DirectorySecurity]::new()
    $acl.SetOwner($adminSid)
    $acl.SetAccessRuleProtection($true,$false)
    $inherit = [Security.AccessControl.InheritanceFlags]'ContainerInherit, ObjectInherit'
    $operatorRights = [Security.AccessControl.FileSystemRights]::ReadAndExecute
    if ($WritableByOperator) { $operatorRights = [Security.AccessControl.FileSystemRights]::Modify }
    foreach ($principal in @($systemSid,$adminSid,$Sid)) {
        $rights = [Security.AccessControl.FileSystemRights]::FullControl
        if ($principal -eq $Sid) { $rights = $operatorRights }
        $rule = [Security.AccessControl.FileSystemAccessRule]::new(
            $principal,$rights,$inherit,[Security.AccessControl.PropagationFlags]::None,
            [Security.AccessControl.AccessControlType]::Allow)
        $acl.AddAccessRule($rule)
    }
    [IO.Directory]::SetAccessControl($Path,$acl)
}

function Get-RelativePayloadPath([string]$Value) {
    if (-not $Value -or $Value.Length -gt 170 -or $Value.Contains('\') -or $Value.StartsWith('/')) {
        throw 'Invalid relative payload path.'
    }
    foreach ($part in $Value.Split('/')) {
        if ($part -in @('','.','..') -or $part.EndsWith('.') -or $part.EndsWith(' ') -or
            $part.StartsWith(' ') -or $part.IndexOfAny([IO.Path]::GetInvalidFileNameChars()) -ge 0 -or
            $part -match '(?i)^(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)') {
            throw 'Invalid payload path segment.'
        }
    }
    if ($Value -match '(?i)^(?:data(?:/|$)|\.wj-field-pilot\.json$)' -or
        ([IO.Path]::GetFileName($Value) -match '(?i)^\.env(?:\.|$)')) {
        throw 'Unexpected writable or credential file in package.'
    }
    return $Value.Replace('/','\')
}

function Get-ExpectedHashes([string]$Top) {
    $manifest = Get-LocalPath (Join-Path $Top 'SHA256SUMS') $true 'file'
    if (([IO.FileInfo]::new($manifest)).Length -gt 524288) { throw 'Manifest is too large.' }
    $hashes = [Collections.Generic.Dictionary[string,string]]::new([StringComparer]::OrdinalIgnoreCase)
    foreach ($line in [IO.File]::ReadAllLines($manifest,$encoding)) {
        if ([string]::IsNullOrWhiteSpace($line)) { continue }
        if ($line -notmatch '^([A-Fa-f0-9]{64})[ \t]+\*?(.+)$') { throw 'Invalid SHA256SUMS entry.' }
        $sha = $Matches[1]
        $relative = Get-RelativePayloadPath $Matches[2]
        if ($relative -ieq 'SHA256SUMS' -or $hashes.ContainsKey($relative)) { throw 'Duplicate manifest file.' }
        $hashes.Add($relative,$sha.ToLowerInvariant())
    }
    foreach ($mandatory in @('python\python.exe','field_pilot\__main__.py','field_agent\__init__.py','start.cmd','stop.cmd')) {
        if (-not $hashes.ContainsKey($mandatory)) { throw 'Required runtime file is not in manifest.' }
    }
    return ,$hashes
}

function Test-Payload([string]$Top, [hashtable]$ArchiveFiles=$null) {
    $hashes = Get-ExpectedHashes $Top
    if ($ArchiveFiles -and $ArchiveFiles.Count -ne $hashes.Count+1) { throw 'Manifest and ZIP file count mismatch.' }
    foreach ($key in $hashes.Keys) {
        if ($ArchiveFiles -and -not $ArchiveFiles.ContainsKey($key)) { throw 'ZIP is missing a manifest file.' }
        $p = Get-LocalPath (Join-Path $Top $key) $true 'file'
        if ((Get-FileHash -LiteralPath $p -Algorithm SHA256).Hash.ToLowerInvariant() -ne $hashes[$key]) {
            throw 'Payload hash verification failed.'
        }
    }
    return $hashes.Count
}

function Expand-Payload([IO.Stream]$Zip, [string]$Destination) {
    Add-Type -AssemblyName System.IO.Compression
    $archive = [IO.Compression.ZipArchive]::new($Zip,[IO.Compression.ZipArchiveMode]::Read,$true,$encoding)
    $files = @{}
    $total = 0L
    try {
        if ($archive.Entries.Count -gt 4096) { throw 'ZIP contains too many entries.' }
        foreach ($entry in $archive.Entries) {
            if ($entry.FullName.EndsWith('/')) {
                [void](Get-RelativePayloadPath $entry.FullName.TrimEnd('/'))
                if ($entry.Length -ne 0) { throw 'Invalid ZIP directory.' }
                continue
            }
            $relative = Get-RelativePayloadPath $entry.FullName
            if ($files.ContainsKey($relative)) { throw 'Duplicate ZIP file.' }
            $total += $entry.Length
            if ($entry.Length -gt 64MB -or $total -gt 256MB) { throw 'ZIP exceeds extraction limit.' }
            $to = Join-Path $Destination $relative
            [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($to))
            $src = $entry.Open()
            $dst = $null
            try {
                $dst = [IO.File]::Open($to,[IO.FileMode]::CreateNew,[IO.FileAccess]::Write,[IO.FileShare]::None)
                $buffer = New-Object byte[] 131072
                $written = 0L
                while (($got = $src.Read($buffer,0,$buffer.Length)) -gt 0) {
                    $written += $got
                    if ($written -gt $entry.Length) { throw 'ZIP uncompressed size mismatch.' }
                    $dst.Write($buffer,0,$got)
                }
                if ($written -ne $entry.Length) { throw 'ZIP uncompressed size mismatch.' }
            } finally { if ($dst) { $dst.Dispose() }; $src.Dispose() }
            $files[$relative] = $true
        }
    } finally { $archive.Dispose() }
    if (-not $files.ContainsKey('SHA256SUMS')) { throw 'Package is missing SHA256SUMS.' }
    return (Test-Payload $Destination $files)
}

function Read-SmallJson([string]$Path) {
    $p = Get-LocalPath $Path $true 'file'
    if (([IO.FileInfo]::new($p)).Length -gt 262144) { throw 'JSON status is too large.' }
    return ([IO.File]::ReadAllText($p,$encoding) | ConvertFrom-Json)
}

function Get-PilotIdentity {
    [void](Get-LocalPath $root $true 'directory')
    $id = Read-SmallJson (Join-Path $root $marker)
    if ($id.schema -ne 'wj.field-pilot.install.v1' -or $id.slot -ne $Slot -or $id.installRoot -ine $root -or
        $id.operatorSid -notmatch '^S-1-(?:5-21|12-1)-[0-9-]+$' -or $id.packageSha256 -notmatch '^[0-9a-f]{64}$') {
        throw 'Install identity check failed.'
    }
    return $id
}

function Get-PilotProcesses {
    $python = Join-Path $root 'python\python.exe'
    return @(Get-CimInstance -ClassName Win32_Process -Filter "Name='python.exe'" -OperationTimeoutSec 6 |
        Where-Object { $_.ExecutablePath -ieq $python } | Select-Object Name,ProcessId)
}

function Get-KnownProcessPresence {
    $names = @('BarcodeManager.exe','Weight Label Station.exe','WeightLabelStation.exe','Weight_Label_Station.exe','SLV_Standard.exe')
    $filter = ($names | ForEach-Object { "Name='$_'" }) -join ' OR '
    return @(Get-CimInstance -ClassName Win32_Process -Filter $filter -OperationTimeoutSec 6 | Select-Object Name,ProcessId,ParentProcessId)
}

function Get-SerialPresence {
    $ports = @{}
    foreach ($serial in @(Get-CimInstance -ClassName Win32_SerialPort -OperationTimeoutSec 6)) {
        if ($serial.DeviceID -match '^COM[1-9][0-9]{0,3}$') {
            $ports[$serial.DeviceID] = [ordered]@{ port=$serial.DeviceID; cimStatus=$serial.Status; registered=$false }
        }
    }
    # USB serial adapters can be missing from Win32_SerialPort. Read the
    # kernel's registered port names without opening or changing any port.
    $key = [Microsoft.Win32.Registry]::LocalMachine.OpenSubKey('HARDWARE\DEVICEMAP\SERIALCOMM',$false)
    if ($key) {
        try {
            foreach ($name in $key.GetValueNames()) {
                $value = $key.GetValue($name)
                if ($value -is [string] -and $value -match '^COM[1-9][0-9]{0,3}$') {
                    if (-not $ports.ContainsKey($value)) {
                        $ports[$value] = [ordered]@{ port=$value; cimStatus=$null; registered=$false }
                    }
                    $ports[$value].registered = $true
                }
            }
        } finally { $key.Dispose() }
    }
    return @($ports.Values | Sort-Object port)
}

function Test-Shortcut([string]$Path) {
    if (-not [IO.File]::Exists($Path)) { return $false }
    [void](Get-LocalPath $Path $true 'file')
    $wsh = New-Object -ComObject WScript.Shell
    $link = $wsh.CreateShortcut($Path)
    return ($link.TargetPath -ieq (Join-Path $root 'start.cmd') -and $link.WorkingDirectory -ieq $root -and
        [string]::IsNullOrEmpty($link.Arguments))
}

function Get-SourcePath([string]$Value, [string]$Kind) {
    if (-not $Value) { return $null }
    $p = Get-LocalPath $Value $true $Kind
    if ($p -ieq $prefix -or (Test-Inside $p $prefix)) { throw 'Source must be outside the pilot install namespace.' }
    return $p
}

if ($Action -in @('install','rollback')) {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = [Security.Principal.WindowsPrincipal]::new($identity)
    if ($identity.User -ne $systemSid -and -not $principal.IsInRole($adminSid)) {
        throw 'SYSTEM or an elevated Windows administrator is required.'
    }
}

if ($Action -eq 'install') {
    if ($PackageSha256 -notmatch '^[A-Fa-f0-9]{64}$') { throw 'Trusted ZIP SHA-256 is required.' }
    if ($StationId -notmatch '^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$') { throw 'Valid non-sensitive station ID is required.' }
    $operator = Get-Operator $OperatorSid $OperatorDesktop
    if ($BarcodeLog -and -not $BarcodeDb) { throw 'Specify the barcode database with the barcode log.' }
    if ($WeighProduction -and -not $WeighScans) { throw 'Specify the weighing scans DB alongside the optional production DB.' }
    $config = [ordered]@{
        station_id=$StationId; language=$Language; port=$Port
        barcode_db=(Get-SourcePath $BarcodeDb 'file')
        barcode_log=(Get-SourcePath $BarcodeLog 'file')
        weigh_scans=(Get-SourcePath $WeighScans 'file')
        weigh_logs=(Get-SourcePath $WeighLogs 'directory')
        weigh_production=(Get-SourcePath $WeighProduction 'file')
        vision_root=(Get-SourcePath $VisionRoot 'directory')
    }
    $package = Get-LocalPath $PackageZip $true 'file'
    [void](Get-LocalPath $prefix $false 'directory')
    [void](Get-LocalPath $root $false 'directory')
    if (Test-Path -LiteralPath $root) { throw 'Pilot destination already exists.' }
    $shortcut = Join-Path $operator.Desktop $shortcutName
    if (Test-Path -LiteralPath $shortcut) { throw 'Pilot shortcut already exists.' }
    [void][IO.Directory]::CreateDirectory($prefix)
    $stage = Join-Path $prefix ('.wj-field-pilot-stage-' + [Guid]::NewGuid().ToString('N'))
    $shortcutTemp = Join-Path $operator.Desktop ('.wj-field-pilot-' + [Guid]::NewGuid().ToString('N') + '.lnk')
    $moved = $false
    $published = $false
    $packageStream = $null
    try {
        # Hash and unpack from the same server-side handle. FileShare.Read does
        # not permit a local process to replace or rewrite the verified ZIP.
        $packageStream = [IO.File]::Open($package,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read)
        if ($packageStream.Length -gt 256MB) { throw 'ZIP exceeds the package size cap.' }
        $algorithm = [Security.Cryptography.SHA256]::Create()
        try { $actualHash = [BitConverter]::ToString($algorithm.ComputeHash($packageStream)).Replace('-','') }
        finally { $algorithm.Dispose() }
        if ($actualHash -ine $PackageSha256) { throw 'ZIP SHA-256 does not match.' }
        $packageStream.Position = 0L
        [void][IO.Directory]::CreateDirectory($stage)
        Set-PilotDirectoryAcl $stage $operator.Sid $false
        $verified = Expand-Payload $packageStream $stage
        $data = Join-Path $stage 'data'
        [void][IO.Directory]::CreateDirectory($data)
        Set-PilotDirectoryAcl $data $operator.Sid $true
        [IO.File]::WriteAllText((Join-Path $data 'pilot.json'),($config | ConvertTo-Json -Depth 4),$encoding)
        $id = [ordered]@{
            schema='wj.field-pilot.install.v1'; slot=$Slot; installRoot=$root
            packageSha256=$PackageSha256.ToLowerInvariant(); operatorSid=$OperatorSid; desktop=$operator.Desktop
        }
        [IO.File]::WriteAllText((Join-Path $stage $marker),($id | ConvertTo-Json -Depth 4),$encoding)
        [IO.Directory]::Move($stage,$root)
        $moved = $true
        $wsh = New-Object -ComObject WScript.Shell
        $link = $wsh.CreateShortcut($shortcutTemp)
        $link.TargetPath = Join-Path $root 'start.cmd'
        $link.WorkingDirectory = $root
        $link.Description = 'WJ field pilot / WJ 현장 모니터링 / WJ 现场监控'
        $link.Save()
        if (-not (Test-Shortcut $shortcutTemp)) { throw 'Pilot shortcut verification failed.' }
        [IO.File]::Move($shortcutTemp,$shortcut)
        $published = $true
    } finally {
        if ($packageStream) { $packageStream.Dispose() }
        if ([IO.File]::Exists($shortcutTemp)) { [IO.File]::Delete($shortcutTemp) }
        if ([IO.Directory]::Exists($stage)) { [IO.Directory]::Delete($stage,$true) }
        if ($moved -and -not $published) { [IO.Directory]::Delete($root,$true) }
    }
    @{ action='install'; slot=$Slot; installed=$true; verifiedPayloadFiles=$verified; program=$root; started=$false } | ConvertTo-Json -Depth 5
} elseif ($Action -eq 'verify') {
    $id = Get-PilotIdentity
    $verified = Test-Payload $root
    $data = Get-LocalPath (Join-Path $root 'data') $true 'directory'
    $statusPath = Join-Path $data 'status.json'
    $lastWriteUtc = $null
    $statusAgeSeconds = $null
    $heartbeatAttempt = 'not_observed'
    $heartbeatReason = $null
    if ([IO.File]::Exists($statusPath)) {
        $status = Read-SmallJson $statusPath
        $modified = ([IO.FileInfo]::new($statusPath)).LastWriteTimeUtc
        $lastWriteUtc = $modified.ToString('o')
        $statusAgeSeconds = [int][Math]::Max(0,([DateTime]::UtcNow - $modified).TotalSeconds)
        if ($status.heartbeat -in @('offline_verification','connection_not_configured','connection_invalid','waiting','accepted','failed')) {
            $heartbeatAttempt = $status.heartbeat
        }
        if (($status.PSObject.Properties['heartbeat_error']) -and $status.heartbeat_error -match '^[A-Za-z0-9_-]{1,80}$') {
            $heartbeatReason = $status.heartbeat_error
        }
    }
    $logRoot = Join-Path $data 'logs'
    $logs = @()
    if ([IO.Directory]::Exists($logRoot)) {
        [void](Get-LocalPath $logRoot $true 'directory')
        $logs = @(Get-ChildItem -LiteralPath $logRoot -File -Filter '*.jsonl' |
            Where-Object { -not ($_.Attributes -band [IO.FileAttributes]::ReparsePoint) } |
            Sort-Object LastWriteTimeUtc -Descending | Select-Object -First 8 |
            ForEach-Object { @{ name=$_.Name; size=$_.Length; modifiedUtc=$_.LastWriteTimeUtc.ToString('o') } })
    }
    $desktop = Get-LocalPath $id.desktop $true 'directory'
    $running = @(Get-PilotProcesses)
    $runningStatus = 'stopped'
    if ($running.Count -gt 0) { $runningStatus = 'running' }
    @{
        action='verify'; slot=$Slot; verifiedPayloadFiles=$verified
        pilotProcesses=$running; knownLegacyProcesses=@(Get-KnownProcessPresence)
        shortcutMatches=(Test-Shortcut (Join-Path $desktop $shortcutName)); logs=$logs
        statusModifiedUtc=$lastWriteUtc; statusAgeSeconds=$statusAgeSeconds; state=$runningStatus
        heartbeat=$heartbeatAttempt; heartbeatReason=$heartbeatReason
        serialPorts=@(Get-SerialPresence); comOwner='unverified_without_opening_port'
    } | ConvertTo-Json -Depth 8
} else {
    $id = Get-PilotIdentity
    $desktop = Get-LocalPath $id.desktop $true 'directory'
    $shortcut = Join-Path $desktop $shortcutName
    $hasShortcut = Test-Path -LiteralPath $shortcut
    if ($hasShortcut -and -not (Test-Shortcut $shortcut)) { throw 'Shortcut differs from pilot install.' }
    $running = @(Get-PilotProcesses)
    if ($running.Count -gt 0) {
        if (-not $RequestStop) { throw 'Pilot is running. Stop it or explicitly request graceful stop.' }
        $stopPath = Join-Path (Get-LocalPath (Join-Path $root 'data') $true 'directory') 'stop.request'
        [void](Get-LocalPath $stopPath $false 'file')
        $notice = [IO.File]::Open($stopPath,[IO.FileMode]::OpenOrCreate,[IO.FileAccess]::Write,[IO.FileShare]::ReadWrite)
        $notice.Dispose()
        $until = [DateTime]::UtcNow.AddSeconds(25)
        do {
            Start-Sleep -Milliseconds 500
            $running = @(Get-PilotProcesses)
        } while ($running.Count -gt 0 -and [DateTime]::UtcNow -lt $until)
        if ($running.Count -gt 0) { throw 'Pilot did not stop in time.' }
    }
    $rollbackDir = Join-Path $prefix 'FieldPilot-rollback'
    [void](Get-LocalPath $rollbackDir $false 'directory')
    [void][IO.Directory]::CreateDirectory($rollbackDir)
    $quarantine = Join-Path $rollbackDir ($Slot + '-' + [DateTime]::UtcNow.ToString('yyyyMMdd-HHmmss') + '-' + [Guid]::NewGuid().ToString('N'))
    [IO.Directory]::Move($root,$quarantine)
    try {
        if ($hasShortcut) { [IO.File]::Move($shortcut,(Join-Path $quarantine $shortcutName)) }
    } catch {
        [IO.Directory]::Move($quarantine,$root)
        throw
    }
    @{ action='rollback'; slot=$Slot; inactive=$true; archive=$quarantine; shortcutMoved=[bool]$hasShortcut } | ConvertTo-Json -Depth 4
}
