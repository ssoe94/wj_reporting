# WJ 현장 설정 050 · Windows

바탕화면의 **WJ 현장 설정 / WJ 现场设置** 아이콘을 지정한 작업자 계정에서 엽니다. 한국어 또는 简体中文을 고를 수 있습니다.

## 이미 설치된 PC

- 상태에서 **저장 연결 확인 / 已识别保存的连接**을 확인합니다. 기존 `configure`·`owner-import` 파일은 같은 서버와 스테이션으로 확인해 그대로 읽습니다. 저장 연결은 로컬 포맷과 일치했다는 뜻입니다. 실제 heartbeat 승인은 **저장 연결로 시험 / 用已保存的连接测试**에서 확인합니다.
- 한 스테이션의 셸과 작업 모듈 토큰이 다르거나 저장 파일을 읽지 못할 때는 대상 PC의 연결을 대조합니다. 비전 동반 모니터는 자체 스테이션 연결로 표시됩니다.
- 활성화된 imm10은 **활성화 완료됨 / 启用已完成**과 상태 확인·되돌리기만 표시합니다. 기본 제공 Administrator가 사용하는 데스크톱에서도 Tk 창으로 열립니다. 되돌리기는 기존 보호 검사 통과 후 수동으로 승인된 원래 앱 바로가기를 엽니다. 브라우저와 원래 앱을 승격해 자동 실행하는 동작은 없습니다.
- 일반 설치는 검증된 비승격 Explorer에서 브라우저를 엽니다. Explorer가 승격돼 있으면 Tk 화면에서 상태 확인과 가능한 되돌리기를 진행합니다.

## 암호화와 복구

PC마다 Windows 에디션을 읽기 전용으로 확인합니다.

~~~powershell
Get-CimInstance Win32_OperatingSystem | Select-Object Caption,BuildNumber
~~~

Windows 10 Home은 EFS를 지원하지 않습니다. 기존 연결이 있으면 그대로 인식하고, EFS가 필요한 새 토큰 입력은 보류합니다. 새 EFS 저장은 같은 작업자 계정에서 암호화가 적용된 파일에서만 진행합니다. [Microsoft EFS 지원](https://support.microsoft.com/en-us/windows/security/encryption/how-to-encrypt-a-file-or-folder)

EFS는 원래 사용자의 파일 암호화 키에 의존합니다. 프로필 재생성·로컬 계정 암호 강제 재설정으로 키를 잃거나 다른 계정·SYSTEM으로 실행하면 파일을 읽지 못할 수 있습니다. 원래 작업자 계정에서 다시 확인하고 키를 복구할 수 없으면 오너가 **해당 스테이션 토큰만 재발급 → 작업자 PC에서 같은 ID로 안전하게 재입력 → 새 heartbeat 확인** 순서로 진행합니다. 신규 EFS 저장은 비활성 준비 경로의 마법사가 담당합니다. 이미 가동 중인 PC는 활성화를 반복하지 않고 담당자가 승인한 연결 복구 절차를 적용합니다. 원장·장치 설정은 보존하고, 비전이 별도 등록됐으면 그 ID를 독립적으로 확인합니다. [EFS 복구 키](https://learn.microsoft.com/en-us/troubleshoot/windows-server/certificates-and-public-key-infrastructure-pki/back-up-recovery-agent-efs-private-key) · [로컬 관리자 암호 재설정과 사용자 키](https://learn.microsoft.com/en-us/windows/win32/seccrypto/example-c-program-using-cryptprotectdata)

현재 이미 입력된 연결은 EFS로 자동 이관하지 않습니다. 나중에 Home 신규 연결을 지원하려면 승인된 모든 사용 앱이 버전이 있는 DPAPI 파일과 기존 ASCII 파일을 함께 읽을 수 있어야 합니다. 같은 운영자 계정이면 ACL + DPAPI `CurrentUser`를 우선 검증합니다. 여러 계정으로 가동해야 할 때 `LocalMachine`은 같은 PC에서 파일에 접근할 수 있는 사용자가 풀 수 있으므로 좁은 ACL과 별도 승인 아래에서만 검토합니다. [Microsoft DPAPI 범위](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata)

## Claude · 검증과 반입

64비트 Windows PowerShell 5.1 관리자 셸에서 승인 ZIP 또는 `parts`, 설치 스크립트, PC별 프로필의 SHA-256을 대조합니다. 설치기의 `PackageZip`·`PackageParts` 중 하나, 전체 `PackageSha256`, `ProfileJson`, `ProfileSha256`, 실제 작업자 `OperatorSid`를 지정합니다. imm11에만 `Imm11PrivateZip`·`Imm11PrivateSha256`이 필요합니다. 반입 파일에는 토큰을 넣지 않습니다.

먼저 `-VerifyOnly`로 승인 ZIP·내부 해시·Python 3.12 x64·Tcl·설정 구문을 확인합니다. 지그에 한해 `-VerifyOnly -PublishSmoke`는 작업자 콘솔용 합성 코드만 Program Files의 전용 폴더에 둡니다. 프로필·원장·바로가기를 갖지 않는 별도 콘솔 시험이며, 카메라·PLC·신호등과 045 포트를 열지 않습니다. 일반 설치는 지그의 첫 Windows 검증 결과를 확인한 뒤 진행합니다.

`-VerifyOnly`를 뺀 일반 설치는 `WJ Field Setup 050` 폴더와 지정 작업자 바탕화면의 아이콘을 만듭니다. 기존 아이콘이 있으면 보존하고 담당자가 확인합니다. 실제 마법사 실행은 설치한 동일한 활성 콘솔 사용자와 관리자 권한이 필요합니다. 합성 콘솔 시험은 그 사용자의 일반 권한으로 실행할 수 있습니다.
