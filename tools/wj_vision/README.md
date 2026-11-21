# WJ Vision 0.3.4 · Windows 검증 시제품

한국어·중국어 WinForms 시험 앱이다. 설치된 Cognex VisionPro로 활성 검사 VPP의 검증 복사본을 불러온다. USB Debug0512 후보에서 확인한 한 카메라의 자동 검사와 공통 NG 출력이 시제품 범위다. 초기 출력 모드는 `off`다. PLC 그림자 대조는 파일로만 저장한다.

## Windows 빌드와 무장치 점검

Windows .NET Framework 4.8과 정식 VisionPro 및 Hikrobot SDK가 설치된 PC에서 실행한다. `CognexDir`은 Cognex.VisionPro·Core·CorePlus·ToolGroup 어셈블리가 설치된 디렉터리다. `MvsDir`은 `MvCamCtrl.NET.dll`이 설치된 디렉터리다. 두 SDK의 비트 수와 출력 아키텍처가 같아야 한다. 스크립트는 `csc.exe /langversion:5`를 쓴다. 별도 업체 DLL이나 VPP를 패키징하지 않는다.

```powershell
.\build.ps1 -CognexDir $CognexDir -MvsDir $MvsDir -Architecture x64 -OutputDir $NewTrialOutput
$WjVision = Join-Path $NewTrialOutput 'WJ-Vision.exe'
$check = Start-Process -FilePath $WjVision -ArgumentList '--protocol-selftest' -Wait -PassThru
$check.ExitCode
```

예상 산출물은 `WJ-Vision.exe`, 로컬 SDK 참조 경로를 담은 `sdk-paths.txt`, 프로토콜 점검 종료 코드 0이다. 점검은 장치 없이 입력 에지와 모의 출력 순서를 확인한다. 컴파일·SDK 버전·아키텍처·라이선스·자체 점검에서 불일치가 있으면 장치 시험을 중단한다.

## 1. 현장 읽기 전용 확인

기존 SLV를 유지하고 실제 바로가기 대상, 실행 중인 프로세스, EXE와 자체 DLL의 SHA-256을 대조한다. Debug0512와 다르면 별도 계약 확인이 필요하다. 활성 레시피와 카메라 번호·시리얼을 확인한다. 자동 분기의 `CamSelect`, 레시피의 `T0 / TCDelayed1`, 첫 카메라의 `HoleCheck` 키를 로컬에서 확인하고 비밀값은 이 PC에 둔다.

기존 장치 관리 화면과 운영 로그에서 카메라 모드, 입력과 출력선, 정지 전후 `RecordData`를 읽는다. TCP 연결은 필요하면 Windows의 `Get-NetTCPConnection`으로 대상 프로세스만 조회한다. 새 캡처 도구 설치와 시험 프레임 전송은 현장 읽기 단계에서 제외한다. 실행본·레시피·배선이 확인되지 않으면 다음 단계로 진행하지 않는다.

## 2. 저장 영상 재생 일치

제어기 출력 경로가 물리적으로 분리된 시험 환경에서 VPP 내부 작업과 스크립트의 연결·부작용을 검사 담당자와 확인한다. `trial.sample.ini`를 로컬 시험 설정으로 복사한다. 검사 VPP의 절대 경로와 SHA-256, 카메라 번호, Mono8 또는 RGB24, 카메라 1의 `holeCheck`, 현장에서 확인한 통과 문자열 `okValue`를 기록한다. 검사 ToolBlock의 `CalibImage`와 문자열 `OUTdata`가 맞아야 한다. 교정용 VPP와 그룹 형태의 구성은 별도로 확인한다.

원본 영상의 동일 카메라·시각·작업 기록을 짝지어 `image<TAB>expected` TSV를 만든다. 기대값은 RecordData의 OK 또는 NG다. 카메라별 OK와 NG를 포함한다. 구경·편차를 구분할 현장 자료가 있으면 사례를 따로 준비하고 비교 판정은 공통 NG로 둔다. `replayResult`는 새 절대경로 TSV다.

```powershell
& $WjVision --replay $TrialIni
```

