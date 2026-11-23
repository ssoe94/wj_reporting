# Windows PowerShell 5.1. Installation and production activation are separate actions.
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][ValidateSet('install','verify','activate','deactivate','carry','rollback','enablevision','disablevision')][string]$Action,
    [Parameter(Mandatory=$true)][ValidateSet('imm10','imm11','barcode')][string]$Slot,
    [string]$PackageZip,
    [string]$PackageSha256,
    [string]$StationId,
    [string]$InstallRoot,
    [string]$ScannerPortA,
    [string]$ScannerPortB,
    [string]$OperatorSid,
    [string]$OperatorDesktop,
    [ValidateSet('ko','zh')][string]$Language='zh',
    [string]$LegacyRoot,
    [string]$VisionLegacyExe,
    [string]$VisionRecordDirectory,
    [string]$VisionImageDirectory,
    [switch]$SelfTest,
    [switch]$RequestStop,
    [switch]$ApplyLegacySerial
)
$ErrorActionPreference = 'Stop'
$defaultPrefix = 'C:\WJ'
$app = if ($Slot -eq 'imm11') { 'weigh_label' } else { 'barcode' }
$releaseVersion = if ($app -eq 'barcode') { '0.3.4' } else { '0.3.3' }
if ($Slot -eq 'barcode' -and $StationId -notmatch '^[A-Za-z0-9_-]{1,64}$') {
    throw 'Provide the station ID for this barcode installation.'
}
if ($Slot -ne 'barcode' -and $InstallRoot) { throw 'Use the generic barcode wrapper for a custom installation root.' }
if ($PSBoundParameters.ContainsKey('ScannerPortA') -or $PSBoundParameters.ContainsKey('ScannerPortB')) {
    if ($Action -ne 'install' -or $app -ne 'barcode' -or $ScannerPortA -notmatch '^COM[1-9][0-9]{0,3}$' -or
        $ScannerPortB -notmatch '^COM[1-9][0-9]{0,3}$' -or $ScannerPortA -ieq $ScannerPortB) {
        throw 'Supply two distinct Windows COM ports for a barcode installation.'
    }
}
$instance = if ($Slot -eq 'barcode') { $StationId } else { $Slot }
$requestedRoot = if ($InstallRoot) { $InstallRoot } else { Join-Path $defaultPrefix ('FieldReplacement-' + $instance) }
$shortcutName = 'WJ Production ' + $instance + '.lnk'
$visionShortcutName = 'WJ Vision Monitor ' + $instance + '.lnk'
$workbenchShortcutName = 'WJ ' + [char]0xBE44 + [char]0xC804 + ' ' + [char]0xB4F1 + [char]0xB85D + '.lnk'
$workbenchLauncher = 'start-vision-registration.cmd'
$workbenchMarker = '.vision-workbench-enabled'
$workbenchModule = 'field_replacement.vision_universal.field_launcher'
$visionRequested = $VisionLegacyExe -or $VisionRecordDirectory -or $VisionImageDirectory
if ($visionRequested -and ($Action -ne 'install' -or $app -ne 'barcode' -or
    -not $VisionLegacyExe -or -not $VisionRecordDirectory -or $StationId.Length -gt 57)) {
    throw 'For vision supply the SLV executable and RecordData folder on a barcode installation with a station ID of at most 57 characters.'
}
$marker = '.wj-field-replacement.json'
$encoding = [Text.UTF8Encoding]::new($false)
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

