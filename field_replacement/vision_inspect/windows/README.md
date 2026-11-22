# 현장 정상 원본 수집

Claude가 대상 PC에서 Windows PowerShell 5.1로 실행한다. 수집기는 업체 설정과 이미지 폴더를 읽는다. 평소 실행은 이미지 본문을 열지 않고 파일명·수정 시각·크기만 조사한다. 업체 앱, 카메라, PLC 설정을 변경하지 않는다.

## 1. 목록 조사

작업자가 사용하는 업체 실행 파일의 작업 폴더에서 config.ini를 확인한다. config.ini 원문이나 경로 값은 전달하지 않는다. 아래 변수의 값은 현장 PC 안에서만 지정한다. 목록 출력 부모 폴더는 PicPath 바깥에 미리 준비한다.

    $config = '<현장 PC에서 확인한 config.ini의 전체 경로>'
    $stage = '<별도로 준비한 로컬 수집 폴더의 전체 경로>'
    $inventory = Join-Path $stage 'vision-inventory.json'
    $from = '2026-01-02'
    $through = '2026-01-02'
    .\collect-vision-images.ps1 -ConfigPath $config -InventoryPath $inventory -FromDate $from -ThroughDate $through -Verdict OK -MaxFiles 20 -MaxBytes 128MB

위 날짜는 예시다. 제품과 작업 교대를 확인한 현지 날짜를 쓰며 양 끝 날짜를 포함한다. 기본 선택은 OK 원본이고 집계는 같은 범위의 OK·NG 원본과 캡처를 모두 구분한다. 카메라별 복사 대상을 따로 검토하려면 서로 다른 목록 파일에 -Camera Cam1과 -Camera Cam2를 넣는다. 화면 캡처가 비교에 필요한 경우에만 -IncludeScreenshots를 넣는다. 용량 한도는 파일별로 적용되므로 BMP와 스크린샷이 항상 쌍으로 선택되는지 목록의 시각·카운터를 보고 확인한다.

목록을 현장에서 검토한다.

    $review = Get-Content -LiteralPath $inventory -Raw -Encoding UTF8 | ConvertFrom-Json
    $review.Summary
    $review.DeclaredFlags
    $review.Counts | Format-Table Camera,Verdict,Kind,Files,Stable,Bytes
    $review.Counts | Format-Table Camera,Verdict,Kind,EarliestCaptureLocal,LatestCaptureLocal
    $review.Selected | Format-Table Camera,Verdict,Kind,CaptureLocal,Counter,Bytes,RelativePath

- Summary의 EnumerationComplete가 True인지 확인한다. 읽기 실패나 25,000개 검색 상한에 도달하면 날짜를 좁혀 새 목록을 만든다. 날짜별 폴더가 없는 큰 구형 구조에서 반복해 상한에 도달하면 일부만 조사됐다고 보고한다.
- ._ 파일과 재분석 지점은 제외된다. 기존 두 구조의 카메라·판정·이미지 형식과 실제 확인한 시각/카운터 파일명만 집계한다. UnknownImages가 남거나 새 저장 구조가 보이면 경로와 파일명을 현장에서 확인하고 집계를 전체 수량으로 해석하지 않는다.
- JSON은 경로 키 이름의 존재 여부에 따른 처리 결과, 허용된 저장 플래그, 제한된 상대 파일명, 크기, 시각 및 검토한 선택 행만 담는다. 비밀번호·네트워크 설정·절대 경로·원본 바이트는 목록에서 제외된다.

## 2. OK 원본 판정 기준

- Counts에서 카메라별 Verdict=OK, Kind=original에 Files가 있으면 인식한 형식의 OK BMP가 실제로 있다. 계속 저장되는지 확인하려면 실제로 정상 검사한 시간대를 걸쳐 두 번 조사하고 최신 파일명의 시각과 OK 판정 로그를 비교한다. 양쪽 카메라를 각각 확인한다.
- OK 스크린샷만 있거나 설정 플래그만 켜져 있으면 원본 저장을 확인한 상태가 아니다. PicDataSave_chk, PicOriSave_chk, PicSave_chk, PicOKSave_chk는 선언값으로만 본다. 검사 경로와 제품에 따라 사용하는 플래그가 다를 수 있다.
- 조사 완료 상태에서 OK 원본이 0이라도 그 날짜의 생산 확인, 원본 보관 만료 및 경로 전환을 대조한다. 최신 정상 생산 구간에서도 새 BMP가 생기지 않을 때 해당 구간의 정상 원본 미저장으로 기록한다. USB 반출본에서 OK 원본이 0인 사실만으로 현장 저장 중단을 단정하지 않는다.

