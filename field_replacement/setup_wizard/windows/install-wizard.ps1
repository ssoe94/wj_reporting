# Offline maintenance installation. The operator uses one desktop icon.
[CmdletBinding(DefaultParameterSetName='Zip')]
param(
    [Parameter(Mandatory=$true, ParameterSetName='Zip')][string]$PackageZip,
    [Parameter(Mandatory=$true, ParameterSetName='Parts')][string]$PackageParts,
    [Parameter(Mandatory=$true)][ValidatePattern('^[0-9a-fA-F]{64}$')][string]$PackageSha256,
    [Parameter(Mandatory=$true)][string]$ProfileJson,
    [Parameter(Mandatory=$true)][ValidatePattern('^[0-9a-fA-F]{64}$')][string]$ProfileSha256,
    [Parameter(Mandatory=$true)][ValidatePattern('^S-1-(5-21|12-1)(-[0-9]{1,10}){4}$')][string]$OperatorSid,
    [string]$Imm11PrivateZip,
    [ValidatePattern('^[0-9a-fA-F]{64}$')][string]$Imm11PrivateSha256,
    [switch]$VerifyOnly,
    [switch]$PublishSmoke
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version 2.0
$fromParts = $PSCmdlet.ParameterSetName -eq 'Parts'
$admin = [Security.Principal.SecurityIdentifier]::new('S-1-5-32-544')
$system = [Security.Principal.SecurityIdentifier]::new('S-1-5-18')
$operator = [Security.Principal.SecurityIdentifier]::new($OperatorSid)
$current = [Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not [Environment]::Is64BitProcess -or -not $current.IsInRole($admin)) {
    throw 'Run this maintenance installer using 64-bit Windows PowerShell as Administrator.'
}

function Test-LocalDirectory([string]$Path) {
    if ($Path -notmatch '^[a-zA-Z]:\\' -or -not [IO.Directory]::Exists($Path)) {
        throw 'A local directory is required.'
    }
    $entry = [IO.DirectoryInfo]::new($Path)
    while ($null -ne $entry) {
        if ($entry.Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw 'Reparse-point directory refused.'
        }
        $entry = $entry.Parent
    }
}

function Set-ProtectedAcl([string]$Path, [bool]$OperatorReadable) {
    if ([IO.Directory]::Exists($Path)) {
        $acl = [Security.AccessControl.DirectorySecurity]::new()
        $inherit = [Security.AccessControl.InheritanceFlags]'ContainerInherit,ObjectInherit'
    } else {
        $acl = [Security.AccessControl.FileSecurity]::new()
        $inherit = [Security.AccessControl.InheritanceFlags]::None
    }
    $acl.SetOwner($admin)
    $acl.SetAccessRuleProtection($true, $false)
    foreach ($sid in @($admin, $system)) {
        $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
            $sid, 'FullControl', $inherit, 'None', 'Allow'))
    }
    if ($OperatorReadable) {
        $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
            $operator, 'ReadAndExecute', $inherit, 'None', 'Allow'))
    }
    Set-Acl -LiteralPath $Path -AclObject $acl
    $observed = Get-Acl -LiteralPath $Path
    if (-not $observed.AreAccessRulesProtected -or
        $observed.GetOwner([Security.Principal.SecurityIdentifier]) -ne $admin) {
        throw 'Setup directory ACL verification failed.'
    }
    $expected = if ($OperatorReadable) { 3 } else { 2 }
    $rules = @($observed.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier]))
    if ($rules.Count -ne $expected) { throw 'Unexpected setup ACL.' }
    foreach ($rule in $rules) {
        if ($rule.AccessControlType -ne 'Allow' -or (
            ($rule.IdentityReference -eq $operator) -and
            ($rule.FileSystemRights -band [Security.AccessControl.FileSystemRights]'Write,Delete,ChangePermissions,TakeOwnership'))) {
            throw 'Unexpected setup ACL.'
        }
    }
}

function Assert-ProfileMetadata($Value) {
    if ($Value -is [PSCustomObject]) {
        foreach ($item in $Value.PSObject.Properties) {
            if ($item.Name -cne 'credential_roots' -and
                $item.Name -match 'token|password|credential|authorization|secret') {
                throw 'Setup profile must contain no credentials.'
            }
            Assert-ProfileMetadata $item.Value
        }
    } elseif ($Value -is [array]) {
        foreach ($item in $Value) { Assert-ProfileMetadata $item }
    }
}

