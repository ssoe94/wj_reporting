# WJ Vision 0.3.3 · Windows 검증 시제품

검증된 기존 VPP를 설치된 Cognex VisionPro로 불러오는 한국어·중국어 WinForms 시험 앱이다. 영상, OK/NG 건수, 마지막 NG, 연결 또는 시험 상태를 표시한다. SLV 및 중앙 운영과 분리한 시험용이다. 프로젝트에는 PLC·TCP·MySQL에 결과를 보내는 코드가 없다. VPP 내부 스크립트·도구에 별도 연결이 없는지 원본 레시피 작성자와 확인하고, 시험 중에는 제어기 통신을 물리적으로 격리한다.

## 설치된 SDK로 빌드

Windows .NET Framework 4.8과 현장 라이선스가 지원하는 VisionPro, Hikrobot MVS SDK를 사용한다. VisionPro의 `Cognex.VisionPro.dll`, `Cognex.VisionPro.Core.dll`, `Cognex.VisionPro.CorePlus.dll`, `Cognex.VisionPro.ToolGroup.dll`과 MVS의 `MvCamCtrl.NET.dll`이 설치된 디렉터리를 각각 지정한다. 두 SDK의 비트 수와 출력 아키텍처가 같아야 한다. 인용된 SDK 인터페이스는 설치본에서 한 번 더 대조한다. [Cognex VPP API](https://docs.cognex.com/vpro_0x091500sr1/web/EN/help/html/M_Cognex_VisionPro_CogSerializer_LoadObjectFromFile.htm) · [Hikrobot SDK 안내](https://www.hikrobotics.com/en/machinevision/service/download/)

```powershell
.\build.ps1 -CognexDir $CognexDir -MvsDir $MvsDir -Architecture x64 -OutputDir $NewTrialOutput
```

성공 조건은 `WJ-Vision.exe`와 로컬 참조 경로만 담은 `sdk-paths.txt`의 생성이다. 컴파일러에 `/langversion:5`를 전달한다. SDK 어셈블리나 VPP를 복사하지 않는다. 모듈·라이선스·아키텍처·버전 바인딩 오류가 나오면 시험을 중단하고 설치된 SDK 및 활성 VPP를 확인한다.

## 단계별 확인

1. **오프라인 재생**. USB에서 같은 이름의 VPP가 여러 개 발견됐다. 활성 레시피의 VPP와 SHA-256, 입력 터미널 타입, 문자열 출력의 두 정확한 판정값을 현장 QuickBuild 또는 업체 명세에서 확인한다. 현재 시제품은 단독 `CogToolBlock`와 Mono8/RGB24 입력 및 문자열 판정을 지원한다. JobManager와 다른 타입은 추가 매핑이 필요하다. `trial.sample.ini`를 현장 로컬 시험 폴더에 복사해 그 값들을 입력한다. 원본 프레임의 카메라·시각을 실제 RecordData와 대조해 동일 조건의 OK와 NG를 모두 포함한 `image<TAB>expected` TSV를 작성한다. 렌더링 표시가 그려진 캡처의 사용은 피한다. `replayResult`는 새 절대경로 TSV다. `WJ-Vision.exe --replay <local-ini>`를 실행한다. 결과 TSV에는 원본 경로나 작업 식별자 없이 행 번호와 두 판정을 쓴다. `#complete<TAB>match`와 종료 코드 0을 함께 확인한다. 불일치·타입 차이·이미지 손상·한 판정만 존재·완료 푸터 누락 시 다음 단계로 가지 않는다.
2. **카메라 단독 시험**. WJ/VPP가 사용할 제어기 출력을 격리하고 SLV와 MVS 뷰어를 종료한다. 공급사 UI에서 확인한 한 대의 카메라 시리얼과 트리거 열거값을 설정한다. `WJ-Vision.exe --camera-trial <local-ini>`는 정확한 시리얼과 MVS 배타 접속을 확인한 뒤 최대 5분 동안 Mono8 프레임을 받는다. 설정 변경·SoftwareTrigger 명령 기능은 없다. 카메라의 픽셀 포맷을 임의 전환하지 않는다. 프레임 지연 10초, 불일치, MVS 오류와 다른 SLV가 다시 열린 경우에는 시험을 종료한다. 두 대는 각각 검증하고 실제 동시 취득과 최종 결과 집계는 업체/현장 명세에 맞춰 별도 검증한다. 진단 영상과 마지막 NG는 메모리에만 두며, 재생 결과 TSV는 별도 로컬 증거다. 원본 이미지 정리는 1단계 동반 앱의 보고 정책으로 확인한다.
3. **교대 판단**. 오프라인 판정·실연결 일치, 활성 두 카메라 대응·PLC/로봇 대상·요청/응답 프레임·타이밍·안전 상태 확인, 생산 담당자 승인까지 받아야 한다. 현재 시제품은 단계 2까지만 실행할 수 있다. PLC 결과 출력 계약을 확인하고 별도 구현·시험한 뒤 SLV 종료 → WJ Vision 순서로 교대한다.
4. **되돌리기**. 시험 앱을 닫아 캡처와 SDK 핸들이 해제됐는지 확인한다. 출력을 격리한 상태에서 승인된 기존 SLV와 원래 바로가기로 복귀한다. 설치된 원본 VPP, 설정과 기록을 그대로 사용한다. 승인된 제품으로 기본 검사·NG 흐름과 통신을 확인한 뒤에만 라인을 돌린다. 장치 해제 실패나 시험 앱의 응답 없음에는 핸들을 같이 소유한 채 SLV를 열지 않는다.
