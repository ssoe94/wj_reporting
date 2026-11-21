# WJ Field Pilot 0.2.1-observe.1

imm10·imm11의 기존 앱 옆에 설치하는 읽기 전용 진단판이다. 기존 앱이 스캐너·저울·인쇄·비전을 계속 담당한다. 관측판의 원장, 커서, 로그는 별도 `data` 폴더에 저장한다.

本工具是 imm10、imm11 的只读诊断程序。扫码、称重、打印和视觉设备继续由原程序控制。通过 `WJ Field Pilot imm10` 或 `WJ Field Pilot imm11` 快捷方式打开诊断页面，右上角选择「中文」，刷新后保留。遇到设备异常请保留原程序及日志，联系负责人。

## Claude 현장 실행 순서

1. `SHA256SUMS`에 있는 ZIP 하나와 PS1 일곱 개를 같은 로컬 폴더에 올린다. 이 문서와 SHA 목록은 대조에 사용한다. 업로드한 파일은 `Get-FileHash -Algorithm SHA256`으로 Mac에서 전달받은 목록과 비교한다. ZIP은 풀어서 설치하지 않는다. 아래 예시는 Windows PowerShell 5.1 DWService 셸에서 실행하며 시스템 실행 정책을 바꾸지 않는다.
2. `Get-CimInstance Win32_UserProfile | Where-Object { -not $_.Special } | Select-Object SID,LocalPath`로 작업자 프로필을 고른다. `$OperatorSid`는 그 프로필의 SID다. 아래 `$OperatorDesktop`, `$Wls`는 각각 실제 작업자 바탕화면과 기존 **Weight Label Station 실행 폴더**의 절대경로를 넣는다. 리디렉션된 바탕화면은 같은 로컬 프로필의 실제 위치를 `-OperatorDesktop`으로 넘긴다. 새 PC 별칭은 오너가 이후 등록할 값으로 정하고 예시 별칭을 확인해서 사용한다.

```powershell
$Staging = 'C:\WJ_SURVEY\field-pilot-020'
$Zip = Join-Path $Staging 'WJ-Field-Pilot-0.2.1-observe.1-win-x64.zip'
$ZipSha = '779889bdbdf4ebf96fd81d199397f6df48a1f7a356e492957f76cc23299f5456'
Get-FileHash -Algorithm SHA256 -LiteralPath $Zip

# imm10에서만 실행
$Bar = Join-Path $OperatorDesktop 'Barcode Reader'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$Staging\install-imm10.ps1" `
  -PackageZip $Zip -PackageSha256 $ZipSha -StationId 'FIELD-PILOT-A' `
  -OperatorSid $OperatorSid -OperatorDesktop $OperatorDesktop -Language ko `
  -BarcodeDb "$Bar\data\barcodes.db" -BarcodeLog "$Bar\logs\app.log" -VisionRoot 'D:\Cognex\RecordData'

# imm11에서만 실행
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$Staging\install-imm11.ps1" `
  -PackageZip $Zip -PackageSha256 $ZipSha -StationId 'FIELD-PILOT-B' `
  -OperatorSid $OperatorSid -OperatorDesktop $OperatorDesktop -Language ko `
  -WeighScans "$Wls\production\scans.sqlite3" -WeighLogs "$Wls\logs" `
  -WeighProduction "$Wls\production\production.sqlite3" -VisionRoot 'D:\Cognex\RecordData'
```

3. 설치 출력 `installed=true`, `verifiedPayloadFiles=95`, `started=false`를 확인한다. 원래 바로가기와 작업 화면, COM 등록을 설치 전 상태와 비교한다. 경로·해시·SID·유효성 오류가 나면 설치를 중단한다. 두 명령을 한 PC에 모두 실행하지 않는다.

```powershell
# 해당 PC에 맞춰 imm10 또는 imm11
$Slot = 'imm10'
$Root = "C:\WJ\FieldPilot-$Slot"
Set-Location -LiteralPath $Root
& "$Root\python\python.exe" -B -m field_pilot selftest
& "$Root\python\python.exe" -B -m field_pilot observe-once --data-dir "$Root\data"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$Staging\verify-$Slot.ps1"
```

