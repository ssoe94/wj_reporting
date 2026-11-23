# 지그 조립 검사 · 治具装配检测

Backcover V60의 작업자 화면, 설정 마법사, 카메라·신호등 어댑터와 판정 로직이다. 기존 현장판의 OpenCV 판정과 OK·NG·미완료 정의를 사용한다. 장비에 기존에 설치된 Windows x64 Python 3.12, Aravis USB3 런타임 및 장치 드라이버를 사용한다. Python 라이브러리 기준은 [requirements.txt](requirements.txt)와 같다.

```text
python -m field_replacement.jig.app_simple --data-dir <local-data>
```

작업자 화면은 루프백 `http://127.0.0.1:8725/`에서 실행된다. `<local-data>` 아래의 `stations/live`, `exposure.json`, `display.json`, 로그, 이력과 사진을 사용한다. 현장 프로파일과 업체 런타임은 각 장비에서 별도로 인계한다. 동봉 WAV는 기존 안내용 합성 음성과 비프음이다.

장치 없는 녹화 재생은 `--source recording <recording-folder> --station <reference-folder> --data-dir <replay-data>`로 실행한다. 별도 재생 폴더를 사용하고 기록된 원본 영상은 보존한다. 내장 시험은 합성 영상·가짜 장치 데이터를 사용한다.

## 고정 노출

셋업 첫 단계에서 빈 지그를 확인하고 노출·게인을 적용한다. 새 설정으로 읽힌 영상에서 제품과 기준 사진을 등록하면 당시 값이 스테이션 프로파일에 저장된다. 기존 프로파일은 기존 `exposure.json`의 값으로 시작한다. 자동 보정값은 이 파일에 덮어쓰지 않는다.

미세 보정이 필요할 때만 빈 지그 사진을 먼저 찍고 영역 지정에서 제품을 놓아도 같은 자리에 있는 지그 고정면을 그린다. 바닥과 반사 물체를 피한다. 빈 상태가 확인된 동안에만 셔터 시간은 그대로 유지하고 게인을 조정한다. 조명이 크게 바뀌면 경보를 표시한다. 신호등은 빈 대기 상태에서 빨강 점멸을 표시한다. 진행 중 부품의 OK·NG 신호는 기존 의미를 유지한다.

Windows에서 기존 승인된 Aravis DLL 폴더를 환경변수 `WJ_JIG_ARAVIS_BIN`으로 지정할 수 있다. `signal_light.json`은 선택한 데이터 루트에 둔다. 원본과 다른 폴더의 코드와 데이터 사본으로 시험한다. 미리보기 및 WAV 자체 점검은 `python -m field_replacement.jig.app_simple --selftest`로 실행하며 장치를 열지 않는다.
