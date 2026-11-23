# WJ 지그 검사 원격 패치

Windows x64 Python 3.12와 기존 승인 Aravis DLL을 재사용하는 소스 패키지다. 장치 드라이버·서비스·자동 시작 작업은 기존대로 유지한다. 처음에는 장치를 쓸 수 있는 유휴 시간에 원본 앱을 종료하고 작업한다. 운영 확인은 담당 작업자와 현장에서 수행한다.

## 준비

1. 작업자와 함께 원본 앱·작업·녹화를 정상 종료하고 기존 바로가기와 자동 시작 설정이 다시 실행되지 않는지 확인한다. 원본 앱과 그 폴더는 백업으로 남긴다.
2. 저장된 지그 설정과 작업 이력을 원본 밖의 별도 고정 드라이브 폴더에 일관된 사본으로 둔다. 카메라를 사용하는 원본에서 진행 중인 촬영이나 이력을 먼저 종료한다. 사본은 아래 `$DataDir`다. 기존 `stations`, `exposure.json`, `display.json`, `history.csv`, 판정 증빙 등 필요한 작업 데이터를 검증해 옮긴다. 기존 신호등 설정도 `$DataDir\signal_light.json`에 복사해 확인한다. `$DataDir`는 패치 전후 같은 경로다.
3. `$OriginalRoot`는 수정하지 않을 원본 최상위 폴더, `$InstallRoot`는 원본·데이터와 겹치지 않는 별도 폴더다. 예를 들어 `C:\WJ\JigStation`을 쓴다. 부모가 이미 있고 작업자가 읽을 수 있는 짧은 로컬 경로를 선택한다. 첫 설치 폴더는 새 폴더나 비어 있는 폴더다.
4. `$PythonExe`는 기존 승인 Python 3.12 x64 환경의 절대경로다. `$AravisBin`은 승인된 Aravis DLL 디렉터리다. 반입 폴더의 ZIP·스크립트를 승인본 `SHA256SUMS`와 대조한다. `$PackageZip`과 `$TrustedZipHash`에는 승인 ZIP과 SHA-256을 지정한다.

## 설치와 검증

반입 폴더에서 Windows PowerShell을 열고 실행한다.

```powershell
.\jig-deploy.ps1 -Action Install -InstallRoot $InstallRoot -PythonExe $PythonExe `
  -PackageZip $PackageZip -PackageSha256 $TrustedZipHash -AravisBin $AravisBin `
  -OriginalRoot $OriginalRoot -DataDir $DataDir

.\jig-deploy.ps1 -Action Verify -InstallRoot $InstallRoot -PythonExe $PythonExe
```

검증된 버전과 `Started=false`를 확인한다. 설치기는 현재 코드 포인터만 교체한다. 원본 폴더, 프로파일·노출·기존 이력, 장치는 열거나 변경하지 않는다. `JIG SELFTEST OK`는 코드·Python 확인이다. 경로나 SHA가 다르거나 앱이 동작 중이면 무시하고 진행하지 않는다.

0.4.3은 기존 가상환경의 `python.exe`로 버전 확인, 자체점검, 앱 기동을 수행할 때 상속된 `PYTHONHOME`과 `PYTHONPATH`를 제거한다. 0.4.2 설치가 자체점검에서 멈춘 경우 `jig-install.json`의 배치 경로와 활성·이전 버전을 먼저 읽어 확인한다. 배치가 명령과 일치하고 두 버전이 비어 있으면 같은 설치 루트와 검증된 데이터 사본에서 0.4.3 설치를 다시 실행할 수 있다.

오너만 해당 지그 스테이션 ID를 WJ에 등록하고 전용 연결 파일을 현장 PC에서 직접 반입한다. 새 연결 파일을 적용할 때만 아래를 실행한다.

```powershell
.\jig-deploy.ps1 -Action ImportConnection -InstallRoot $InstallRoot -PythonExe $PythonExe `
  -ConnectionFile $OwnerConnectionFile -ExpectedStation $OwnerStationId
```

오너가 새 패치의 카메라·신호등 시험 시작을 지시하면 다음을 실행한다. 작업자는 실제 결과·조명·신호를 대조하고, 정상 운전이 승인된 경우에만 시작 명령에 `-Production`을 더한다.

```powershell
.\jig-deploy.ps1 -Action Start -InstallRoot $InstallRoot -PythonExe $PythonExe
```

짧은 시험 중에는 기존 앱과 새 앱을 한 번에 하나씩 운용한다. 바닥·조명 조건을 바꿔 보면서 제품이 들어온 동안 노출 쓰기가 없는지 확인한다. 유효 결과와 지그 카메라·신호등 상태를 기존 흐름과 대조한다. 연결을 가져온 경우 WJ의 해당 ID에서 새 수신 시각과 집계 표시를 확인한다.

## 되돌리기

별도 PowerShell에서 정상 종료를 요청한 뒤 기존 시작 콘솔이 끝나는 것을 확인한다.

```powershell
.\jig-deploy.ps1 -Action Stop -InstallRoot $InstallRoot -PythonExe $PythonExe
.\jig-deploy.ps1 -Action Rollback -InstallRoot $InstallRoot -PythonExe $PythonExe
.\jig-deploy.ps1 -Action Verify -InstallRoot $InstallRoot -PythonExe $PythonExe
```

새 앱이 동작 중이거나 장치가 해제되지 않으면 작업을 멈춘다. 업데이트 뒤 첫 롤백은 검증된 직전 코드 한 버전을 선택한다. 최초 설치의 롤백은 활성 버전을 끈다. 어떤 경우에도 원본과 작업 데이터 사본을 지우거나 원본을 시작하지 않는다. 원본으로 복귀하기 전 오너와 이어갈 데이터 위치를 대조한다. 새 시험 중 생성한 결과와 설정을 별도로 보존한다.

## DWService 분할

배포 폴더의 `parts\`에는 ZIP을 최대 8MiB 단위로 자른 파일과 `parts.json`이 들어 있다. ZIP이 이미 작으면 ZIP을 직접 보낸다. 조각 반입은 `parts.json`, 모든 `jig-part-*.bin`, 검증한 스크립트를 보내고 실제 ZIP 표준 SHA-256을 별도 승인경로로 대조한 뒤 신규 출력 경로에 조립한다.

```powershell
& $PythonExe -B -I .\jig-transfer.py assemble --manifest $PartsManifest `
  --output $NewZipPath --sha256 $TrustedZipHash
```

패키지를 다시 나눌 필요가 있을 때는 `split --package $PackageZip --out-dir $NewPartsDir`를 사용한다. 조각 하나라도 누락되거나 변조되면 조립을 멈추고 대상 ZIP을 게시하지 않는다.