function Read-VerifiedProfile {
    $profilePath = (Get-Item -LiteralPath $ProfileJson).FullName
    $bytes = [IO.File]::ReadAllBytes($profilePath)
    if ($bytes.Length -gt 16384) { throw 'Setup profile is too large.' }
    $hasher = [Security.Cryptography.SHA256]::Create()
    try { $observed = [BitConverter]::ToString($hasher.ComputeHash($bytes)).Replace('-', '') }
    finally { $hasher.Dispose() }
    if ($observed -ine $ProfileSha256) { throw 'Setup profile checksum mismatch.' }
    try {
        $body = [Text.UTF8Encoding]::new($false, $true).GetString($bytes).TrimStart([char]0xfeff)
        $document = ConvertFrom-Json -InputObject $body
    } catch { throw 'Setup profile is not valid UTF-8 JSON.' }
    Assert-ProfileMetadata $document
    if ($document -isnot [PSCustomObject] -or
        $document.PSObject.Properties.Name -notcontains 'profile' -or
        $document.profile -cnotin @('imm10', 'imm11', '55', 'jig') -or
        $document.PSObject.Properties.Name -notcontains 'station_id' -or
        $document.station_id -notmatch '^[A-Za-z0-9][A-Za-z0-9_-]{1,63}$' -or
        $document.PSObject.Properties.Name -notcontains 'server') {
        throw 'Setup profile needs the station and server, and must contain no credentials.'
    }
    $server = $null
    if (-not [Uri]::TryCreate([string]$document.server, [UriKind]::Absolute, [ref]$server) -or
        $server.Scheme -cne 'https' -or $server.UserInfo -or $server.Query -or $server.Fragment) {
        throw 'Setup profile server must be a plain HTTPS origin.'
    }
    [PSCustomObject]@{ Kind = $document.profile; Body = $body }
}

function Copy-CheckedPackage([string]$Target) {
    if (-not $fromParts) {
        [IO.File]::Copy((Get-Item -LiteralPath $PackageZip).FullName, $Target)
    } else {
        Test-LocalDirectory $PackageParts
        $parts = @(Get-ChildItem -LiteralPath $PackageParts -File -Filter 'wizard.part*' | Sort-Object Name)
        if ($parts.Count -lt 1 -or $parts.Count -gt 99) { throw 'DWS package parts are missing.' }
        $joined = [IO.File]::Open($Target, 'CreateNew', 'Write', 'None')
        try {
            for ($i = 0; $i -lt $parts.Count; $i++) {
                if ($parts[$i].Name -cne ('wizard.part{0:D2}' -f ($i + 1)) -or
                    $parts[$i].Length -gt 9500000 -or $parts[$i].Length -lt 1 -or
                    ($i -lt $parts.Count - 1 -and $parts[$i].Length -ne 9500000)) {
                    throw 'A DWS package part is missing, unexpected or incomplete.'
                }
                $inputPart = $parts[$i].OpenRead()
                try { $inputPart.CopyTo($joined) }
                finally { $inputPart.Dispose() }
            }
        } finally { $joined.Dispose() }
    }
    if ((Get-FileHash -LiteralPath $Target -Algorithm SHA256).Hash -ine $PackageSha256) {
        throw 'Setup package checksum mismatch.'
    }
}

function Assert-Archive([string]$Archive, [string]$Target, [string[]]$Allowed = @()) {
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $zip = [IO.Compression.ZipFile]::OpenRead($Archive)
    try {
        $entries = @{}
        foreach ($entry in $zip.Entries) {
            $name = $entry.FullName
            if ($name -notmatch '^[A-Za-z0-9_.+ ()/-]{1,170}$' -or
                $name -match '(?:^|/)(?:\.{1,2}|(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.[^/]*)?)(?:/|$)' -or
                $name -match '(?:^|/)[ ]|[. ](?:/|$)|//|^/|/$' -or
                $entries.ContainsKey($name)) {
                throw 'Unsafe or duplicate Windows archive member.'
            }
            $entries[$name] = $entry
        }
        if (-not $entries.ContainsKey('SHA256SUMS')) { throw 'Archive manifest missing.' }
        $stream = [IO.StreamReader]::new($entries['SHA256SUMS'].Open())
        try { $manifest = $stream.ReadToEnd() }
        finally { $stream.Dispose() }
        $checks = @{}
        foreach ($line in ($manifest -split '\r?\n' | Where-Object { $_ })) {
            if ($line -cnotmatch '^([0-9a-f]{64})  (.+)$' -or
                -not $entries.ContainsKey($Matches[2]) -or $checks.ContainsKey($Matches[2]) -or
                ($Allowed.Count -and $Matches[2] -cnotin $Allowed)) {
                throw 'Invalid archive manifest entry.'
            }
            $checks[$Matches[2]] = $Matches[1]
        }
        if ($checks.Count + 1 -ne $entries.Count -or
            ($Allowed.Count -and $checks.Count -ne $Allowed.Count) -or $checks.ContainsKey('SHA256SUMS')) {
            throw 'Archive content differs from its manifest.'
        }
    } finally { $zip.Dispose() }
    [IO.Compression.ZipFile]::ExtractToDirectory($Archive, $Target)
    foreach ($name in $checks.Keys) {
        $member = Join-Path $Target $name
        if ((Get-FileHash -LiteralPath $member -Algorithm SHA256).Hash -ine $checks[$name]) {
            throw 'Extracted member checksum mismatch.'
        }
    }
}