완료 TSV의 `#complete<TAB>match`와 종료 코드 0을 확인한다. 용도나 카메라가 엇갈린 영상, VPP 해시, 입력 종류, 미확인 통과 문자열, 검사 오류 또는 판정 불일치에는 시험을 중단한다.

## 3. PLC 그림자 대조

같은 재생 자료에 `plcMode=shadow`, `verifiedNgPulseMs`와 새 로컬 `shadowResult` TSV를 설정한다. 결과에는 행 번호, 카메라, 판정, 선 선택, 반전, 유지 ms, 복귀가 나온다. 실제 카메라와 TCP를 열지 않는다. NG는 해당 카메라의 출력선에 한 차례 반전·복귀하고 일반 자동 OK는 출력이 없다.

동일 실행본의 기존 통신 진단·제어기 I/O 이력 또는 현장에 이미 있는 수동 관찰 수단으로 같은 카메라·작업의 입력 상승, 결과, 출력선, 반전·복귀 순서와 지속 시간을 비교한다. 자동 Hikrobot 분기의 기준은 카메라 SDK 또는 물리 I/O 관측이다. 일반 RecordData의 송신 문구만으로 실제 수신·파형·프레임 바이트를 판정하지 않는다. 별도 TCP 분기는 해당 장비 모드에서 확보한 기존 14바이트 메시지와 비교할 수 있다. Python 시뮬레이터는 합성값으로 그 구조와 장애 응답을 점검한다. 기준이 없거나 하나라도 일치하지 않으면 출력 시험을 보류한다.

```powershell
python -B -m unittest discover -s . -p test_plc_simulator.py
```

## 4. 한 카메라 시험과 교대 검토

1. `plcMode=off`에서 기존 SLV와 카메라 뷰어를 정상 종료하고 `--camera-trial`을 먼저 한다. 설치된 카메라 시리얼과 트리거 모드를 확인하고 Mono8 입력·누락·해제를 시험한다.
2. 오너 및 현장 담당자가 승인한 **격리 시험**에서만 `plcMode=gpio-live`와 `--plc-trial`을 함께 쓴다. SLV와 백업 실행본·뷰어 종료, 동반 앱 자동 재실행 꺼짐, SDK 배타 접근, 실제 배선과 유휴 극성을 확인한다. 확인한 LineMode/LineSource를 `verifiedLineMode`/`verifiedLineSource`에 기록한다. 앱은 연속 취득과 낮음 이후의 입력 상승을 확인한다. 큐와 전이 프레임을 버리지만 실제 제품과 프레임의 짝은 승인된 물리 샘플로 확인해야 한다.
3. OK 무출력과 NG 반전·복귀를 한 카메라씩 확인한다. 입력·프레임·출력 오류 또는 소유권 변경에는 시험을 중단한다. 불명확한 출력은 자동 재전송하지 않는다. 복귀를 읽을 수 없으면 설비를 유휴 상태로 유지하고 물리 I/O를 확인한다.
4. 실제 생산 교대에는 활성 VPP 일치, 두 카메라의 타이밍과 대상 매핑, 장비 쪽 수신·정지 상태, 오너 승인과 별도 생산 적합 판정이 필요하다. 이 소스는 한 카메라 최대 5분의 시험을 제공한다.

## 5. 되돌리기

WJ Vision을 정상 종료하고 카메라와 결과선 해제를 확인한다. 기존 바로가기로 SLV를 시작해 원래 VPP·설정·기록을 사용한다. 승인된 샘플과 신호 순서를 대조한 뒤 라인을 재개한다. 출력 유휴 상태나 핸들 해제가 불명확하면 원본 앱을 다시 띄우기 전에 현장 담당자가 장비 상태를 확인한다.

[VisionPro VPP API](https://docs.cognex.com/vpro_0x091500sr1/web/EN/help/html/M_Cognex_VisionPro_CogSerializer_LoadObjectFromFile.htm) · [Hikrobot SDK](https://www.hikrobotics.com/en/machinevision/service/download/) · [Modbus 0x0F 규격](https://www.modbus.org/docs/Modbus_Application_Protocol_V1_1b3.pdf)