4. `SELFTEST OK`, `LOCAL OBSERVATION OK`, `shortcutMatches=true`, `heartbeat=offline_verification`, 새 일자 로그와 짧은 `statusAgeSeconds`를 확인한다. `observe-once`는 가져온 연결 설정이 있어도 네트워크를 쓰지 않는다. 첫 확인은 기준 커서를 만드는 단계다. 이후 기존 앱의 새 기록부터 원장에 들어온다. Windows 이벤트 뷰어·CIM 권한 문제는 `system_snapshot.skipped`나 `system_probe_failed`에서 확인한다.
5. 화면 검증은 작업자 세션에서 새 바로가기 하나로 한다. imm10은 `http://127.0.0.1:8774/`, imm11은 `http://127.0.0.1:8775/`를 연다. 다른 프로그램이 포트를 쓰면 해당 프로세스를 중단하지 않고 설치 포트를 조정할 시점에 다시 검증한다. 한국어/중국어를 전환해 새로고침 뒤 유지되는지 보고, 원래 앱 상태와 COM 등록, 디스크 여유를 재대조한다. 연결 미설정이면 `connection_not_configured`와 미전송 수가 정상이다. 포트·판정·작업 화면에 이상이 생기거나 수집 오류가 반복되면 새 관측판을 중단하고 아래 되돌리기를 사용한다.

## imm11 DB 프로파일

출력·발급 작업이 멎고 진행 중인 거래가 없는 유휴 때만 수행한다. DB 전체를 복사할 필요가 없다. 출력 파일은 새 이름이어야 한다.

```powershell
$Root = 'C:\WJ\FieldPilot-imm11'
Set-Location -LiteralPath $Root
& "$Root\python\python.exe" -B -m field_pilot.db_profile `
  --db "$Wls\production\production.sqlite3" --output "$Root\data\production-profile-01.json" --seconds 25
```

바뀌는 DB, 내용이 있는 WAL/journal, 자원 제한 적용 실패, 쿼리 시간 제한은 출력의 상태·사유로 확인한다. 차단을 우회하지 않는다. 대형 표는 표본·하한·추정 방법이 JSON에 기록된다. 결과 JSON만 로컬 검토 대상으로 삼는다.

## 중앙 연결은 오너가 수행

오너는 **사출 → 사출 현장 모니터링 → 현장 PC 관리**에서 설치와 같은 PC 별칭을 등록한다. **토큰 발급 → 연결 JSON 복사**로 받은 파일을 접근 제한된 로컬 경로에 저장한다. 관측판이 실행 중이면 그 관측판을 먼저 정상 종료한 뒤 오너가 설치 폴더에서 아래 명령을 실행한다. 토큰은 전달 자료·메신저·로그에 포함하지 않는다.

```powershell
Set-Location -LiteralPath $Root
& "$Root\python\python.exe" -B -m field_pilot owner-import --data-dir "$Root\data" --connection $OwnerConnectionJson
```

`OWNER CONNECTION SAVED` 후 작업자 세션에서 같은 진단 바로가기를 실행한다. 이후 `heartbeat=accepted`와 관리 화면의 해당 PC 갱신을 각각 확인한다. 등록 전 기록은 로컬 원장에 보관한다. 설치 전 과거 이력은 자동 재전송하지 않는다. 비전 로그는 카메라별 로컬 진단으로 유지한다.

## 되돌리기

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$Staging\rollback-$Slot.ps1" -RequestStop
```

관측판에 정상 종료를 요청하고 대기한 뒤 이 설치 폴더와 소유 바로가기를 `C:\WJ\FieldPilot-rollback\`으로 이동한다. `inactive=true` 및 원래 바로가기·앱 상태를 확인한다. 시간 초과나 바로가기 불일치 시 중단한다. 보관 폴더에는 관측 데이터와 오너가 가져온 연결 설정이 있을 수 있으므로 통째로 전송하지 않는다.
