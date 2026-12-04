# WJ 계량 049 · Windows x64 반입

`Weigh049` 설치는 새 폴더를 사용합니다. `0.3.2b` 원장, 업체 앱, 발급 정책, 프린터와 비전 설정은 각 원래 위치에 있습니다. 이 설치의 시작 대상은 별도의 반제품 기록 화면입니다. 작업자가 쓰는 창은 한국어·중국어 전환을 지원합니다.

## 1. Claude · 비활성 설치

기존 계량·인쇄 창을 정상 종료합니다. DWS에 ZIP 또는 `parts` 전체, `count-deploy.ps1`, 승인한 PC별 `weight-count.json`을 전달합니다. `SHA256SUMS` 및 PC 설정의 체크섬을 검토 기록과 대조합니다. 토큰을 반입 JSON에 넣지 않습니다. 실제 작업자 계정의 SID와 기존 계량 데이터·WJ 연결 위치는 승인한 현장 값으로 사용합니다.

64비트 Windows PowerShell 5.1 관리자 세션에서 실행합니다. `$stage`, `$packageSha`, `$profileSha`, `$operatorSid`는 검토한 값을 사용합니다.

```powershell
$root = Join-Path ([Environment]::GetFolderPath('ProgramFiles')) 'Weigh049'
$tool = Join-Path $stage 'count-deploy.ps1'
& $tool -Action Install -Root $root -PackageParts (Join-Path $stage 'parts') `
  -PackageSha256 $packageSha -ProfileJson (Join-Path $stage 'weight-count.json') `
  -ProfileSha256 $profileSha -OperatorSid $operatorSid
& $tool -Action Verify -Root $root
```

전체 ZIP을 올렸으면 `-PackageParts` 대신 `-PackageZip`으로 ZIP을 가리킵니다. `opened=false`, `production_approved=false`, `profile_verified=true`를 확인합니다. `native_lock_present=false`라면 기존 **검증된 0.3.2b data** 경로에서 앱을 모두 닫은 상태로 표준 잠금 파일 `agent.lock`만 최초 생성합니다. 기존 파일을 덮어쓰지 않습니다. 현장 확인값이 다른 경우 프로필을 검토부터 다시 진행합니다.

```powershell
# 두 계량 앱이 종료되었고 Verify에 표준 잠금 파일 없음이 확인된 경우만 실행
$nativeLock = Join-Path $approvedNativeData 'agent.lock'
if (-not (Test-Path -LiteralPath $nativeLock)) {
  $lock = [IO.File]::Open($nativeLock,'CreateNew','Write','None')
  try { $lock.WriteByte(48); $lock.Flush($true) } finally { $lock.Dispose() }
}
& $tool -Action Verify -Root $root
```

`$approvedNativeData`는 프로필의 기존 설치 경로와 일치해야 합니다. 기존 잠금 파일이 비정상이라면 그대로 보존하고 작업을 중단합니다.


## 2. 작업자 · 기록 시험

작업자 세션에서 `start-count-trial.cmd`를 한 번 엽니다. 화면에 **반제품 · 중량·수량 기록 / 半成品 · 记录重量与数量**가 뜹니다. 저울 영점→표준 분동→승인 시료의 안정 순중량과 실물 수량→기록→시료 제거 순서로 시험합니다. 물건을 빼기 전에는 같은 측정을 다시 저장할 수 없어야 합니다. 실제 WJ와 연결하지 않는 시험 원장에서 중량·확인 수량·시각을 대조합니다. 작업자는 스캐너, 프린터, 비전의 기동이 없는지도 확인합니다.

시험 승인 이후에만 Claude가 로컬 관리자 세션에서 아래를 실행합니다. 작업창은 닫아 둡니다.

```powershell
$py = Join-Path $root 'python\python.exe'
$data = Join-Path $root 'data'
$profile = Join-Path $root 'weight-count.json'
& $py -I -B -m field_replacement.weigh count-approve --data-dir $data --profile $profile --reason $ownerReason
& $tool -Action Verify -Root $root
```

`production_approved=true` 확인 뒤 작업자 세션에서 `start-count-production.cmd`를 엽니다. 보호된 기존 연결을 읽고 WJ 현재 계획이 같은 일자·호기·단일 승인 품번과 일치할 때만 저장할 수 있습니다. WJ에서 해당 PC의 갱신된 접속과 첫 시험 후 생산 이벤트 수신을 확인합니다. 승인 당시 설정은 해시로 고정됩니다.

## 3. 중단 또는 복귀

현장 화면을 정상 종료한 후 관리자 세션에서 승인만 보관 처리합니다.

```powershell
& $tool -Action Disable -Root $root -Reason $ownerReason
& $tool -Action Verify -Root $root
```

`production_approved=false`를 확인합니다. 시험·생산 계량 원장과 승인 이력은 별도 폴더에 남습니다. 기존 네이티브·업체 앱을 열 때는 기존 승인 및 장치 인계 순서를 적용합니다. 이 설치에서 라벨 발급 권한을 부여하지 않습니다.

## 4. 라벨 편집 · 관리자

이 패키지의 수정판 계량 앱에서는 인쇄 조절의 **라벨 관리**를 눌러 관리자 창을 엽니다. 기존 라벨 앱에서 아직 이 창을 사용할 수 없는 경우 검토용 설치에서 `start-label-admin.cmd`를 **관리자로 실행**합니다. 새 Win32 창에서 70/75 또는 85를 선택합니다. 필드 입력 또는 원시 ZPL 바디를 편집하고 미리 봅니다. DWS 반입 JSON은 선택 즉시 검증하여 대기 개정으로 저장합니다.

대기 개정을 연 뒤 작업창·기존 발급 앱을 닫고 시험용 라벨 한 장을 출력합니다. 단일 호환 iDPRT USB ZPL 프린터를 자동 확인합니다. 여러 대라면 관리자 소유 설정의 승인 장치 경로를 사용합니다. 시험 인쇄는 생산 원장 및 시리얼 발급과 분리하며, 재시도 전에 실물 출력 여부를 확인합니다. 실물 문구·배치·리딩 확인 뒤 사유를 입력하여 그 개정을 승인합니다. 새 설치에 실제 라벨용 `weigh.json`·해당품번·USB 프린터 준비가 완료되어야 승인할 수 있습니다. 기록 전용 설치에서는 합성 미리보기·시험 인쇄와 대기 개정 보관을 사용할 수 있습니다. 기존 개정을 시험 후 복구할 수 있습니다. 다음 검증된 계량·라벨 작업창이 새 승인 개정을 읽습니다.

원시 ZPL 편집은 한 칸의 필드만 받습니다. 프린터 용지·수량·설정 변경 명령은 허용하지 않습니다. 필수 동적 필드는 `{part_no}`, `{date_code}`, `{serial}`, `{barcode}`입니다. ASCII 문자로 입력하고 프린터와 실제 라벨을 대조합니다. 승인 이력은 설치별로 저장됩니다. 새 설치로 이관할 문서는 DWS로 반입하여 대기 상태에서 다시 검토합니다.

## 5. 합성 Windows 확인 순서

Windows 10 1909·22H2 및 PowerShell 5.1의 비운영 테스트 계정으로 분할 ZIP과 전체 ZIP을 각각 점검합니다. ZIP 변조·프로필 변조·관리자 권한 없는 승인·가짜 승인 파일의 차단, 049 Data 및 기존 원장 분리, 시험 중 인쇄·비전 0회, 정상 종료 후 승인 보관을 확인합니다. 실제 생산 이벤트 수신과 인쇄 검증은 현장 인수 기록에 별도로 적습니다.
