#Requires -Version 5.1
<#
.SYNOPSIS
Samples SLV_Standard process and log-size counters without opening device handles.
.DESCRIPTION
Creates a new UTF-8 JSONL report. Source files are queried for metadata only.
Stop with Ctrl+C or wait for the configured duration. No app, Windows or camera
settings are changed. Use a separate output directory such as C:\WJ_SURVEY.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string] $OutputPath,

    [string] $RecordRoot = 'D:\Cognex\RecordData',

    [ValidateRange(5, 300)]
    [int] $IntervalSeconds = 10,

    [ValidateRange(1, 480)]
    [int] $DurationMinutes = 60
)

$ErrorActionPreference = 'Stop'
$maxBytes = 16MB
$maxProcesses = 8
$schema = 'wj.slv-process-sample.v1'
$utf8 = [Text.UTF8Encoding]::new($false)

function Normalize-LocalPath([string] $Path) {
    if ($Path -notmatch '^[A-Za-z]:\\' -or $Path.Substring(2).Contains(':')) {
        throw 'Use an absolute local path.'
    }
    return [IO.Path]::GetFullPath($Path)
}

function Assert-PlainDirectory([string] $Path) {
    $directory = [IO.DirectoryInfo]::new($Path)
    while ($null -ne $directory) {
        if (-not $directory.Exists) { throw 'Output directory does not exist.' }
        if ($directory.Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw 'Output directory must not be a link or junction.'
        }
        $directory = $directory.Parent
    }
}

function Read-ProcessCounters([Diagnostics.Process] $Process) {
    $item = [ordered]@{ pid = $Process.Id; state = 'unavailable' }
    try {
        $item.session_id = $Process.SessionId
        $item.started_utc = $Process.StartTime.ToUniversalTime().ToString('o')
        $item.cpu_total_ms = [int64]$Process.TotalProcessorTime.TotalMilliseconds
        $item.working_set_bytes = $Process.WorkingSet64
        $item.private_bytes = $Process.PrivateMemorySize64
        $item.handle_count = $Process.HandleCount
        $item.thread_count = $Process.Threads.Count
        $item.state = 'observed'
    } catch {
        $item.error_type = $_.Exception.GetType().Name
    }
    return $item
}