function Find-OperatorDesktop {
    $profiles = @(Get-CimInstance -Class Win32_UserProfile -Filter "SID='$OperatorSid'")
    if ($profiles.Count -ne 1 -or -not $profiles[0].Loaded) {
        throw 'The intended workstation operator must have a loaded Windows profile.'
    }
    $subkey = "$OperatorSid\Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
    $hive = [Microsoft.Win32.Registry]::Users.OpenSubKey($subkey)
    if ($null -eq $hive) { throw 'Operator Desktop registry key is unavailable.' }
    try {
        $desktop = $hive.GetValue('Desktop', $null, [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)
    } finally { $hive.Dispose() }
    if ($desktop -isnot [string]) { throw 'Operator Desktop registry value is unavailable.' }
    $desktop = $desktop.Replace('%USERPROFILE%', $profiles[0].LocalPath)
    if ($desktop.Contains('%')) { throw 'The workstation Desktop cannot be resolved.' }
    Test-LocalDirectory $desktop
    return $desktop
}

function Set-SetupLink([string]$LinkPath, [string]$InstallRoot) {
    $shell = New-Object -ComObject WScript.Shell
    $link = $shell.CreateShortcut($LinkPath)
    $target = Join-Path $InstallRoot 'python\pythonw.exe'
    $arguments = '-I -B "' + (Join-Path $InstallRoot 'run-wizard.py') + '"'
    $link.TargetPath = $target
    $link.Arguments = $arguments
    $link.WorkingDirectory = $InstallRoot
    $link.Description = 'WJ 현장 설정 · WJ 现场设置'
    $link.Save()

    # MS-SHLLINK ShellLinkHeader.LinkFlags, documented SLDF_RUNAS_USER.
    $bytes = [IO.File]::ReadAllBytes($LinkPath)
    if ($bytes.Length -lt 76 -or [BitConverter]::ToUInt32($bytes, 0) -ne 76 -or
        [BitConverter]::ToString($bytes, 4, 16) -ne '01-14-02-00-00-00-00-00-C0-00-00-00-00-00-00-46') {
        throw 'Unexpected Windows shortcut header.'
    }
    $runAs = [BitConverter]::ToUInt32($bytes, 20) -bor 0x2000
    [BitConverter]::GetBytes([uint32]$runAs).CopyTo($bytes, 20)
    [IO.File]::WriteAllBytes($LinkPath, $bytes)
    $observed = $shell.CreateShortcut($LinkPath)
    if ($observed.TargetPath -ine $target -or $observed.Arguments -cne $arguments -or
        $observed.WorkingDirectory -ine $InstallRoot -or
        -not ([BitConverter]::ToUInt32([IO.File]::ReadAllBytes($LinkPath), 20) -band 0x2000)) {
        throw 'Windows shortcut verification failed.'
    }
    Set-ProtectedAcl $LinkPath $true
}

$programFiles = [Environment]::GetFolderPath([Environment+SpecialFolder]::ProgramFiles)
Test-LocalDirectory $programFiles
$installRoot = Join-Path $programFiles 'WJ Field Setup 050'
$profile = Read-VerifiedProfile
$smokeRoot = Join-Path $programFiles 'WJ Field Setup 050 Smoke'
if ($PublishSmoke -and (-not $VerifyOnly -or $profile.Kind -cne 'jig' -or (Test-Path -LiteralPath $smokeRoot))) {
    throw 'PublishSmoke needs the unused jig VerifyOnly destination.'
}
if ($profile.Kind -ceq 'imm11') {
    if (-not $Imm11PrivateZip -or -not $Imm11PrivateSha256) { throw 'The imm11 precheck archive is required.' }
} elseif ($Imm11PrivateZip -or $Imm11PrivateSha256) {
    throw 'The imm11 precheck archive belongs to imm11 only.'
}
if (-not $VerifyOnly) {
    $desktop = Find-OperatorDesktop
    $shortcut = Join-Path $desktop 'WJ 현장 설정 - WJ 现场设置.lnk'
    if ((Test-Path -LiteralPath $installRoot) -or (Test-Path -LiteralPath $shortcut)) {
        throw 'A setup installation or icon already exists. Preserve it and verify with the maintainer.'
    }
}

$stage = Join-Path $programFiles ('.wj-field-setup-' + [Guid]::NewGuid().ToString('N'))
[void][IO.Directory]::CreateDirectory($stage)
$installed = $false
try {
    Set-ProtectedAcl $stage $false
    $transport = Join-Path $stage 'incoming.zip'
    $payload = Join-Path $stage 'payload'
    Copy-CheckedPackage $transport
    Assert-Archive $transport $payload
    if ($profile.Kind -ceq 'imm11') {
        $private = Join-Path $stage 'private.zip'
        [IO.File]::Copy((Get-Item -LiteralPath $Imm11PrivateZip).FullName, $private)
        if ((Get-FileHash -LiteralPath $private -Algorithm SHA256).Hash -ine $Imm11PrivateSha256) {
            throw 'imm11 private archive checksum mismatch.'
        }
        $precheck = Join-Path $stage 'precheck'
        Assert-Archive $private $precheck @(
            'private/imm11-issuer-plan-046.json', 'private/imm11-issuer-precheck-046.py'
        )
        [IO.Directory]::Move((Join-Path $precheck 'private'), (Join-Path $payload 'private'))
    }
    $runtime = Join-Path $payload 'python\python.exe'
    $runtimeCheck = & $runtime -I -B -c "import ctypes,sqlite3,ssl,struct,sys,tkinter; print('WJ_SETUP_RUNTIME_OK' if sys.version_info[:2] == (3,12) and struct.calcsize('P') == 8 and tkinter.Tcl().eval('info patchlevel') else 'FAIL')"
    if ($LASTEXITCODE -ne 0 -or $runtimeCheck -cne 'WJ_SETUP_RUNTIME_OK' -or
        -not [IO.File]::Exists((Join-Path $payload 'python\pythonw.exe'))) {
        throw 'Isolated Windows Python runtime check failed.'
    }
    [IO.File]::WriteAllText((Join-Path $payload 'profile.json'), $profile.Body, [Text.UTF8Encoding]::new($false))
    $profilePath = Join-Path $payload 'profile.json'
    $synthetic = & $runtime -I -B -c "import sys; sys.path.insert(0, sys.argv[1]); from field_replacement.setup_wizard.__main__ import read_profile; read_profile(sys.argv[2]); print('WJ_SETUP_IMPORT_OK')" $payload $profilePath
    if ($LASTEXITCODE -ne 0 -or $synthetic -cne 'WJ_SETUP_IMPORT_OK') {
        throw 'Wizard import check failed.'
    }

    if ($VerifyOnly -and -not $PublishSmoke) {
        [PSCustomObject]@{ RuntimeVerified = $true; PackageVerified = $true; TclVerified = $true
                          Profile = $profile.Kind; Installed = $false; SmokePublished = $false }
        return
    }
    [IO.File]::WriteAllText((Join-Path $payload 'operator.sid'), ($OperatorSid + [Environment]::NewLine), [Text.Encoding]::ASCII)
    Set-ProtectedAcl $payload $true
    if ($PublishSmoke) {
        # The standalone console smoke cannot read a station profile or launch operations.
        [IO.File]::Delete($profilePath)
    } else {
        [void][IO.Directory]::CreateDirectory((Join-Path $payload 'state'))
    }
    $aclTool = Join-Path ([Environment]::SystemDirectory) 'icacls.exe'
    $null = & $aclTool $payload '/setowner' '*S-1-5-32-544' '/T' '/Q'
    if ($LASTEXITCODE -ne 0) { throw 'Setup payload ownership verification failed.' }
    if ($PublishSmoke) {
        [IO.Directory]::Move($payload, $smokeRoot)
        [PSCustomObject]@{ RuntimeVerified = $true; PackageVerified = $true; TclVerified = $true
                          Profile = $profile.Kind; Installed = $false; SmokePublished = $true; SmokeRoot = $smokeRoot }
        return
    }
    [IO.Directory]::Move($payload, $installRoot)
    $installed = $true
    $link = Join-Path $stage 'wizard.lnk'
    Set-SetupLink $link $installRoot
    [IO.File]::Move($link, $shortcut)
    $installed = $false
    [PSCustomObject]@{ RuntimeVerified = $true; PackageVerified = $true; Profile = $profile.Kind
                      Installed = $true; Shortcut = $shortcut; Activated = $false }
} finally {
    if ($installed) { Remove-Item -LiteralPath $installRoot -Recurse -Force }
    Remove-Item -LiteralPath $stage -Recurse -Force
}
