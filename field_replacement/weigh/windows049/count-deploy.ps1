# Windows PowerShell 5.1. Place a separate, initially inactive 049 workstation.
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][ValidateSet('Install','Verify','Disable')][string]$Action,
    [Parameter(Mandatory=$true)][string]$Root,
    [string]$PackageZip, [string]$PackageParts,
    [ValidatePattern('^[a-fA-F0-9]{64}$')][string]$PackageSha256,
    [string]$ProfileJson, [ValidatePattern('^[a-fA-F0-9]{64}$')][string]$ProfileSha256,
    [ValidatePattern('^S-1-(5-21|12-1)(-[0-9]{1,10}){4}$')][string]$OperatorSid,
    [string]$Reason
)
$ErrorActionPreference = 'Stop'
$admin = [Security.Principal.SecurityIdentifier]::new('S-1-5-32-544')
$system = [Security.Principal.SecurityIdentifier]::new('S-1-5-18')
$caller = [Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $caller.IsInRole($admin) -or -not [Environment]::Is64BitProcess) {
    throw 'Use an elevated 64-bit Windows PowerShell 5.1 console.'
}
function Local-Path([string]$Value) {
    if ($Value -notmatch '^[a-zA-Z]:\\[^:]' -or $Value.Substring(2).Contains(':')) { throw 'Expected a fixed-drive path.' }
    $full = [IO.Path]::GetFullPath($Value).TrimEnd('\')
    if ([IO.DriveInfo]::new([IO.Path]::GetPathRoot($full)).DriveType -ne 'Fixed') { throw 'Expected a fixed drive.' }
    for ($entry=$full; $entry -and $entry.Length -gt 2; $entry=[IO.Path]::GetDirectoryName($entry)) {
        try {
            if ([IO.File]::GetAttributes($entry) -band [IO.FileAttributes]::ReparsePoint) { throw 'Reparse point refused.' }
        } catch [IO.FileNotFoundException] {} catch [IO.DirectoryNotFoundException] {}
    }
    return $full
}
function Set-DirectoryAcl([string]$Path, [Security.Principal.SecurityIdentifier]$Operator, [bool]$Data) {
    $acl = [Security.AccessControl.DirectorySecurity]::new()
    $acl.SetOwner($admin)
    $acl.SetAccessRuleProtection($true,$false)
    foreach ($identity in @($admin,$system,$Operator)) {
        $rights = if ($identity -ne $Operator) { 'FullControl' } elseif ($Data) { 'Modify' } else { 'ReadAndExecute' }
        $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
            $identity,$rights,'ContainerInherit, ObjectInherit','None','Allow'))
    }
    Set-Acl -LiteralPath $Path -AclObject $acl
    $found = Get-Acl -LiteralPath $Path
    if (-not $found.AreAccessRulesProtected -or $found.GetOwner([Security.Principal.SecurityIdentifier]) -ne $admin) {
        throw 'Directory ACL failed.'
    }
}
function Test-Digest([string]$Path,[string]$Expected) {
    if ((Get-FileHash -LiteralPath (Local-Path $Path) -Algorithm SHA256).Hash -ine $Expected) { throw 'Checksum mismatch.' }
}
function Safe-Name([string]$Name) {
    if ($Name -notmatch '^[A-Za-z0-9_.+ ()/-]{1,170}$' -or
        $Name -match '(?:^|/)(?:\.{1,2}|(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.[^/]*)?)(?:/|$)' -or
        $Name -match '(?:^|/)[ ]|[. ](?:/|$)|//|^/|/$') { throw 'Unsafe package member.' }
}
function Read-Manifest([string[]]$Lines) {
    $checks = @{}
    foreach ($line in $Lines) {
        if ($line -cnotmatch '^([0-9a-f]{64})  (.+)$' -or $checks.ContainsKey($Matches[2])) { throw 'Invalid manifest.' }
        $name=$Matches[2]; $sha=$Matches[1]
        Safe-Name $name
        $checks.Add($name,$sha)
    }
    if ($checks.Count -lt 1 -or $checks.Count -gt 11999 -or $checks.ContainsKey('SHA256SUMS')) { throw 'Invalid manifest.' }
    return $checks
}
function Test-Payload([string]$Path) {
    $manifest = Join-Path $Path 'SHA256SUMS'
    if ((Get-Item -LiteralPath $manifest).Length -gt 2000000) { throw 'Manifest exceeds limit.' }
    $checks = Read-Manifest ([IO.File]::ReadAllLines((Local-Path $manifest)))
    foreach ($entry in $checks.GetEnumerator()) { Test-Digest (Join-Path $Path $entry.Key) $entry.Value }
    if ([IO.File]::ReadAllText((Join-Path $Path 'VERSION.txt')).Trim() -cne '0.3.3') { throw 'Unexpected version.' }
}
function Expand-Checked([string]$Archive,[string]$Path) {
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $zip=[IO.Compression.ZipFile]::OpenRead($Archive)
    try {
        $names=@{}
        $total=[long]0
        foreach ($entry in $zip.Entries) {
            Safe-Name $entry.FullName
            if ($names.ContainsKey($entry.FullName) -or $entry.Length -gt 64MB) { throw 'Invalid member.' }
            $names.Add($entry.FullName,$entry)
            $total += $entry.Length
        }
        if ($total -gt 250MB -or -not $names.ContainsKey('SHA256SUMS') -or $names['SHA256SUMS'].Length -gt 2000000) {
            throw 'Invalid package bounds.'
        }
        $reader=[IO.StreamReader]::new($names['SHA256SUMS'].Open())
        try { $checks=Read-Manifest (($reader.ReadToEnd() -split '\r?\n') | Where-Object { $_ }) }
        finally { $reader.Dispose() }
        if ($checks.Count + 1 -ne $names.Count) { throw 'Archive and manifest differ.' }
        foreach ($name in $checks.Keys) { if (-not $names.ContainsKey($name)) { throw 'Package member missing.' } }
    } finally { $zip.Dispose() }
    [IO.Compression.ZipFile]::ExtractToDirectory($Archive,$Path)
    Test-Payload $Path
}
function Copy-Package([string]$Target) {
    if ($PackageZip) {
        [IO.File]::Copy((Local-Path $PackageZip),$Target)
    } else {
        $parts = @(Get-ChildItem -LiteralPath (Local-Path $PackageParts) -Filter 'weigh049.part*' -File | Sort-Object Name)
        if ($parts.Count -lt 1 -or $parts.Count -gt 30) { throw 'Package pieces missing.' }
        $writer=[IO.File]::Open($Target,'CreateNew','Write','None')
        try {
            for ($i=0; $i -lt $parts.Count; $i++) {
                $part=$parts[$i]
                if ($part.Name -cne ('weigh049.part{0:D2}' -f ($i+1)) -or $part.Length -lt 1 -or
                    $part.Length -gt 9500000 -or ($i -lt $parts.Count-1 -and $part.Length -ne 9500000)) {
                    throw 'Package piece sequence or size differs.'
                }
                $stream=[IO.File]::OpenRead((Local-Path $part.FullName))
                try { $stream.CopyTo($writer) } finally { $stream.Dispose() }
            }
        } finally { $writer.Dispose() }
    }
    Test-Digest $Target $PackageSha256
}
function Invoke-Weigh([string]$At,[string]$Command,[string[]]$Extra=@()) {
    $args049 = @('-I','-B','-m','field_replacement.weigh',$Command)
    if ($Command -ne 'selftest') {
        $args049 += @('--data-dir',(Join-Path $At 'data'),'--profile',(Join-Path $At 'weight-count.json'))
    }
    $out=& (Join-Path $At 'python\python.exe') @args049 @Extra
    if ($LASTEXITCODE -ne 0) { throw ('049 command failed: ' + $Command) }
    return ($out | ConvertFrom-Json)
}
$Root=Local-Path $Root
$programFiles=Local-Path ([Environment]::GetFolderPath([Environment+SpecialFolder]::ProgramFiles))
if ($Root -ine (Join-Path $programFiles 'Weigh049')) { throw 'Use the dedicated Program Files Weigh049 root.' }
if ($Action -ne 'Install') {
    Test-Payload $Root
    if ($Action -eq 'Verify') {
        $runtime=Invoke-Weigh $Root 'selftest'
        $result=Invoke-Weigh $Root 'count-verify'
        if ($runtime.selftest -cne 'ok' -or $runtime.production_devices_opened -ne $false) { throw 'Runtime self-test failed.' }
        $result | ConvertTo-Json -Depth 3
    } else {
        Invoke-Weigh $Root 'count-disable' @('--reason',$Reason) | ConvertTo-Json -Depth 3
    }
    return
}
if (([bool]$PackageZip -eq [bool]$PackageParts) -or -not $PackageSha256 -or -not $ProfileJson -or
    -not $ProfileSha256 -or -not $OperatorSid -or (Test-Path -LiteralPath $Root)) {
    throw 'Supply one verified payload, a profile, the operator SID and a new root.'
}
$operator=[Security.Principal.SecurityIdentifier]::new($OperatorSid)
$parent=[IO.Path]::GetDirectoryName($Root)
if (-not [IO.Directory]::Exists($parent)) { throw 'Dedicated parent does not exist.' }
$stage=Join-Path $parent ('.wj049-'+[guid]::NewGuid().ToString('N'))
[void][IO.Directory]::CreateDirectory($stage)
try {
    Set-DirectoryAcl $stage $operator $false
    $payload=Join-Path $stage 'payload'
    [void][IO.Directory]::CreateDirectory($payload)
    Set-DirectoryAcl $payload $operator $false
    $archive=Join-Path $stage 'package.zip'
    Copy-Package $archive
    # .NET requires an absent extraction destination. Its parent is protected.
    $extracted=Join-Path $stage 'checked'
    Expand-Checked $archive $extracted
    foreach ($entry in [IO.Directory]::EnumerateFileSystemEntries($extracted)) {
        $destination=Join-Path $payload ([IO.Path]::GetFileName($entry))
        if ([IO.Directory]::Exists($entry)) { [IO.Directory]::Move($entry,$destination) }
        else { [IO.File]::Move($entry,$destination) }
    }
    foreach ($entry in (Get-ChildItem -LiteralPath $payload -Force -Recurse)) {
        $acl=Get-Acl -LiteralPath $entry.FullName
        if ($acl.GetOwner([Security.Principal.SecurityIdentifier]) -notin @($admin,$system)) {
            $acl.SetOwner($admin)
            Set-Acl -LiteralPath $entry.FullName -AclObject $acl
        }
    }
    $config=Join-Path $payload 'weight-count.json'
    [IO.File]::Copy((Local-Path $ProfileJson),$config)
    Test-Digest $config $ProfileSha256
    $acl=Get-Acl -LiteralPath $config
    $acl.SetOwner($admin)
    Set-Acl -LiteralPath $config -AclObject $acl
    $revision=Join-Path $payload 'label-revisions'
    [void][IO.Directory]::CreateDirectory($revision)
    Set-DirectoryAcl $revision $operator $false
    $data=Join-Path $payload 'data'
    [void][IO.Directory]::CreateDirectory($data)
    Set-DirectoryAcl $data $operator $true
    $verified=Invoke-Weigh $payload 'count-verify'
    $runtime=Invoke-Weigh $payload 'selftest'
    if ($verified.production_approved -ne $false -or $runtime.selftest -cne 'ok') { throw 'Inactive install verification failed.' }
    [IO.Directory]::Move($payload,$Root)
    @{ installed=$true; mode='weight_count_only'; opened=$false; production_approved=$false
       native_lock_present=$verified.native_lock_present } | ConvertTo-Json -Depth 3
} finally {
    if ([IO.Directory]::Exists($stage)) { [IO.Directory]::Delete($stage,$true) }
}
