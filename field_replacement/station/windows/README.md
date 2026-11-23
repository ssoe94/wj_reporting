# WJ 생산 검사 스테이션 0.4.1 · 설치와 이전

Windows 10 x64에서 기존 현장 앱을 모듈별 프로세스로 실행하는 로컬 설치본이다. 카메라 직접 운전과 PLC 출력은 비활성이다. 본 설치본의 ZIP과 스크립트 해시는 `SHA256SUMS`에서 대조한다. 0.3.4/0.3.2b 설치와 운영 원본은 별도 경로에 보관한다.

셸·비전 등록 화면에는 Chromium 109 이상의 Microsoft Edge 또는 Google Chrome이 필요하다. Windows 기본 브라우저 설정과 관계없이 앱 전용 프로필로 연다. 두 브라우저가 없으면 Edge·Chrome용 로컬 주소를 안내한다. 계량·바코드·비전 동반 모니터의 Tk 창은 브라우저 없이 실행된다. `verify.ps1`의 `browser`에서 이름·경로·버전을 확인한다.

| 현장 | 설치 범위와 구성 |
| --- | --- |
| imm10 · 65인치 | 비전 + 바코드(`vision_barcode`) |
| 단일 카메라 계량 현장 | 비전 + 계량·인쇄·리딩(`vision_weigh`), 읽기 전용 동반 모니터 |
| 55인치 조립 라인 | 65인치와 같은 비전 + 바코드(`vision_barcode`). 실제 라인과 카메라 측은 현장에서 확인한다. |
| 세 번째 PC | 지그 조립 검사 시스템이다. 오너가 연결 후 안내할 때까지 설치 대상에서 제외한다. |

55인치 2 POLE STAND는 모델 코드 `55`를 사용한다. 55G7C7의 모델 코드는 `G7C7`이다. WJ 모델명 `55G7`과 `55C7`의 기본 별칭은 `G7C7`이며, 등록자가 제안된 모델 코드를 확인한다.

구조가 비슷한 부품은 등록 첫 단계에서 **비슷한 기존 레시피에서 시작**을 고른다. 55인치 2 POLE STAND를 등록할 때 65인치 레시피의 부착품 목록과 검사 구성에서 시작할 수 있다. 새 기준 사진에서 브래킷 길이에 맞춰 나온 위치를 확인하거나 다시 그린다. 대상 모델에서 샘플을 새로 촬영한 뒤 기존 합격 기준으로 블라인드 검증을 진행한다.

## 1. 이전 준비

1. 기존 앱의 판정과 인쇄·재리딩 대기가 끝났는지 확인한다. 인쇄 예약·시리얼·스캔이 남아 있으면 기존 앱에서 먼저 처리한다. 작업을 기록하고 해당 PC에서 서로 다른 버전을 동시에 실행하지 않는다.
2. 기존 설치의 `verify.ps1` 계열과 그 설치의 신뢰할 해시를 확인한다. 원본 업체 프로그램과 현장 대체판을 각각 보존한다. 중지한 상태에서 기존 설치 설정, 원장, 데이터베이스 및 필요한 SQLite 사이드카를 승인된 별도 로컬 저장소로 일관되게 백업한다. 계량의 시리얼 발급 원장·기존 DB 경로·인쇄 규칙은 변경하지 않는다.
3. 기존 `data` 경로를 표로 기록한다. 0.3.4 바코드는 그 설치의 `data`, 비전 레시피는 `data\vision-universal`, 동반 모니터는 `data\vision`, 0.3.2b 계량은 그 설치의 `data`다. 작업자가 기존 앱에서 사용하던 권한으로 계속 열 수 있어야 한다. `BarcodeData`를 넘기면 설치 도구는 이 경로 아래 이미 있는 비전 레시피를 그대로 연결한다. 바코드와 별도로 이전할 때는 기존 비전 레시피 위치를 `VisionData`로 명시한다. 필드 설치는 이 데이터의 이름을 바꾸거나 토큰·DB를 복사하지 않고, 절대 경로를 새 코드 모듈에 연결한다. 원래 앱의 중지·활성화 상태가 그대로 필요하다. 새 PC에서 바코드나 계량의 원본 인계 경로가 아직 없으면 승인된 각 앱의 설치·장치 인계 절차를 먼저 완료한다.

## 2. 설치 · 安装

확인한 ZIP과 스크립트를 PC의 로컬 고정 드라이브에 두고 관리자 PowerShell을 연다. `InstallRoot`는 기존 설치와 다른 짧은 경로여야 하고 부모 폴더는 기존 고정 드라이브 폴더다. `OperatorSid`는 기존 현장 로그인 사용자의 SID다. `PackageSha256`에는 승인받은 외부 SHA-256을 넣는다.

```powershell
.\install.ps1 -InstallRoot $NewRoot -PackageZip $VerifiedZip -PackageSha256 $TrustedSha256 `
  -OperatorSid $OperatorSid -Preset vision_barcode -BarcodeData $ExistingBarcodeData
