# Windows PowerShell 5.1. Code releases are isolated from each module's stable data.
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][ValidateSet('install','verify','rollback')][string]$Action,
    [Parameter(Mandatory=$true)][string]$InstallRoot,
    [string]$PackageZip, [string]$PackageSha256, [string]$OperatorSid,
    [ValidateSet('barcode','vision','vision_barcode','weigh','vision_weigh','custom')][string]$Preset='custom',
    [ValidateSet('barcode','weigh','vision','companion')][string[]]$Modules,
    [ValidateSet('barcode','weigh','vision','companion')][string]$Module,
    [string]$BarcodeData, [string]$WeighData, [string]$VisionData, [string]$CompanionData,
    [string]$CompanionStationId,[string]$CompanionLegacyExe,
    [string]$CompanionRecordDirectory,[string]$CompanionImageDirectory,
    [string]$StationId, [ValidateSet('ko','zh')][string]$Language='zh',
    [switch]$SelfTest
)
$ErrorActionPreference = 'Stop'
$encoding = [Text.UTF8Encoding]::new($false,$true)
$recipe = @{
    barcode=@('barcode'); weigh=@('weigh'); vision=@('vision')
    vision_barcode=@('vision','barcode'); vision_weigh=@('vision','weigh'); custom=@()
}
$entries = @{
    shell='components/shell.zip'; barcode='components/barcode-companion.zip'
    companion='components/barcode-companion.zip'; vision='components/vision.zip'; weigh='components/weigh.zip'
}
$system = [Security.Principal.SecurityIdentifier]::new('S-1-5-18')
$admins = [Security.Principal.SecurityIdentifier]::new('S-1-5-32-544')
$marker = '.wj-production-station.json'
$versionPattern = '^[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}$'

