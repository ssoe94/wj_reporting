$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$names = @('BarcodeManager.exe','Weight Label Station.exe','SLV_Standard.exe')
$status = [ordered]@{ probe='ok'; processes=@(); ports=@(); events=@(); skipped=@() }
try {
    $condition = ($names | ForEach-Object { "Name='$_'" }) -join ' OR '
    $status.processes = @(Get-CimInstance -ClassName Win32_Process -Filter $condition -OperationTimeoutSec 3 | ForEach-Object {
        [ordered]@{name=$_.Name; pid=$_.ProcessId; parentPid=$_.ParentProcessId
            startedUtc=$_.CreationDate.ToUniversalTime().ToString('o')}
    })
} catch { $status.skipped += 'processes' }
try {
    $status.ports = @(Get-CimInstance -ClassName Win32_PnPEntity -Filter "PNPClass='Ports'" -OperationTimeoutSec 3 | ForEach-Object {
        if ($_.Name -match '\((COM\d+)\)') {
            [ordered]@{port=$Matches[1]; state=$_.Status; problemCode=$_.ConfigManagerErrorCode}
        }
    })
} catch { $status.skipped += 'ports' }
$since = (Get-Date).AddMinutes(-10)
try {
    $query = @{LogName='Application';Id=1000,1001,1002,1026;StartTime=$since}
    $status.events = @(Get-WinEvent -FilterHashtable $query -MaxEvents 200 | ForEach-Object {
        $event = $_
        $values = @($event.Properties | ForEach-Object { [string]$_.Value })
        $matched = @($names | Where-Object { $name=$_; @($values | Where-Object { $_ -eq $name -or $_.EndsWith('\' + $name,[StringComparison]::OrdinalIgnoreCase) }).Count -gt 0 })
        if ($matched.Count) {
            [ordered]@{app=$matched[0]; id=$event.Id; source=$event.ProviderName; record=$event.RecordId
                timeUtc=$event.TimeCreated.ToUniversalTime().ToString('o'); hang=($values -contains 'AppHangB1')}
        }
    })
} catch { if ($_.FullyQualifiedErrorId -notlike 'NoMatchingEventsFound*') { $status.skipped += 'application_events' } }
try {
    $query = @{LogName='System';Id=41,6008,219;StartTime=$since}
    $status.events += @(Get-WinEvent -FilterHashtable $query -MaxEvents 80 | Where-Object {
        ($_.Id -eq 41 -and $_.ProviderName -eq 'Microsoft-Windows-Kernel-Power') -or
        ($_.Id -eq 6008 -and $_.ProviderName -eq 'EventLog') -or
        ($_.Id -eq 219 -and $_.ProviderName -eq 'Microsoft-Windows-Kernel-PnP')
    } | ForEach-Object {
        [ordered]@{app=$null; id=$_.Id; source=$_.ProviderName; record=$_.RecordId
            timeUtc=$_.TimeCreated.ToUniversalTime().ToString('o'); hang=$false}
    })
} catch { if ($_.FullyQualifiedErrorId -notlike 'NoMatchingEventsFound*') { $status.skipped += 'system_events' } }
ConvertTo-Json -InputObject $status -Depth 6 -Compress