.\verify.ps1 -InstallRoot $NewRoot -SelfTest
```

| 프리셋 인수 | 기본 설치 코드 | 추가 입력 |
| --- | --- | --- |
| `barcode` | 바코드 | `BarcodeData` |
| `vision` | 비전 | `VisionData`를 생략하면 새 로컬 데이터 폴더를 사용한다. 동반 모니터가 필요하면 `-Modules vision,companion`과 `CompanionData` |
| `vision_barcode` | 비전·바코드 | `BarcodeData`, 필요 시 동반 모니터와 해당 데이터 |
| `weigh` | 계량·인쇄·재리딩 | `WeighData` |
| `vision_weigh` | 비전·계량·인쇄·재리딩 | `WeighData`, 단일 카메라 동반 모니터는 아래 예시 |
| `custom` | `-Modules`에 열거한 모듈 | 각 모듈의 기존 데이터 |

단일 카메라용 패키지는 바코드 운영 모듈을 제외한다. 기존 계량 데이터와 업체 실행 파일·로그를 그대로 사용한다. 아래 경로와 스테이션 ID는 현장 확인 값으로 지정한다.

```powershell
.\install.ps1 -InstallRoot $NewRoot -PackageZip $VerifiedZip -PackageSha256 $TrustedSha256 `
  -OperatorSid $OperatorSid -Preset vision_weigh -Modules vision,weigh,companion `
  -WeighData $ExistingWeighData -CompanionStationId $VisionStationId `
  -CompanionLegacyExe $VendorExe -CompanionRecordDirectory $VendorRecordData
.\verify.ps1 -InstallRoot $NewRoot -SelfTest
```

설치기는 단일 카메라 동반 모니터 데이터를 `station-data\companion\vision`에 준비한다. 필요하면 검증된 `Pic` 폴더를 `-CompanionImageDirectory`로 전달한다. 업체 설정, 재시작, 로그와 사진 보존 동작은 설치기가 바꾸지 않는다. 오너는 동반 모니터에 별도 연결을 직접 입력한다. 비전 상태줄은 촬영 대비 NG 송신과 처리 시간을 표시한다. 레시피는 새 사진과 블라인드 검증 후 승인하며, 비전 상태는 라벨 발급 조건에 들어가지 않는다.

모듈 릴리스와 경로 표는 관리자 소유다. `station-data`만 현장 사용자에게 수정 권한을 준다. `start-station.cmd`는 자동 시작을 등록하지 않는다. 현장 사용자는 설치 확인 후 이 파일로 로컬 셸을 연다. 현장 연결 시험에서 스캐너 COM, 저울, 카메라 시리얼, 프린터를 확인한 뒤 기존 장치 제어 규칙대로 진행한다.

계량 전용 PC에서 기존 작업창과 작은 상태창을 함께 사용하려면 셸을 한 번만 실행한다. 준비된 셸 대신 아래 명령으로 상태창을 열 수 있다. 설정 화면이 필요할 때 같은 셸의 주소 `http://127.0.0.1:8767/`를 브라우저에서 연다.

```powershell
& (Join-Path $NewRoot 'releases\\shell\\0.4.1\\python\\python.exe') -I -B -m field_replacement.station serve `
    --data-dir (Join-Path $NewRoot 'station-data') --module-map (Join-Path $NewRoot 'module-map.json') --sidecar --no-browser
```

제품 이름·설비·프리셋·기본 언어는 WJ에서 스테이션을 관리하는 오너가 정한다. 설치 시 선택은 PC에 어떤 코드 모듈을 둘지 정하기 위한 것이다. 중앙 설정이 배포되기 전 승인된 로컬 대체 설정이 필요할 때만 오너가 설치 명령에 `-StationId $StationId -Language $Language`를 넣는다. WJ 등록 자료는 오너만 취급한다. 설치 도구는 계정이나 토큰을 읽거나 발급하지 않고 WJ 설정을 변경하지 않는다.

오너가 셸을 닫은 상태에서 이미 승인된 WJ 연결 JSON을 제조 PC의 로컬 보호 경로에서 가져온다. 다음 명령은 값 대신 파일 경로를 전달하고 기존 현장 에이전트의 가져오기 코드를 사용한다. 오너는 가져온 뒤 등록 원본을 승인된 보호 저장소에 보관한다.

```powershell
$ShellPython = Join-Path $NewRoot 'releases\shell\0.4.1\python\python.exe'
$StationData = Join-Path $NewRoot 'station-data'
& $ShellPython -I -B -c 'import sys; from field_agent.config import configure; configure(sys.argv[1], sys.argv[2])' $StationData $OwnerConnectionFile
```

## 3. 모듈 업데이트·되돌리기 · 模块更新和回退

업데이트 대상 앱의 작업을 마친 뒤 셸의 모듈 중지 메뉴로 대상만 종료한다. 같은 모듈 데이터에 쓰는 기존 앱도 닫는다. 설치 도구는 새 모듈을 별도 폴더에 검증해 놓고 경로 표 한 건을 교체한다. 경로 표를 다시 읽으려면 `start-station.cmd`로 실행한 셸만 닫았다가 열고 대상 모듈을 시작한다. 다른 모듈은 기존 프로세스를 계속 쓰며, 새 셸이 프로세스 ID와 생성 시각을 대조해 인계한다. 이어 대상 모듈이 새 버전을 참조하는지 확인한다.

```powershell
.\install.ps1 -InstallRoot $NewRoot -PackageZip $NextZip -PackageSha256 $NextSha256 -Module vision
.\verify.ps1 -InstallRoot $NewRoot
.\rollback.ps1 -InstallRoot $NewRoot -Module vision
```

모듈 되돌리기는 이미 설치한 모듈의 이전 검증된 코드만 대상으로 하며 기존 데이터를 계속 참조한다. 첫 통합 설치에서 원래 0.3.4/0.3.2b로 복귀할 때는 새 셸과 새 모듈을 모두 정상 종료한 뒤 모듈 인수 없이 `rollback.ps1`을 실행한다. 셸 바로가기를 보존 폴더로 옮긴다. 원래 현장 앱을 원래 승인된 직전 방법으로 연다. 진행 중 부품, 다음 발급 시리얼, 새 인쇄 대기와 큐를 먼저 대조한다.

본 패키지 ZIP의 해시·내용·선택 규칙은 로컬에서 검증한다. Windows 설치 및 실제 스테이션에서의 장치 확인은 별도 현장 절차다.