function Read-LogMetadata([string] $Root, [datetime] $Day) {
    $date = $Day.ToString('yyyyMMdd', [System.Globalization.CultureInfo]::InvariantCulture)
    foreach ($suffix in @('RecordLog', 'ERR')) {
        $name = "${date}_${suffix}.txt"
        $item = [ordered]@{ file = $name; state = 'absent' }
        try {
            $file = Get-Item -LiteralPath (Join-Path $Root $name) -Force
            if ($file.PSIsContainer -or ($file.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
                $item.state = 'skipped'
            } else {
                $item.bytes = $file.Length
                $item.last_write_utc = $file.LastWriteTimeUtc.ToString('o')
                $item.state = 'observed'
            }
        } catch [System.Management.Automation.ItemNotFoundException] {
            # This day's log may not exist.
        } catch {
            $item.state = 'unavailable'
            $item.error_type = $_.Exception.GetType().Name
        }
        [pscustomobject]$item
    }
}

function Read-FreeDisk([string] $Root) {
    $roots = @($env:SystemDrive + '\') + @([IO.Path]::GetPathRoot($Root))
    foreach ($driveRoot in ($roots | Select-Object -Unique)) {
        $item = [ordered]@{ drive = $driveRoot.Substring(0, 2); available_bytes = $null; state = 'unavailable' }
        try {
            $drive = [IO.DriveInfo]::new($driveRoot)
            if ($drive.IsReady) {
                $item.available_bytes = $drive.AvailableFreeSpace
                $item.state = 'observed'
            }
        } catch {
            $item.error_type = $_.Exception.GetType().Name
        }
        [pscustomobject]$item
    }
}

function Write-Record($Record, [IO.StreamWriter] $Writer, [int] $Reserve = 0) {
    $line = ConvertTo-Json -InputObject $Record -Compress -Depth 8
    if ($Writer.BaseStream.Position + $utf8.GetByteCount($line) + 2 + $Reserve -gt $maxBytes) {
        return $false
    }
    $Writer.WriteLine($line)
    $Writer.Flush()
    return $true
}

$OutputPath = Normalize-LocalPath $OutputPath
$RecordRoot = Normalize-LocalPath $RecordRoot
if ([IO.Path]::GetExtension($OutputPath) -ine '.jsonl') { throw 'Output must end in .jsonl.' }
if ($OutputPath.StartsWith($RecordRoot.TrimEnd('\') + '\', [StringComparison]::OrdinalIgnoreCase)) {
    throw 'Save the sample report outside RecordData.'
}
Assert-PlainDirectory ([IO.Path]::GetDirectoryName($OutputPath))
if ([IO.DriveInfo]::new([IO.Path]::GetPathRoot($OutputPath)).DriveType -ne [IO.DriveType]::Fixed) {
    throw 'Save the report to a local fixed drive.'
}
if ([IO.DriveInfo]::new([IO.Path]::GetPathRoot($RecordRoot)).DriveType -ne [IO.DriveType]::Fixed) {
    throw 'RecordData must be on a local fixed drive.'
}

$stream = [IO.File]::Open($OutputPath, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::Read)
try {
    $writer = [IO.StreamWriter]::new($stream, $utf8)
    try {
        $header = [ordered]@{
            schema = $schema; kind = 'start'; utc = [DateTimeOffset]::UtcNow.ToString('o')
            interval_seconds = $IntervalSeconds; duration_minutes = $DurationMinutes; limit_bytes = $maxBytes
        }
        [void](Write-Record $header $writer)
        $timer = [Diagnostics.Stopwatch]::StartNew()
        $deadline = [int64]$DurationMinutes * 60 * 1000
        $interval = $IntervalSeconds * 1000
        $sampleNumber = 0
        $reason = 'duration'
        while ($timer.ElapsedMilliseconds -lt $deadline) {
            $startedAt = $timer.ElapsedMilliseconds
            $now = [DateTimeOffset]::Now
            $processes = @()
            $counters = @()
            $queryError = $null
            try {
                $processes = @([Diagnostics.Process]::GetProcessesByName('SLV_Standard'))
                $counters = @($processes | Sort-Object Id | Select-Object -First $maxProcesses |
                    ForEach-Object { Read-ProcessCounters $_ })
            } catch {
                $queryError = $_.Exception.GetType().Name
            } finally {
                foreach ($process in $processes) { $process.Dispose() }
            }
            $record = [ordered]@{
                kind = 'sample'; n = $sampleNumber; utc = $now.UtcDateTime.ToString('o')
                local_time = $now.ToString('o'); elapsed_ms = $startedAt
                process_count = $processes.Count; process_list_limited = ($processes.Count -gt $maxProcesses)
                process_query_error = $queryError; processes = $counters
                log_metadata = @(Read-LogMetadata $RecordRoot $now.Date)
                disk = @(Read-FreeDisk $RecordRoot)
                collection_ms = $timer.ElapsedMilliseconds - $startedAt
            }
            if (-not (Write-Record $record $writer 512)) {
                $reason = 'output_limit'
                break
            }
            $sampleNumber++
            $remaining = [Math]::Min($deadline, $startedAt + $interval) - $timer.ElapsedMilliseconds
            if ($remaining -gt 0) { Start-Sleep -Milliseconds ([int]$remaining) }
        }
        [void](Write-Record @{
            kind = 'stop'; utc = [DateTimeOffset]::UtcNow.ToString('o'); reason = $reason; samples = $sampleNumber
        } $writer)
    } finally {
        $writer.Dispose()
    }
} finally {
    $stream.Dispose()
}