function Under-Path([string]$Child, [string]$Parent) {
    return $Child.StartsWith(($Parent.TrimEnd('\')+'\'),[StringComparison]::OrdinalIgnoreCase)
}

function Local-Path([string]$Path, [bool]$Existing=$true) {
    if ($Path -notmatch '^[A-Za-z]:\\[^:]' -or $Path.Substring(2).Contains(':')) { throw 'Use an absolute fixed-drive path.' }
    $full = [IO.Path]::GetFullPath($Path).TrimEnd('\')
    $drive = [IO.DriveInfo]::new([IO.Path]::GetPathRoot($full))
    if ($drive.DriveType -ne [IO.DriveType]::Fixed) { throw 'Use a local fixed drive.' }
    for ($node = $full; $node -and $node.Length -gt 2; $node = [IO.Path]::GetDirectoryName($node)) {
        try {
            if ([IO.File]::GetAttributes($node) -band [IO.FileAttributes]::ReparsePoint) { throw 'Reparse paths are not supported.' }
        } catch [IO.FileNotFoundException] {} catch [IO.DirectoryNotFoundException] {}
    }
    if ($Existing -and -not ([IO.Directory]::Exists($full) -or [IO.File]::Exists($full))) { throw 'Required local path missing.' }
    return $full
}

function Set-StationAcl([string]$Path, [Security.Principal.SecurityIdentifier]$Sid, [bool]$Writable) {
    $acl = [Security.AccessControl.DirectorySecurity]::new()
    $acl.SetOwner($admins)
    $acl.SetAccessRuleProtection($true,$false)
    $flags = [Security.AccessControl.InheritanceFlags]'ContainerInherit, ObjectInherit'
    foreach ($principal in @($system,$admins,$Sid)) {
        $rights = if ($principal -ne $Sid) { 'FullControl' } elseif ($Writable) { 'Modify' } else { 'ReadAndExecute' }
        $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
            $principal,[Security.AccessControl.FileSystemRights]$rights,$flags,
            [Security.AccessControl.PropagationFlags]::None,[Security.AccessControl.AccessControlType]::Allow
        ))
    }
    [IO.Directory]::SetAccessControl($Path,$acl)
}

function Read-Json([string]$Path, [long]$Maximum=65536) {
    $checked = Local-Path $Path
    if (([IO.FileInfo]::new($checked)).Length -gt $Maximum) { throw 'JSON length exceeds the limit.' }
    return ([IO.File]::ReadAllText($checked,$encoding) | ConvertFrom-Json)
}

function Write-JsonAtomic([string]$Path, $Value) {
    $target = Local-Path $Path $false
    $temporary = Join-Path ([IO.Path]::GetDirectoryName($target)) ('.new-'+[Guid]::NewGuid().ToString('N'))
    $stream = [IO.File]::Open($temporary,[IO.FileMode]::CreateNew)
    try {
        $bytes = $encoding.GetBytes((ConvertTo-Json -InputObject $Value -Depth 8))
        $stream.Write($bytes,0,$bytes.Length)
        $stream.Flush($true)
    } finally { $stream.Dispose() }
    if ([IO.File]::Exists($target)) { [IO.File]::Replace($temporary,$target,$null) }
    else { [IO.File]::Move($temporary,$target) }
}

function Hash-Stream([IO.Stream]$Stream) {
    $hash = [Security.Cryptography.SHA256]::Create()
    try { return ([BitConverter]::ToString($hash.ComputeHash($Stream))).Replace('-','').ToLowerInvariant() }
    finally { $hash.Dispose() }
}

function Safe-Member([string]$Name) {
    if (-not $Name -or $Name.Length -gt 170 -or $Name -match '[\\:*?""<>|\x00-\x1f]') { throw 'Unsafe package path.' }
    foreach ($step in $Name.Split('/')) {
        if ($step -in @('','.','..') -or $step -match '^ |[. ]$' -or
            $step -match '^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)') { throw 'Unsafe package member.' }
    }
    # This inert fixture belongs to the pinned, byte-identical 0.3.2b archive.
    if ($Name -cne 'python/Lib/site-packages/tests/test_outputs/.gitignore' -and
        $Name -match '^data(?:/|$)|(?:^|/)\.(?:env|git|_)[^/]*(?:/|$)|(?:^|/)activation\.json$') {
        throw 'Unexpected installation state in package.'
    }
    return $Name
}

function Zipped-Text($Zip, [string]$Name, [long]$Cap) {
    $member = $Zip.GetEntry($Name)
    if (-not $member -or $member.Length -gt $Cap) { throw 'Missing or oversized package metadata.' }
    $reader = [IO.StreamReader]::new($member.Open(),$encoding,$true)
    try { return $reader.ReadToEnd() } finally { $reader.Dispose() }
}

function Read-Hashes([string]$Text) {
    $result = [Collections.Generic.Dictionary[string,string]]::new([StringComparer]::OrdinalIgnoreCase)
    foreach ($line in ($Text -split '\r?\n')) {
        if (-not $line) { continue }
        if ($line -cnotmatch '^([a-f0-9]{64})  (.+)$') { throw 'Malformed SHA256SUMS.' }
        $digest = $Matches[1]
        $name = Safe-Member $Matches[2]
        if ($name -ieq 'SHA256SUMS' -or $result.ContainsKey($name)) { throw 'Duplicate checksum path.' }
        $result.Add($name,$digest)
    }
    return ,$result
}

function Zip-Entries($Zip, $Checks, [long]$Budget, [bool]$Outer) {
    if ($Zip.Entries.Count -ne $Checks.Count+1 -or $Zip.Entries.Count -gt 12000) { throw 'Package count differs.' }
    $result = [Collections.Generic.Dictionary[string,IO.Compression.ZipArchiveEntry]]::new([StringComparer]::OrdinalIgnoreCase)
    $total = 0L
    foreach ($entry in $Zip.Entries) {
        $name = Safe-Member $entry.FullName
        $total += $entry.Length
        $cap = if ($Outer -and $entries.Values -ccontains $name) { 110MB }
            elseif ($name -ceq 'python/Lib/site-packages/cv2/cv2.pyd') { 96MB } else { 64MB }
        if ($entry.Length -gt $cap -or $total -gt $Budget -or $result.ContainsKey($name) -or
            ($name -cne 'SHA256SUMS' -and -not $Checks.ContainsKey($name)) -or
            (($entry.ExternalAttributes -shr 16) -band 61440) -eq 40960) { throw 'Unsafe package archive.' }
        $result.Add($name,$entry)
    }
    return ,$result
}

function Copy-Checked($Member, [string]$Path, [string]$Checksum) {
    [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($Path))
    $target = Local-Path $Path $false
    if ($target.Length -ge 250) { throw 'Install path is too long for the portable app.' }
    $output = [IO.File]::Open($target,[IO.FileMode]::CreateNew,[IO.FileAccess]::ReadWrite)
    $inputStream = $null
    try {
        $inputStream = $Member.Open()
        $buffer = New-Object byte[] 131072
        $written = 0L
        while (($read = $inputStream.Read($buffer,0,$buffer.Length)) -gt 0) {
            $written += $read
            if ($written -gt $Member.Length) { throw 'Package expanded beyond its declared size.' }
            $output.Write($buffer,0,$read)
        }
        $output.Position = 0
        if ($output.Length -ne $Member.Length -or (Hash-Stream $output) -cne $Checksum) { throw 'Payload checksum differs.' }
    } finally {
        if ($inputStream) { $inputStream.Dispose() }
        $output.Dispose()
    }
}

function Verify-Release([string]$Path) {
    $installed = Local-Path $Path
    $manifest = Local-Path (Join-Path $installed 'SHA256SUMS')
    if (([IO.FileInfo]::new($manifest)).Length -gt 524288) { throw 'Component manifest too large.' }
    $checks = Read-Hashes ([IO.File]::ReadAllText($manifest,$encoding))
    if (-not $checks.ContainsKey('python/python.exe')) { throw 'Missing component runtime.' }
    foreach ($name in $checks.Keys) {
        $file = Local-Path (Join-Path $installed ($name.Replace('/','\')))
        if ((Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash.ToLowerInvariant() -cne $checks[$name]) { throw 'Installed component checksum differs.' }
    }
    return $checks.Count
}

function Stage-Component($Outer, $Hashes, $Release, [string]$Role, [string]$Nested, [string]$Stage) {
    $archivePath = Join-Path $Stage 'component.zip'
    Copy-Checked $Outer[$Nested] $archivePath $Hashes[$Nested]
    $final = Join-Path $Stage 'payload'
    [void][IO.Directory]::CreateDirectory($final)
    $zip = [IO.Compression.ZipFile]::OpenRead($archivePath)
    try {
        $manifest = Zipped-Text $zip 'SHA256SUMS' 524288
        $checks = Read-Hashes $manifest
        $files = Zip-Entries $zip $checks 256MB $false
        if (-not $checks.ContainsKey('python/python.exe')) { throw 'Missing portable Python.' }
        foreach ($name in $checks.Keys) {
            Copy-Checked $files[$name] (Join-Path $final ($name.Replace('/','\'))) $checks[$name]
        }
        [IO.File]::WriteAllText((Join-Path $final 'SHA256SUMS'),$manifest,$encoding)
    } finally { $zip.Dispose() }
    [IO.File]::Delete($archivePath)
    $destination = Local-Path (Join-Path $releases ($Role+'\'+$Release.version)) $false
    if ([IO.Directory]::Exists($destination)) {
        $oldHash = (Get-FileHash -LiteralPath (Join-Path $destination 'SHA256SUMS') -Algorithm SHA256).Hash
        $newHash = (Get-FileHash -LiteralPath (Join-Path $final 'SHA256SUMS') -Algorithm SHA256).Hash
        if ($oldHash -ne $newHash) { throw 'An existing release has different bytes.' }
        [void](Verify-Release $destination)
        [IO.Directory]::Delete($final,$true) # Only the just-extracted duplicate in the unique staging folder.
    } else {
        [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($destination))
        [IO.Directory]::Move($final,$destination)
    }
    [IO.Directory]::Delete($Stage)
    return $destination
}

function Read-Map([string]$File) {
    $map = @{}
    foreach ($property in (Read-Json $File).PSObject.Properties) {
        $role = $property.Name
        if ($role -cnotin @('barcode','vision','weigh','companion')) { throw 'Invalid installed module.' }
        $value = $property.Value
        $code = Local-Path $value.root
        $data = Local-Path $value.data
        if (-not (Under-Path $code (Join-Path $releases $role))) { throw 'Module lies outside its release folder.' }
        $version = [IO.Path]::GetFileName($code)
        if ($version -notmatch $versionPattern -or $code -ine (Join-Path $releases ($role+'\'+$version)) -or
            -not [IO.Directory]::Exists($data) -or (Under-Path $data $releases)) { throw 'Invalid module path.' }
        $map[$role] = @{root=$code; data=$data}
    }
    return $map
}

function Read-NativeData([string]$Role, [string]$Path) {
    if (-not $Path) { throw "Supply the existing native data path for $Role." }
    $data = Local-Path $Path
    if (-not [IO.Directory]::Exists($data) -or ($Role -ne 'vision' -and [IO.Path]::GetFileName($data) -ine 'data' -and $Role -ne 'companion') -or
        (Under-Path $data $releases)) { throw 'Use the stable native data directory, outside the new code.' }
    if ($Role -in @('barcode','weigh')) {
        $config = Read-Json (Join-Path ([IO.Path]::GetDirectoryName($data)) 'replacement.json') 8192
        $expected = if ($Role -eq 'weigh') { 'weigh_label' } else { 'barcode' }
        if ($config.app -cne $expected) { throw 'Native installation application differs.' }
    } elseif ($Role -eq 'companion') {
        if ([IO.Path]::GetFileName($data) -ine 'vision') { throw 'Use the native vision companion data folder.' }
        [void](Local-Path (Join-Path $data 'vision.json'))
    }
    return $data
}

function Assert-ProcessesClosed([string[]]$Roots) {
    $resolved = @($Roots | Where-Object { $_ } | Select-Object -Unique)
    if (-not $resolved.Count) { return }
    foreach ($process in (Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" -OperationTimeoutSec 6)) {
        foreach ($releaseRoot in $resolved) {
            if ($process.ExecutablePath -in @((Join-Path $releaseRoot 'python\python.exe'),(Join-Path $releaseRoot 'python\pythonw.exe'))) {
                throw 'Close the affected process normally before changing its release.'
            }
        }
    }
}

function Run-Python([string]$Code, [string[]]$Arguments) {
    $python = Local-Path (Join-Path $Code 'python\python.exe')
    & $python -I -B @Arguments
    if ($LASTEXITCODE -ne 0) { throw 'Module preflight failed.' }
}

function Checked-Package([string[]]$Selected, [string]$Stage) {
    $bundle = Local-Path $PackageZip
    if ($PackageSha256 -notmatch '^[0-9a-f]{64}$') { throw 'Supply the approved outer ZIP SHA-256.' }
    $handle = [IO.File]::Open($bundle,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read)
    $archive = $null
    try {
        if ($handle.Length -gt 256MB -or (Hash-Stream $handle) -ine $PackageSha256) { throw 'Outer package SHA-256 differs.' }
        $handle.Position = 0
        $archive = [IO.Compression.ZipArchive]::new($handle,[IO.Compression.ZipArchiveMode]::Read,$true,$encoding)
        $checks = Read-Hashes (Zipped-Text $archive 'SHA256SUMS' 65536)
        $files = Zip-Entries $archive $checks 256MB $true
        $release = (Zipped-Text $archive 'release.json' 8192) | ConvertFrom-Json
        if ($release.schema -ne 1 -or $release.version -notmatch $versionPattern) { throw 'Invalid release identity.' }
        $releaseStream = $files['release.json'].Open()
        try {
            if ((Hash-Stream $releaseStream) -cne $checks['release.json']) { throw 'Release manifest checksum differs.' }
        } finally { $releaseStream.Dispose() }
        $layout = $entries
        if ($release.PSObject.Properties['profile']) {
            if ($release.profile -cne 'imm11') { throw 'Invalid package profile.' }
            $layout = @{shell=$entries.shell; companion=$entries.shell; vision=$entries.vision; weigh=$entries.weigh}
        }
        if (@($release.modules.PSObject.Properties).Count -ne $layout.Count -or
            @($release.sha256.PSObject.Properties).Count -ne @($layout.Values | Select-Object -Unique).Count -or
            @($Selected | Where-Object { -not $layout.ContainsKey($_) }).Count) {
            throw 'Components do not match the package profile.'
        }
        foreach ($role in $layout.Keys) {
            $nested = $layout[$role]
            if (-not $files.ContainsKey($nested) -or $release.modules.$role -cne $nested -or
                $release.sha256.PSObject.Properties[$nested].Value -cne $checks[$nested]) { throw 'Invalid component manifest.' }
        }
        $paths = @{}
        foreach ($role in $Selected) {
            $candidate = Join-Path $Stage $role
            [void][IO.Directory]::CreateDirectory($candidate)
            $paths[$role] = Stage-Component $files $checks $release $role ($layout[$role]) $candidate
        }
        [IO.Directory]::Delete($Stage)
        return @{version=$release.version; roots=$paths}
    } finally {
        if ($archive) { $archive.Dispose() }
        $handle.Dispose()
    }
}

$root = Local-Path $InstallRoot $false
$parent = [IO.Path]::GetDirectoryName($root)
$rootParent = if ($parent -ieq [IO.Path]::GetPathRoot($root)) { $parent } else { Local-Path $parent }
$leaf = [IO.Path]::GetFileName($root)
if ($leaf -notmatch '^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$' -or
    $leaf -match '^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])$') { throw 'Choose a distinct station install folder.' }
$releases = Join-Path $root 'releases'
$stationData = Join-Path $root 'station-data'
$mapPath = Join-Path $root 'module-map.json'
$launcher = Join-Path $root 'start-station.cmd'
$identityPath = Join-Path $root $marker
$state = $null
if ([IO.File]::Exists($identityPath)) {
    $state = Read-Json $identityPath
    if ($state.schema -ne 'wj.station.install.v1' -or $state.root -ine $root -or $state.shell_version -notmatch $versionPattern) {
        throw 'Station installation identity differs.'
    }
} elseif ([IO.Directory]::Exists($root) -or $Action -ne 'install' -or $Module) {
    throw 'Use a new folder or a complete station installation.'
}

if ($Action -ne 'verify') {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = [Security.Principal.WindowsPrincipal]::new($identity)
    if ($identity.User -ne $system -and -not $principal.IsInRole($admins)) { throw 'Run as an administrator.' }
}
if ($Action -eq 'install') {
    Add-Type -AssemblyName System.IO.Compression
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $requested = @($Modules | Where-Object { $_ } | ForEach-Object { $_.ToLowerInvariant() } | Select-Object -Unique)
    $expected = @($recipe[$Preset])
    if (-not $requested.Count) { $requested = $expected }
    $paths = @{barcode=$BarcodeData; weigh=$WeighData; vision=$VisionData; companion=$CompanionData}
    $companionSetup = $null
    if ($CompanionStationId -or $CompanionLegacyExe -or $CompanionRecordDirectory -or $CompanionImageDirectory) {
        if ($state -or 'companion' -notin $requested -or $CompanionData -or
            $CompanionStationId -cnotmatch '^[A-Za-z0-9][A-Za-z0-9_-]{0,55}-vision$' -or
            -not $CompanionLegacyExe -or -not $CompanionRecordDirectory) {
            throw 'Provide a dedicated vision station ID, vendor executable and record path for a fresh companion.'
        }
        $vendorExe = Local-Path $CompanionLegacyExe
        $vendorRecords = Local-Path $CompanionRecordDirectory
        if ([IO.Path]::GetFileName($vendorExe) -ine 'SLV_Standard.exe' -or -not [IO.File]::Exists($vendorExe) -or
            [IO.Path]::GetFileName($vendorRecords) -ine 'RecordData' -or -not [IO.Directory]::Exists($vendorRecords)) {
            throw 'Select the vendor SLV_Standard.exe and RecordData folder.'
        }
        $vendorImages = $null
        if ($CompanionImageDirectory) {
            $vendorImages = Local-Path $CompanionImageDirectory
            if ([IO.Path]::GetFileName($vendorImages) -ine 'Pic' -or -not [IO.Directory]::Exists($vendorImages)) {
                throw 'Select the vendor Pic folder.'
            }
        }
        $companionSetup = @{
            schema=1; station_id=$CompanionStationId; language=$Language; log_format='single_camera'
            legacy_exe=$vendorExe; record_dir=$vendorRecords; image_dir=$vendorImages
            restart_enabled=$false; log_policy=$null; image_policy=$null
        }
    }
    if (-not $state) {
        if ($OperatorSid -notmatch '^S-1-5-21-(?:\d+-){3}\d+$' -and $OperatorSid -notmatch '^S-1-12-1-(?:\d+-){3}\d+$') {
            throw 'Supply the intended Windows operator account SID.'
        }
        if (-not $requested.Count -or @($expected | Where-Object { $_ -notin $requested }).Count -or
            ($Preset -ne 'custom' -and
             @($requested | Where-Object { $_ -notin $expected -and ($_ -ne 'companion' -or 'vision' -notin $expected) }).Count)) {
            throw 'Choose a valid module combination.'
        }
        if ($StationId -and $StationId -notmatch '^[A-Za-z0-9][A-Za-z0-9_-]{0,55}$') { throw 'Invalid optional station bootstrap ID.' }
        if ('vision' -in $requested -and -not $VisionData -and $BarcodeData) {
            $nativeBarcode = Read-NativeData 'barcode' $BarcodeData
            $priorVision = Local-Path (Join-Path $nativeBarcode 'vision-universal') $false
            if ([IO.Directory]::Exists($priorVision)) { $paths['vision'] = $priorVision }
        }
        foreach ($role in $requested) {
            if ($role -eq 'companion' -and $companionSetup) { continue }
            if ($role -ne 'vision' -or $paths[$role]) { $paths[$role] = Read-NativeData $role $paths[$role] }
        }
        $finalRoot = $root
        $stage = Join-Path $rootParent ('.wj-staging-'+[Guid]::NewGuid().ToString('N'))
        [void][IO.Directory]::CreateDirectory($stage)
        $sid = [Security.Principal.SecurityIdentifier]::new($OperatorSid)
        Set-StationAcl $stage $sid $false
        $releases = Join-Path $stage 'releases'
        $stageData = Join-Path $stage 'station-data'
        [void][IO.Directory]::CreateDirectory($stageData)
        Set-StationAcl $stageData $sid $true
        if ('vision' -in $requested -and -not $paths['vision']) {
            [void][IO.Directory]::CreateDirectory((Join-Path $stageData 'vision'))
            $paths['vision'] = Join-Path $stationData 'vision'
        }
        $payload = Checked-Package (@('shell')+$requested) (Join-Path $stage 'incoming')
        if ($companionSetup) {
            $companionStage = Join-Path $stageData 'companion\vision'
            [void][IO.Directory]::CreateDirectory($companionStage)
            Write-JsonAtomic (Join-Path $companionStage 'vision.json') $companionSetup
            Run-Python $payload.roots['companion'] @('-m','field_replacement.vision','--data-dir',$companionStage,'--check-config')
            $paths['companion'] = Join-Path $stationData 'companion\vision'
        }
        $selected = @{}
        foreach ($role in $requested) {
            $relative = $payload.roots[$role].Substring($stage.Length+1)
            $selected[$role] = @{root=(Join-Path $finalRoot $relative); data=$paths[$role]}
        }
        Write-JsonAtomic (Join-Path $stage $marker) @{schema='wj.station.install.v1'; root=$finalRoot; shell_version=$payload.version}
        Write-JsonAtomic (Join-Path $stage 'module-map.json') $selected
        if ($StationId) {
            Run-Python $payload.roots['shell'] @('-m','field_replacement.station','configure','--data-dir',$stageData,
                '--station-id',$StationId,'--preset',$Preset,'--language',$Language,'--modules',($requested -join ','))
        }
        $batch = @'
@echo off
"%~dp0releases\shell\SHELL_VERSION\python\python.exe" -I -B -m field_replacement.station serve --data-dir "%~dp0station-data" --module-map "%~dp0module-map.json"
'@
        [IO.File]::WriteAllText((Join-Path $stage 'start-station.cmd'),$batch.Replace('SHELL_VERSION',$payload.version),[Text.Encoding]::ASCII)
        [IO.Directory]::Move($stage,$finalRoot)
        @{action='install'; version=$payload.version; modules=$requested; started=$false; localFallback=[bool]$StationId} |
            ConvertTo-Json -Depth 5
        return
    }

    if (-not $Module) { throw 'Use -Module to install or update one component.' }
    $Module = $Module.ToLowerInvariant()
    $operation = [IO.File]::Open((Join-Path $root '.deploy-lock'),[IO.FileMode]::OpenOrCreate,[IO.FileAccess]::ReadWrite,[IO.FileShare]::None)
    try {
        $current = Read-Map $mapPath
        $previous = $current[$Module]
        if ($previous -and $paths[$Module] -and (Local-Path $paths[$Module]) -ine $previous.data) {
            throw 'Changing a stable data location during a release is prohibited.'
        }
        $data = if ($previous) { $previous.data } elseif ($Module -eq 'vision' -and -not $paths[$Module]) {
            $dataPath = Join-Path $stationData 'vision'
            [void][IO.Directory]::CreateDirectory($dataPath)
            Local-Path $dataPath
        } else { Read-NativeData $Module $paths[$Module] }
        $nativeRoot = if ($Module -in @('barcode','weigh')) { [IO.Path]::GetDirectoryName($data) }
                      elseif ($Module -eq 'companion') { [IO.Path]::GetDirectoryName([IO.Path]::GetDirectoryName($data)) }
        Assert-ProcessesClosed @($previous.root,$nativeRoot)
        $candidate = Join-Path $root ('incoming\'+[Guid]::NewGuid().ToString('N'))
        $payload = Checked-Package @($Module) $candidate
        $newRoot = $payload.roots[$Module]
        if ($previous -and $previous.root -ine $newRoot) {
            $ledger = Join-Path $root ('rollback\'+$Module)
            [void][IO.Directory]::CreateDirectory($ledger)
            Write-JsonAtomic (Join-Path $ledger ([DateTime]::UtcNow.Ticks.ToString()+'-'+[Guid]::NewGuid().ToString('N')+'.json')) $previous
        }
        Assert-ProcessesClosed @($previous.root,$nativeRoot,$newRoot)
        $current[$Module] = @{root=$newRoot; data=$data}
        Write-JsonAtomic $mapPath $current
        @{action='install_module'; module=$Module; version=$payload.version; started=$false} | ConvertTo-Json
    } finally { $operation.Dispose() }
    return
}

$installed = Read-Map $mapPath
$shellCode = Local-Path (Join-Path $releases ('shell\'+$state.shell_version))
if ($Action -eq 'verify') {
    $checks = @{}
    foreach ($role in $installed.Keys) { $checks[$role] = Verify-Release $installed[$role].root }
    $checks['shell'] = Verify-Release $shellCode
    if ($SelfTest) {
        Run-Python $shellCode @('-m','field_replacement.station','selftest')
        foreach ($role in $installed.Keys) {
            $argumentsForRole = switch ($role) {
                barcode { @('-m','field_replacement.barcode','--selftest') }
                weigh { @('-m','field_replacement.weigh','selftest') }
                companion { @('-m','field_replacement.vision','--selftest') }
                vision { @('-m','field_replacement.vision_universal.field_launcher','--selftest') }
            }
            Run-Python $installed[$role].root $argumentsForRole
            if ($role -eq 'companion') {
                Run-Python $installed[$role].root @('-m','field_replacement.vision','--data-dir',$installed[$role].data,'--check-config')
            }
        }
    }
    $browser = (Run-Python $shellCode @('-m','field_replacement.station','browser-info') | Out-String) |
        ConvertFrom-Json
    @{action='verify'; shell_version=$state.shell_version; payload_checks=$checks; browser=$browser
      launch_enabled=[IO.File]::Exists($launcher); roles=@($installed.Keys | Sort-Object)} | ConvertTo-Json -Depth 5
    return
}

$operation = [IO.File]::Open((Join-Path $root '.deploy-lock'),[IO.FileMode]::OpenOrCreate,[IO.FileAccess]::ReadWrite,[IO.FileShare]::None)
try {
    $installed = Read-Map $mapPath
    if ($Module) {
        $Module = $Module.ToLowerInvariant()
        $current = $installed[$Module]
        if (-not $current) { throw 'Module is not installed.' }
        Assert-ProcessesClosed @($current.root)
        $ledger = Local-Path (Join-Path $root ('rollback\'+$Module))
        $candidates = @(Get-ChildItem -LiteralPath $ledger -Filter '*.json' -File | Sort-Object Name -Descending)
        $target = $null
        foreach ($candidate in $candidates) {
            $data = Read-Json $candidate.FullName
            $oldRoot = Local-Path $data.root
            if (([IO.Path]::GetFileName($oldRoot) -notmatch $versionPattern) -or
                $oldRoot -ine (Join-Path $releases ($Module+'\'+[IO.Path]::GetFileName($oldRoot))) -or
                $data.data -ine $current.data) { throw 'Rollback record cannot change the data path or module identity.' }
            if ($oldRoot -ine $current.root) {
                $target = $oldRoot
                break
            }
        }
        if (-not $target) { throw 'No previous release for this module.' }
        Assert-ProcessesClosed @($target)
        [void](Verify-Release $target)
        Assert-ProcessesClosed @($current.root,$target)
        $installed[$Module] = @{root=$target; data=$current.data}
        Write-JsonAtomic $mapPath $installed
        @{action='rollback_module'; module=$Module; version=[IO.Path]::GetFileName($target); started=$false} | ConvertTo-Json
    } else {
        Assert-ProcessesClosed (@($shellCode)+@($installed.Values | ForEach-Object { $_.root }))
        $rollback = Join-Path $root 'rollback'
        [void][IO.Directory]::CreateDirectory($rollback)
        if ([IO.File]::Exists($launcher)) {
            [IO.File]::Move((Local-Path $launcher),(Join-Path $rollback ('start-station-'+[Guid]::NewGuid().ToString('N')+'.disabled')))
        }
        @{action='rollback_station'; launch_enabled=$false; kept_data=$true; start_native_manually=$true} | ConvertTo-Json
    }
} finally { $operation.Dispose() }