## 3. 승인된 선택만 복사

목록의 계획된 파일과 바이트를 검토한 다음, 1단계 출력의 InventorySha256을 사용한다. CopyDirectory의 부모는 미리 존재해야 하며 출력 디렉터리 자체는 새 이름을 쓴다.

    $sha = '<목록 조사 단계가 출력한 SHA-256>'
    $output = Join-Path $stage 'vision-ok-copy'
    .\collect-vision-images.ps1 -ConfigPath $config -InventoryPath $inventory -Copy -InventorySha256 $sha -CopyDirectory $output

최대 7일, 작업당 최대 200개·1 GiB가 상한이다. 기본 복사 한도는 40개·256 MiB이고, 기본 120초 이상 지난 비어 있지 않은 파일만 후보로 잡는다. 날짜·카메라·판정·형식·수량·바이트 한도는 검토한 목록에 고정된다. 선택 범위를 바꿀 때에는 새 목록을 만든다. 복사는 한 파일씩 진행하며 작업 시간대에 맞춰 작은 한도를 사용한다.

대상 드라이브의 복사 예정 용량과 512 MiB 여유를 검사한다. 해시, 수정 시각, 크기, 접근 가능 여부가 바뀌었거나 원본 영역을 대상으로 선택하면 중단한다. 복사 성공 후 copy-receipt.json의 Complete, 파일 수와 바이트, SHA256SUMS를 확인한다. 중간에 실패하면 성공 영수증이 없다. 실패한 디렉터리는 전송하지 않고 다음 조사에 새 이름을 사용한다.

권한이 있는 방법으로 성공한 수집물만 Mac의 notes/work-028/field-ok/ 아래로 가져간다. Mac의 수집물 폴더에서 검증한 뒤 품질팀 확인용 샘플을 사용한다.

    shasum -a 256 -c SHA256SUMS

## OK 원본이 저장되지 않을 때 오너 선택

| 선택 | 수집 방식 | 작업 PC 부담과 제약 |
| --- | --- | --- |
| 업체 앱 저장 사용 | 오너가 선택한 시간대와 제품에서만 업체 앱의 OK 원본 저장을 켜며 작업 전에 해당 제품의 실제 설정과 되돌릴 값을 확인한다. | 2448×2048 8비트 원본은 픽셀 데이터만 약 4.78 MiB다. 1,000장에 약 4.67 GiB가 추가된다. 두 카메라에서 1,000장씩이면 약 9.34 GiB다. BMP 부가 데이터와 스크린샷 비용은 별도다. 업체 앱의 동기 이미지 쓰기에 따라 검사 지연과 핸들·메모리 부담이 늘 수 있다. 짧은 시험에서 디스크, 검사 시간, CPU와 오류를 함께 측정한다. |
| 정상 샘플을 별도 확보 | 동반 모니터는 캡처 없이 이미 저장된 원본만 찾는다. 정상 원본이 없으면 품질팀의 기존 동일 작업 조건 원본을 확인하거나, 별도 승인한 유휴 시간에 기존 운용 절차로 작은 정상 표본을 얻는다. | 연속 저장이 없어 작업 중 추가 카메라·PLC·디스크 부담이 없다. 기존 캡처가 스크린샷뿐이면 정상 원본 평가에 쓸 수 없다. 오프라인 자료의 카메라·렌즈·조명·치공구 조건을 맞추고 품질팀의 양품 확인을 받는다. |

둘 중 선택하거나 업체 설정을 바꾸는 일은 현장 오너 결정이다. 이 스크립트에는 설정 변경, 현장 앱 시작·중지, 네트워크 전송, 파일 삭제·이동 기능이 없다.

## 사전 확인

이 디렉터리의 SHA256SUMS와 스크립트 해시를 대조한다.

    Get-FileHash -Algorithm SHA256 -LiteralPath .\collect-vision-images.ps1
    Get-FileHash -Algorithm SHA256 -LiteralPath .\test-collect-vision-images.ps1

Windows에서 별도로 실행할 수 있는 합성 검증은 다음과 같다. TEMP에 만든 작은 테스트 파일만 사용하며, 파일을 삭제하지 않는다. Junction 검사는 테스트 볼륨에서 만들 수 있는 경우에 실행된다.

    powershell.exe -NoProfile -File .\test-collect-vision-images.ps1

기대 결과는 VISION COLLECTION SYNTHETIC SMOKE OK다. Mac에서는 스크립트와 체크섬의 정적 검토만 수행했다. Windows 실행 결과는 Claude가 확인한다.
