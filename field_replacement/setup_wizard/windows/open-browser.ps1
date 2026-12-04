# Ask the desktop Explorer process to open a validated target at its own privilege level.
$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [Text.UTF8Encoding]::new($false)
$mode = [Console]::In.ReadLine()
$target = [Console]::In.ReadLine()
$directory = ''
if ($mode -ceq 'url') {
    $parsed = $null
    if (-not [Uri]::TryCreate($target, [UriKind]::Absolute, [ref]$parsed) -or
        $parsed.Scheme -cne 'http' -or $parsed.Host -cne '127.0.0.1' -or
        $parsed.Port -lt 1024 -or $parsed.UserInfo -or $target -match '[\x00-\x20]') {
        throw 'A loopback wizard URL is required.'
    }
    $target = $parsed.AbsoluteUri
} elseif ($mode -ceq 'app') {
    if ($target -notmatch '^[A-Za-z]:\\' -or -not [IO.File]::Exists($target) -or
        ([IO.Path]::GetExtension($target) -ine '.exe' -and
         [IO.Path]::GetFileName($target) -ine 'start-station.cmd')) {
        throw 'An approved local app path is required.'
    }
    $directory = [IO.Path]::GetDirectoryName($target)
} else { throw 'Invalid Explorer mode.' }

$shell = New-Object -ComObject Shell.Application
$location = 0
$root = $null
$desktopHandle = 0
$desktop = $shell.Windows().FindWindowSW([ref]$location, [ref]$root, 8, [ref]$desktopHandle, 1)
if (-not $desktop -or $desktopHandle -eq 0) {
    throw 'The interactive desktop Explorer is unavailable.'
}
$desktop.Document.Application.ShellExecute($target, '', $directory, 'open', 1)