$root = Get-LocalPath $requestedRoot $false 'directory'
$parent = [IO.Path]::GetDirectoryName($root)
$prefix = if ($parent -ieq [IO.Path]::GetPathRoot($root)) { $parent } else {
    Get-LocalPath $parent $false 'directory'
}
$leaf = [IO.Path]::GetFileName($root)
if ([string]::IsNullOrWhiteSpace($leaf) -or $leaf.EndsWith(' ') -or $leaf.EndsWith('.') -or
    $leaf.IndexOfAny([IO.Path]::GetInvalidFileNameChars()) -ge 0 -or
    $leaf -match '^(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)' -or
    $leaf -eq 'FieldReplacement-rollback' -or $leaf -like 'FieldReplacement-backups-*' -or
    $leaf -like 'FieldPilot-*') {
    throw 'Choose a distinct local replacement folder name.'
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

function Set-ReplacementDirectoryAcl([string]$Path, [Security.Principal.SecurityIdentifier]$Sid, [bool]$WritableByOperator) {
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
    if ($Value -match '(?i)^(?:data(?:/|$)|(?:\.wj-field-replacement|replacement|activation)\.json$)' -or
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
    foreach ($mandatory in @('APP.txt','VERSION.txt','python\python.exe','python\Lib\site-packages\field_replacement\maintenance.py','python\Lib\site-packages\field_agent\__init__.py','start.cmd','stop.cmd')) {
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
        if ($archive.Entries.Count -gt 12000) { throw 'ZIP contains too many entries.' }
        foreach ($entry in $archive.Entries) {
            if ($entry.FullName.EndsWith('/')) {
                [void](Get-RelativePayloadPath $entry.FullName.TrimEnd('/'))
                if ($entry.Length -ne 0) { throw 'Invalid ZIP directory.' }
                continue
            }
            $relative = Get-RelativePayloadPath $entry.FullName
            if ($files.ContainsKey($relative)) { throw 'Duplicate ZIP file.' }
            $total += $entry.Length
            $memberCap = if ($app -eq 'barcode' -and
                $relative -ceq 'python\Lib\site-packages\cv2\cv2.pyd') { 96MB } else { 64MB }
            if ($entry.Length -gt $memberCap -or $total -gt 256MB) { throw 'ZIP exceeds extraction limit.' }
            $to = Join-Path $Destination $relative
            if ($to.Length -ge 260 -or (Join-Path $root $relative).Length -ge 260) {
                throw 'Use a shorter staging or installation path for this Windows runtime.'
            }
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

function Get-Installation {
    [void](Get-LocalPath $root $true 'directory')
    $id = Read-SmallJson (Join-Path $root $marker)
    if ($id.schema -ne 'wj.field-replacement.install.v1' -or $id.slot -ne $Slot -or
        $id.installRoot -ine $root -or $id.packageSha256 -notmatch '^[a-f0-9]{64}$' -or
        ($Slot -eq 'barcode' -and $id.stationId -cne $StationId)) {
        throw 'Replacement install identity check failed.'
    }
    return $id
}

function Get-PythonProcesses([string]$Install) {
    $console = Join-Path $Install 'python\python.exe'
    $window = Join-Path $Install 'python\pythonw.exe'
    return @(Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" -OperationTimeoutSec 6 |
        Where-Object { $_.ExecutablePath -ieq $console -or $_.ExecutablePath -ieq $window } |
        ForEach-Object { [pscustomobject]@{
            Name=$_.Name; ProcessId=$_.ProcessId
            Vision=($_.CommandLine -match '(?i)(?:^|\s)-m\s+field_replacement\.(?:vision|vision_universal\.field_launcher)(?:\s|$)')
            Registration=($_.CommandLine -match '(?i)(?:^|\s)-m\s+field_replacement\.vision_universal\.field_launcher(?:\s|$)')
        } })
}

function Get-HandoffProcesses([bool]$IncludeVision) {
    return @(Get-PythonProcesses $root | Where-Object { $IncludeVision -or -not $_.Vision })
}

function Get-LegacyProcesses {
    $names = if ($app -eq 'barcode') { @('BarcodeManager.exe') } else {
        @('Weight Label Station.exe','WeightLabelStation.exe','Weight_Label_Station.exe')
    }
    $query = ($names | ForEach-Object { "Name='$_'" }) -join ' OR '
    return @(Get-CimInstance Win32_Process -Filter $query -OperationTimeoutSec 6 |
        Select-Object Name,ProcessId,ParentProcessId)
}

function Assert-OldOwnersStopped {
    if (@(Get-LegacyProcesses).Count) { throw 'Exit the legacy application before device handoff.' }
    if (@(Get-PythonProcesses (Join-Path $defaultPrefix ('FieldPilot-' + $instance))).Count) {
        throw 'Stop the separate diagnostic pilot before production handoff.'
    }
    if ($app -eq 'barcode') {
        $owners = @(Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" -OperationTimeoutSec 6 |
            Where-Object { $_.CommandLine -match '(?i)(?:^|\s)-m\s+field_replacement\.barcode(?:\s|$)' })
        if ($owners.Count) { throw 'Stop the other barcode replacement before device handoff.' }
    }
}

function Initialize-UnicodeShortcut {
    if ('WJ.FieldDeployment.Shortcut' -as [type]) { return }
    # The Shell Link Unicode interface reads existing .lnk filenames across ANSI code pages.
    Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;
using System.Text;

namespace WJ.FieldDeployment
{
    public static class Shortcut
    {
        [ComImport, Guid("00021401-0000-0000-C000-000000000046")]
        private class ShellLink { }

        // Keep the native vtable order through SetPath, including methods not called here.
        [ComImport, Guid("000214F9-0000-0000-C000-000000000046"),
         InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        private interface IShellLinkW
        {
            void GetPath([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder path,
                         int capacity, IntPtr data, uint flags);
            void GetIDList(out IntPtr pidl);
            void SetIDList(IntPtr pidl);
            void GetDescription([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder text, int capacity);
            void SetDescription([MarshalAs(UnmanagedType.LPWStr)] string text);
            void GetWorkingDirectory([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder path, int capacity);
            void SetWorkingDirectory([MarshalAs(UnmanagedType.LPWStr)] string path);
            void GetArguments([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder text, int capacity);
            void SetArguments([MarshalAs(UnmanagedType.LPWStr)] string text);
            void GetHotkey(out ushort hotkey);
            void SetHotkey(ushort hotkey);
            void GetShowCmd(out int command);
            void SetShowCmd(int command);
            void GetIconLocation([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder path,
                                 int capacity, out int index);
            void SetIconLocation([MarshalAs(UnmanagedType.LPWStr)] string path, int index);
            void SetRelativePath([MarshalAs(UnmanagedType.LPWStr)] string path, uint reserved);
            void Resolve(IntPtr window, uint flags);
            void SetPath([MarshalAs(UnmanagedType.LPWStr)] string path);
        }

        public static bool Matches(string file, string target, string directory)
        {
            const int ReadOnly = 0;
            const uint RawPath = 4;
            object instance = new ShellLink();
            try
            {
                ((IPersistFile)instance).Load(file, ReadOnly);
                var path = new StringBuilder(32768);
                var work = new StringBuilder(32768);
                var link = (IShellLinkW)instance;
                link.GetPath(path, path.Capacity, IntPtr.Zero, RawPath);
                link.GetWorkingDirectory(work, work.Capacity);
                return String.Equals(target, path.ToString(), StringComparison.OrdinalIgnoreCase)
                    && String.Equals(directory, work.ToString(), StringComparison.OrdinalIgnoreCase);
            }
            finally
            {
                Marshal.ReleaseComObject(instance);
            }
        }

        public static void Save(string file, string target, string directory)
        {
            object instance = new ShellLink();
            try
            {
                var link = (IShellLinkW)instance;
                link.SetPath(target);
                link.SetWorkingDirectory(directory);
                ((IPersistFile)instance).Save(file, true);
            }
            finally
            {
                Marshal.ReleaseComObject(instance);
            }
        }
    }
}
'@
}

function New-Shortcut([string]$Path, [string]$Launcher='start.cmd') {
    Initialize-UnicodeShortcut
    [WJ.FieldDeployment.Shortcut]::Save($Path,(Join-Path $root $Launcher),$root)
}

function Test-Shortcut([string]$Path, [string]$Launcher='start.cmd') {
    if (-not [IO.File]::Exists($Path)) { return $false }
    [void](Get-LocalPath $Path $true 'file')
    Initialize-UnicodeShortcut
    return [WJ.FieldDeployment.Shortcut]::Matches($Path,(Join-Path $root $Launcher),$root)
}

function Invoke-LocalPython([string[]]$Arguments) {
    $binary = Get-LocalPath (Join-Path $root 'python\python.exe') $true 'file'
    & $binary -I -B @Arguments
    if ($LASTEXITCODE -ne 0) { throw 'Replacement local precondition did not pass.' }
}

function Test-Runtime {
    Invoke-LocalPython @('-m','field_replacement.maintenance','selftest','--app',$app)
    if ($app -eq 'barcode') {
        Invoke-LocalPython @('-m','field_replacement.barcode','--selftest')
        if ([IO.File]::Exists((Join-Path $root 'start-vision.cmd'))) {
            Invoke-LocalPython @('-m','field_replacement.vision','--selftest')
        }
        if ([IO.File]::Exists((Join-Path $root $workbenchLauncher))) {
            Invoke-LocalPython @('-m',$workbenchModule,'--selftest')
        }
    }
    else { Invoke-LocalPython @('-m','field_replacement.weigh','selftest') }
}

function New-BackupRoot($Identity) {
    $backups = Get-LocalPath (Join-Path $prefix ('FieldReplacement-backups-' + $instance)) $false 'directory'
    if (-not [IO.Directory]::Exists($backups)) {
        [void][IO.Directory]::CreateDirectory($backups)
        Set-ReplacementDirectoryAcl $backups ([Security.Principal.SecurityIdentifier]::new($Identity.operatorSid)) $false
    }
    return $backups
}

function Stop-Replacement([string]$Data, [string]$Activation, [bool]$AllowStop, [bool]$IncludeVision) {
    if (@(Get-HandoffProcesses $IncludeVision).Count -and -not $AllowStop) {
        throw 'Close the replacement or expressly request graceful stop.'
    }
    # Revoking activation first prevents a new launch during the handoff window.
    if ([IO.File]::Exists($Activation)) {
        [void](Get-LocalPath $Activation $true 'file')
        [IO.File]::Delete($Activation)
    }
    $stop = Get-LocalPath (Join-Path $Data 'stop.request') $false 'file'
    $handle = [IO.File]::Open($stop,[IO.FileMode]::OpenOrCreate,[IO.FileAccess]::Write,[IO.FileShare]::ReadWrite)
    $handle.Dispose()
    if ($IncludeVision -and @(Get-PythonProcesses $root | Where-Object { $_.Vision -and -not $_.Registration }).Count) {
        $visionStop = Get-LocalPath (Join-Path $Data 'vision\stop.request') $false 'file'
        $handle = [IO.File]::Open($visionStop,[IO.FileMode]::OpenOrCreate,[IO.FileAccess]::Write,[IO.FileShare]::ReadWrite)
        $handle.Dispose()
    }
    if ($IncludeVision -and @(Get-PythonProcesses $root | Where-Object Registration).Count) {
        $registrationStop = Get-LocalPath (Join-Path $Data 'vision-universal\stop.request') $false 'file'
        $handle = [IO.File]::Open($registrationStop,[IO.FileMode]::OpenOrCreate,[IO.FileAccess]::Write,[IO.FileShare]::ReadWrite)
        $handle.Dispose()
    }
    $deadline = [DateTime]::UtcNow.AddSeconds(35)
    while (@(Get-HandoffProcesses $IncludeVision).Count) {
        if ([DateTime]::UtcNow -ge $deadline) { throw 'Replacement did not stop. Handoff is incomplete.' }
        Start-Sleep -Milliseconds 500
    }
}

if ($Action -ne 'verify') {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = [Security.Principal.WindowsPrincipal]::new($identity)
    if ($identity.User -ne $systemSid -and -not $principal.IsInRole($adminSid)) {
        throw 'SYSTEM or elevated administrator required.'
    }
}

if ($Action -eq 'install') {
    if ($PackageSha256 -notmatch '^[A-Fa-f0-9]{64}$' -or $StationId -notmatch '^[A-Za-z0-9_-]{1,64}$') {
        throw 'Provide the trusted package SHA-256 and station ID.'
    }
    $operator = Get-Operator $OperatorSid $OperatorDesktop
    $legacy = Get-LocalPath $LegacyRoot $true 'directory'
    if ($legacy -ieq $root -or (Test-Inside $legacy $root) -or (Test-Inside $root $legacy) -or
        $legacy -ieq $defaultPrefix -or $legacy -like "$defaultPrefix\FieldReplacement-*" -or
        $legacy -like "$defaultPrefix\FieldPilot-*") {
        throw 'Use the separate legacy installation.'
    }
    if ($app -eq 'barcode') {
        [void](Get-LocalPath (Join-Path $legacy 'data\barcodes.db') $true 'file')
        [void](Get-LocalPath (Join-Path $legacy 'config.json') $true 'file')
    } else {
        [void](Get-LocalPath (Join-Path $legacy 'production\production.sqlite3') $true 'file')
        [void](Get-LocalPath (Join-Path $legacy 'production\scans.sqlite3') $true 'file')
    }
    if ($visionRequested) {
        $visionExe = Get-LocalPath $VisionLegacyExe $true 'file'
        $visionRecords = Get-LocalPath $VisionRecordDirectory $true 'directory'
        $visionImages = $null
        if ($VisionImageDirectory) { $visionImages = Get-LocalPath $VisionImageDirectory $true 'directory' }
        if ([IO.Path]::GetFileName($visionExe) -ine 'SLV_Standard.exe') { throw 'Select SLV_Standard.exe.' }
    }
    $package = Get-LocalPath $PackageZip $true 'file'
    [void](Get-LocalPath $root $false 'directory')
    $shortcut = Join-Path $operator.Desktop $shortcutName
    $visionShortcut = Join-Path $operator.Desktop $visionShortcutName
    $workbenchRequested = $app -eq 'barcode'
    $workbenchShortcut = Join-Path $operator.Desktop $workbenchShortcutName
    if ((Test-Path -LiteralPath $root) -or (Test-Path -LiteralPath $shortcut) -or
        ($visionRequested -and (Test-Path -LiteralPath $visionShortcut)) -or
        ($workbenchRequested -and (Test-Path -LiteralPath $workbenchShortcut))) {
        throw 'Replacement destination or shortcut already exists.'
    }
    [void][IO.Directory]::CreateDirectory($prefix)
    $stage = Join-Path $prefix ('.wj-replacement-stage-' + [Guid]::NewGuid().ToString('N'))
    $linkStage = Join-Path $operator.Desktop ('.wj-replacement-' + [Guid]::NewGuid().ToString('N') + '.lnk')
    $visionLinkStage = Join-Path $operator.Desktop ('.wj-vision-' + [Guid]::NewGuid().ToString('N') + '.lnk')
    $workbenchLinkStage = Join-Path $operator.Desktop ('.wj-vision-registration-' + [Guid]::NewGuid().ToString('N') + '.lnk')
    $moved = $false
    $published = $false
    $visionLinkInstalled = $false
    $workbenchLinkInstalled = $false
    $packageStream = $null
    try {
        $packageStream = [IO.File]::Open($package,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read)
        if ($packageStream.Length -gt 256MB) { throw 'ZIP file exceeds cap.' }
        $sha = [Security.Cryptography.SHA256]::Create()
        try { $actual = [BitConverter]::ToString($sha.ComputeHash($packageStream)).Replace('-','') }
        finally { $sha.Dispose() }
        if ($actual -ine $PackageSha256) { throw 'ZIP SHA-256 does not match.' }
        $packageStream.Position = 0
        [void][IO.Directory]::CreateDirectory($stage)
        Set-ReplacementDirectoryAcl $stage $operator.Sid $false
        $verified = Expand-Payload $packageStream $stage
        if ([IO.File]::ReadAllText((Join-Path $stage 'APP.txt'),$encoding).Trim() -cne $app) {
            throw 'ZIP contains the other workstation application.'
        }
        if ([IO.File]::ReadAllText((Join-Path $stage 'VERSION.txt'),$encoding).Trim() -cne $releaseVersion) {
            throw 'ZIP version does not match this release installer.'
        }
        $data = Join-Path $stage 'data'
        [void][IO.Directory]::CreateDirectory($data)
        Set-ReplacementDirectoryAcl $data $operator.Sid $true
        $config = [ordered]@{ app=$app; station_id=$StationId; language=$Language; legacy_root=$legacy }
        [IO.File]::WriteAllText((Join-Path $stage 'replacement.json'),($config | ConvertTo-Json),$encoding)
        if ($ScannerPortA) {
            $ports = [ordered]@{ A=$ScannerPortA.ToUpperInvariant(); B=$ScannerPortB.ToUpperInvariant() }
            [IO.File]::WriteAllText((Join-Path $data 'barcode-install-ports.json'),($ports | ConvertTo-Json),$encoding)
        }
        if ($visionRequested) {
            [void](Get-LocalPath (Join-Path $stage 'start-vision.cmd') $true 'file')
            $visionData = Join-Path $data 'vision'
            [void][IO.Directory]::CreateDirectory($visionData)
            $visionConfig = [ordered]@{
                schema=1; station_id=($StationId + '-vision'); language=$Language; legacy_exe=$visionExe
                record_dir=$visionRecords; image_dir=$visionImages; restart_enabled=$false
                log_policy=$null; image_policy=$null
            }
            [IO.File]::WriteAllText((Join-Path $visionData 'vision.json'),($visionConfig | ConvertTo-Json),$encoding)
        }
        if ($workbenchRequested) {
            [void](Get-LocalPath (Join-Path $stage $workbenchLauncher) $true 'file')
        }
        $install = [ordered]@{
            schema='wj.field-replacement.install.v1'; slot=$Slot; installRoot=$root; desktop=$operator.Desktop
            operatorSid=$OperatorSid; packageSha256=$PackageSha256.ToLowerInvariant(); stationId=$StationId
            visionInstalled=[bool]$visionRequested
            visionWorkbenchInstalled=$workbenchRequested
        }
        [IO.File]::WriteAllText((Join-Path $stage $marker),($install | ConvertTo-Json),$encoding)
        [IO.Directory]::Move($stage,$root)
        $moved = $true
        New-Shortcut $linkStage
        if (-not (Test-Shortcut $linkStage)) { throw 'Replacement shortcut check failed.' }
        if ($visionRequested) {
            Invoke-LocalPython @('-m','field_replacement.vision','--data-dir',(Join-Path $root 'data\vision'),'--check-config')
            New-Shortcut $visionLinkStage 'start-vision.cmd'
            if (-not (Test-Shortcut $visionLinkStage 'start-vision.cmd')) { throw 'Vision shortcut check failed.' }
            [IO.File]::Move($visionLinkStage,$visionShortcut)
            $visionLinkInstalled = $true
        }
        if ($workbenchRequested) {
            New-Shortcut $workbenchLinkStage $workbenchLauncher
            if (-not (Test-Shortcut $workbenchLinkStage $workbenchLauncher)) { throw 'Vision registration shortcut check failed.' }
            [IO.File]::Move($workbenchLinkStage,$workbenchShortcut)
            $workbenchLinkInstalled = $true
        }
        [IO.File]::Move($linkStage,$shortcut)
        $published = $true
    } finally {
        if ($packageStream) { $packageStream.Dispose() }
        if ([IO.File]::Exists($linkStage)) { [IO.File]::Delete($linkStage) }
        if ([IO.File]::Exists($visionLinkStage)) { [IO.File]::Delete($visionLinkStage) }
        if ([IO.File]::Exists($workbenchLinkStage)) { [IO.File]::Delete($workbenchLinkStage) }
        if ($visionLinkInstalled -and -not $published) { [IO.File]::Delete($visionShortcut) }
        if ($workbenchLinkInstalled -and -not $published) { [IO.File]::Delete($workbenchShortcut) }
        if ([IO.Directory]::Exists($stage)) { [IO.Directory]::Delete($stage,$true) }
        if ($moved -and -not $published) { [IO.Directory]::Delete($root,$true) }
    }
    @{ action='install'; installed=$true; started=$false; activated=$false; slot=$Slot; stationId=$StationId
       installRoot=$root; version=$releaseVersion; verifiedPayloadFiles=$verified; scannerPortsPending=[bool]$ScannerPortA
       visionInstalled=[bool]$visionRequested; visionWorkbenchInstalled=$workbenchRequested
       visionWorkbenchEnabled=$false } |
        ConvertTo-Json -Depth 5
    return
}

$id = Get-Installation
$desktop = Get-LocalPath $id.desktop $true 'directory'
$shortcut = Join-Path $desktop $shortcutName
$visionShortcut = Join-Path $desktop $visionShortcutName
$workbenchShortcut = Join-Path $desktop $workbenchShortcutName
$data = Get-LocalPath (Join-Path $root 'data') $true 'directory'
$active = Get-LocalPath (Join-Path $root 'activation.json') $false 'file'
$config = Read-SmallJson (Join-Path $root 'replacement.json')
$legacy = Get-LocalPath $config.legacy_root $true 'directory'
if ($config.app -cne $app -or ($Slot -eq 'barcode' -and $config.station_id -cne $id.stationId)) {
    throw 'Replacement application or station identity differs.'
}

if ($Action -in @('enablevision','disablevision')) {
    if (-not $id.visionWorkbenchInstalled -or -not (Test-Shortcut $workbenchShortcut $workbenchLauncher)) {
        throw 'Vision registration installation was not found.'
    }
    $workbenchFlag = Get-LocalPath (Join-Path $root $workbenchMarker) $false 'file'
    if ($Action -eq 'enablevision') {
        if ($config.station_id.Length -gt 57) { throw 'Vision registration requires a station ID of at most 57 characters.' }
        [void](Test-Payload $root)
        if ([IO.File]::ReadAllText((Join-Path $root 'VERSION.txt'),$encoding).Trim() -cne $releaseVersion) {
            throw 'Use the installer scripts for this version.'
        }
        Invoke-LocalPython @('-m',$workbenchModule,'--selftest')
        $handle = [IO.File]::Open($workbenchFlag,[IO.FileMode]::OpenOrCreate,[IO.FileAccess]::Write,[IO.FileShare]::ReadWrite)
        $handle.Dispose()
    } elseif ([IO.File]::Exists($workbenchFlag)) { [IO.File]::Delete($workbenchFlag) }
    @{action=$Action; visionWorkbenchEnabled=[IO.File]::Exists($workbenchFlag); started=$false} | ConvertTo-Json
    return
}

if ($Action -eq 'verify') {
    $verified = Test-Payload $root
    $installedVersion = [IO.File]::ReadAllText((Join-Path $root 'VERSION.txt'),$encoding).Trim()
    if ($SelfTest) { Test-Runtime }
    if ($id.visionInstalled) {
        Invoke-LocalPython @('-m','field_replacement.vision','--data-dir',(Join-Path $data 'vision'),'--check-config')
    }
    @{
        action='verify'; slot=$Slot; stationId=$config.station_id; installRoot=$root; version=$installedVersion
        verifiedPayloadFiles=$verified; shortcutMatches=(Test-Shortcut $shortcut)
        visionInstalled=[bool]$id.visionInstalled
        visionShortcutMatches=($id.visionInstalled -and (Test-Shortcut $visionShortcut 'start-vision.cmd'))
        visionWorkbenchShortcutMatches=($id.visionWorkbenchInstalled -and (Test-Shortcut $workbenchShortcut $workbenchLauncher))
        visionWorkbenchEnabled=($id.visionWorkbenchInstalled -and [IO.File]::Exists((Join-Path $root $workbenchMarker)))
        activated=[IO.File]::Exists($active); legacy=@(Get-LegacyProcesses); replacement=@(Get-PythonProcesses $root)
        recentLogs=@(Get-ChildItem -LiteralPath (Join-Path $data 'logs') -ErrorAction SilentlyContinue -Filter '*.jsonl' -File |
            Where-Object { -not ($_.Attributes -band [IO.FileAttributes]::ReparsePoint) } |
            Select-Object -First 10 Name,Length,LastWriteTimeUtc)
    } | ConvertTo-Json -Depth 6
    return
}

if ($Action -eq 'activate') {
    Assert-OldOwnersStopped
    if ([IO.File]::Exists($active) -or @(Get-HandoffProcesses $false).Count) { throw 'Existing activation or barcode/weigh runtime.' }
    [void](Test-Payload $root)
    if ([IO.File]::ReadAllText((Join-Path $root 'VERSION.txt'),$encoding).Trim() -cne $releaseVersion) {
        throw 'Use the activation script for the installed release.'
    }
    Test-Runtime
    $backup = $null
    if ($app -eq 'barcode') {
        $backup = Join-Path (New-BackupRoot $id) ([DateTime]::UtcNow.ToString('yyyyMMdd-HHmmss') + '-' + [Guid]::NewGuid().ToString('N'))
        Invoke-LocalPython @('-m','field_replacement.maintenance','backup-barcode','--data-dir',$data,'--backup-dir',$backup)
    } else {
        [void](Get-LocalPath (Join-Path $data 'weigh.json') $true 'file')
        [void](Get-LocalPath (Join-Path $data 'weigh-cutover.json') $true 'file')
    }
    Assert-OldOwnersStopped
    $stop = Get-LocalPath (Join-Path $data 'stop.request') $false 'file'
    if ([IO.File]::Exists($stop)) { [IO.File]::Delete($stop) }
    $activation = [ordered]@{
        app=$app; station_id=$config.station_id; legacy_root=$legacy; activation_id=[Guid]::NewGuid().ToString('N')
    }
    $pending = Join-Path $root ('.activation-' + $activation.activation_id + '.json')
    try {
        [IO.File]::WriteAllText($pending,($activation | ConvertTo-Json),$encoding)
        [IO.File]::Move($pending,$active)
    } finally { if ([IO.File]::Exists($pending)) { [IO.File]::Delete($pending) } }
    @{action='activate'; activated=$true; started=$false; slot=$Slot; stationId=$config.station_id; barcodeBackup=$backup} | ConvertTo-Json
    return
}

if ($Action -eq 'carry') {
    if ($app -ne 'weigh_label') { throw 'Serial carry-forward is specific to the weighing station.' }
    if ([IO.File]::Exists($active) -or @(Get-PythonProcesses $root).Count) {
        throw 'Deactivate and stop the replacement before serial carry-forward.'
    }
    Assert-OldOwnersStopped
    $printDb = Join-Path $legacy 'production\production.sqlite3'
    $backups = if ($ApplyLegacySerial) { New-BackupRoot $id } else { $prefix }
    $check = @('-m','field_replacement.weigh','carry-forward','--data-dir',$data,
        '--legacy-print-db',$printDb,'--backup-dir',$backups)
    if ($ApplyLegacySerial) { $check += '--apply' }
    Invoke-LocalPython $check
    return
}

if ($Action -eq 'deactivate') {
    Stop-Replacement $data $active ([bool]$RequestStop) $false
    @{action='deactivate'; activated=$false; stopped=$true; legacyReady=$false; slot=$Slot} | ConvertTo-Json
    return
}

$hasVisionShortcut = $id.visionInstalled -and (Test-Path -LiteralPath $visionShortcut)
if ($hasVisionShortcut -and -not (Test-Shortcut $visionShortcut 'start-vision.cmd')) {
    throw 'Vision shortcut differs from this install.'
}
$hasWorkbenchShortcut = $id.visionWorkbenchInstalled -and (Test-Path -LiteralPath $workbenchShortcut)
if ($hasWorkbenchShortcut -and -not (Test-Shortcut $workbenchShortcut $workbenchLauncher)) {
    throw 'Vision registration shortcut differs from this install.'
}
if (@(Get-HandoffProcesses $true).Count -and -not $RequestStop) {
    throw 'Close the replacement or expressly request graceful stop.'
}
$visionBlock = Get-LocalPath (Join-Path $root '.vision-blocked') $false 'file'
if ($id.visionInstalled -or $id.visionWorkbenchInstalled) {
    $handle = [IO.File]::Open($visionBlock,[IO.FileMode]::OpenOrCreate,[IO.FileAccess]::Write,[IO.FileShare]::ReadWrite)
    $handle.Dispose()
}
try {
    Stop-Replacement $data $active ([bool]$RequestStop) $true
    Assert-OldOwnersStopped
    $hasShortcut = Test-Path -LiteralPath $shortcut
    if ($hasShortcut -and -not (Test-Shortcut $shortcut)) { throw 'Operator shortcut differs from this install.' }
    if ($app -eq 'barcode' -and [IO.File]::Exists((Join-Path $data 'field-events.sqlite3'))) {
        Invoke-LocalPython @('-m','field_replacement.barcode','--data-dir',$data,'--check-handoff')
    }
    if ($app -eq 'weigh_label' -and [IO.File]::Exists((Join-Path $data 'weigh-cutover.json'))) {
        $printDb = Join-Path $legacy 'production\production.sqlite3'
        $backups = Get-LocalPath (Join-Path $prefix ('FieldReplacement-backups-' + $instance)) $true 'directory'
        Invoke-LocalPython @('-m','field_replacement.weigh','carry-forward','--data-dir',$data,
            '--legacy-print-db',$printDb,'--backup-dir',$backups,'--verify')
    }
    Assert-OldOwnersStopped
    $archive = Get-LocalPath (Join-Path $prefix 'FieldReplacement-rollback') $false 'directory'
    [void][IO.Directory]::CreateDirectory($archive)
    $quarantine = Join-Path $archive ($instance + '-' + [DateTime]::UtcNow.ToString('yyyyMMdd-HHmmss') + '-' + [Guid]::NewGuid().ToString('N'))
    [IO.Directory]::Move($root,$quarantine)
    try {
        if ($hasShortcut) { [IO.File]::Move($shortcut,(Join-Path $quarantine $shortcutName)) }
        if ($hasVisionShortcut) { [IO.File]::Move($visionShortcut,(Join-Path $quarantine $visionShortcutName)) }
        if ($hasWorkbenchShortcut) { [IO.File]::Move($workbenchShortcut,(Join-Path $quarantine $workbenchShortcutName)) }
    } catch {
        $source = Join-Path $quarantine $shortcutName
        if ([IO.File]::Exists($source)) { [IO.File]::Move($source,$shortcut) }
        $source = Join-Path $quarantine $visionShortcutName
        if ([IO.File]::Exists($source)) { [IO.File]::Move($source,$visionShortcut) }
        $source = Join-Path $quarantine $workbenchShortcutName
        if ([IO.File]::Exists($source)) { [IO.File]::Move($source,$workbenchShortcut) }
        [IO.Directory]::Move($quarantine,$root)
        throw
    }
    @{action='rollback'; inactive=$true; legacyReady=$true; archive=$quarantine; slot=$Slot} | ConvertTo-Json
} finally {
    if ([IO.File]::Exists($visionBlock)) { [IO.File]::Delete($visionBlock) }
}
