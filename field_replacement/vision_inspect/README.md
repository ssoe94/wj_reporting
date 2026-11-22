# WJ 자체 부착 검사 · 오프라인 시제품

댐퍼 두 개와 라벨의 부착을 확인한다. 카메라별로 보이는 항목만 프로필에서 지정한다. 제품 전체 판정은 두 카메라의 실제 역할과 작업 짝이 확인되어야 한다. 라벨 글자·치수·표면 불량은 이번 범위에 포함하지 않는다. 업체 VPP, 화면 표시, 모델 파일에 의존하는 런타임은 없다.

## 기준과 실행

지정된 Python 3.12 환경의 OpenCV와 NumPy를 사용한다. 로컬 기준과 검사 영역을 확인한 뒤 JSON 프로필을 만든다. USB 원본과 화면/CSV·파생물은 회사 내부 데이터로 유지하고, 현장 028 작업에서 생성하는 실제 데이터는 notes/work-028 아래에만 둔다. 소스 시험에는 합성 이미지가 들어간다.

- JSON의 schema는 1, camera는 Cam1 또는 Cam2다. working_width는 원래 화면 비율을 유지한 처리 폭이다. 2448×2048 카메라의 첫 성능 후보는 1224×1024다.
- alignment.anchors는 달라지지 않는 부품 특징 상자 두 개 이상이다. 원본에서 x, y, width, height의 비율을 넣는다. 가려지거나 빠질 수 있는 댐퍼·라벨은 정합 기준으로 사용하지 않는다. search_px, min_score, max_rotation_deg, max_shift_px, max_scale_error, max_residual_px, min_scene_std는 검증한 범위를 둔다. 픽셀은 처리 해상도 기준이다.
- items의 키는 damper_1, damper_2, label이다. 각 항목에 정규화 box, search_px, present_score, missing_score, placement_px를 지정한다. 기준은 면 일부만 자르기보다 외곽과 약간의 주변 배경까지 넣는다. `tests/fixtures.py`는 합성 JSON 예와 모양을 만든다. 실제 좌표·기준·허용치는 현장 데이터에서 검토한다.

```text
python -B -m field_replacement.vision_inspect.prepare --config CAMERA-CONFIG.json --reference REVIEWED-FRAME.bmp --item-image label=REVIEWED-LABEL-PRESENT.bmp --output NEW-LOCAL-PROFILE-DIR
python -B -m field_replacement.vision_inspect.evaluate --manifest SAMPLES.csv --profile Cam1=PROFILE-1.json --profile Cam2=PROFILE-2.json --human REVIEWED-LABELS.csv --output LOCAL-RESULTS-DIR
python -B -m field_replacement.vision_inspect.benchmark --working-width 1224 --iterations 240
```

전체 양품을 구하지 못했을 때도 구조적 위치 기준과 항목별 양품 기준을 별도 파일로 만들 수 있다. 정상으로 확인한 항목의 원본을 `--item-image`로 입력하면, 위치 보정 후 기준 PNG로 저장한다. 항목 기준이 없는 경우 구조적 기준 이미지 안의 해당 항목을 쓰므로 그 이미지에서 해당 항목의 정상 부착을 확인해야 한다. `review_crops()`는 확인이 필요한 ROI를 복사해 검토 세트에 넣을 수 있도록 반환한다. 자동 저장·업로드는 없다.

평가는 manifest 대신 `--root`로 BMP 폴더를 읽을 수 있다. CSV의 업체 전체 판정과 사람의 항목별 판정은 각각 비교한다. 카메라 프로필의 항목 범위를 명시하고, 사람 판정이 채워지지 않은 행은 비교 분모에서 뺀다. 결과 파일은 summary.json, results.csv, item-results.csv, mismatches.csv다. 처리 시간은 이미지 디코딩과 보고서 저장을 제외한다. 대표 전체 양품 원본이 없으면 과검률을 계산하지 않는다.

## 판정 방식

고정 구조 특징에서 정규화 템플릿의 최고 위치들을 찾고, 일관된 이동·회전·크기를 한 번 추정한다. 특징의 점수가 낮거나 변환이 설정 범위를 벗어나면 판단 불가다. 보정된 영상의 각 ROI에서 부착 기준과 비슷한 외관과 최적 위치를 확인한다. 기준 외관이 허용 위치에 있으면 부착, 허용 범위를 벗어나면 위치 이탈이다. 점수가 낮으면 외관 미검출, 두 임계값 사이면 판단 불가다. 항목 중 하나라도 부착 확인이 되지 않으면 카메라 판정은 NG이며 판단 불가 사유를 구분한다.

정규화 상관으로 밝기 오프셋·게인 변화의 영향을 줄이고, 2×2 면적 평균으로 픽셀 노이즈를 줄인다. 반사광, 포화, 과도한 흐림, 가림, 들뜸과 편각을 구분할 수 있는 범위는 실제 표본에서 확인해야 한다. 동일 카메라 프로필을 한 작업자가 재사용하면 위치 보정과 검색 버퍼가 유지된다. 처음부터 전체 5MP를 복사하거나 프레임을 누적하지 않는다. 합성 벤치와 실제 Windows 시험에서는 같은 해상도·카메라 범위·스레드 설정을 기록한다.

## 030 브래킷 기준 재생

030에서는 브래킷의 구조 특징으로 위치를 보정하고, 카메라별로 두 소켓과 라벨 영역을 검사한다. 현장 좌표, 기준 PNG, 임계값, 표본 배정은 작업 자료의 `profiles/` 아래에 보관한다. 새 재생 명령은 기존 028 합성 프로필과 평가 경로를 계속 사용할 수 있게 분리했다.

```sh
python -B -m field_replacement.vision_inspect.replay_presence \
  --workspace LOCAL-WORKSPACE --manifest LOCAL-WORKSPACE/data/samples.csv \
  --split LOCAL-WORKSPACE/profiles/split-030.csv --profiles LOCAL-WORKSPACE/profiles \
  --output LOCAL-WORKSPACE/replay-030 --crops

python -B -m field_replacement.vision_inspect.review \
  --workspace LOCAL-WORKSPACE --results LOCAL-WORKSPACE/replay-030/item-results.csv
```

재생은 항목별 점수·근거, 위치 보정 성공 여부와 실패 사유, 분리군별 시간 분포를 기록한다. 부착 외관의 크기·형상과 로컬 밝기를 비교한다. 빈자리 외관과 일치하며 부착의 밝은 신호가 적을 때 없음으로 판정한다. 부착 외관의 중심 또는 각도가 설정 범위를 벗어나면 들뜸·틀어짐 검토 후보로 표시한다. 상면 영상에서 높이 방향 들뜸을 확정하려면 별도 검사 근거가 필요하다. 보정 실패나 영상 근거 부족은 판단 불가다.

업체 NG 중 세 항목이 있음인 표본은 검토 목록으로 저장한다. 업체 레시피와 사람이 확인한 실제 판정이 있어야 과검과 미검을 계산할 수 있다. 처리 시간은 변환·분류와 읽기·디코딩을 따로 집계하며 모음 그림 작성 시간은 제외한다.

## 031 촬영 유효성과 업체 화면 대조

검사 대상이 비어 있거나, 잘렸거나, 가려졌거나, 이웃 제품과 이어져 있거나, 영상 자체가 이상하면 촬영 무효로 기록한다. 촬영 무효는 재촬영 요청이다. 세 검사 위치의 구조와 화면 내 범위가 모두 확인된 정상 위치에서만 부착을 판정한다. 기준은 작업 자료 `profiles/capture-031/`에 두며 회색 벨트의 조명 변화와 어두운 제품 윤곽, 큰 밝은 전경을 구분한다. 정합 근거가 부족한 경우 위치 벗어남으로 잠정 분류하고 사유를 남긴다.

```sh
python -B -m field_replacement.vision_inspect.replay_capture --workspace LOCAL-WORKSPACE --crops
python -B -m field_replacement.vision_inspect.vendor_colors --workspace LOCAL-WORKSPACE \
  --profile LOCAL-WORKSPACE/vendor-031/profile.json --manifest LOCAL-WORKSPACE/data/samples.csv \
  --output LOCAL-WORKSPACE/vendor-031
python -B -m field_replacement.vision_inspect.compare_vendor --workspace LOCAL-WORKSPACE
python -B -m field_replacement.vision_inspect.montage --workspace LOCAL-WORKSPACE
```

업체 화면 추출 결과를 `vendor-031/vendor-items.csv`에 둔다. 글자 모양과 글자색이 모두 충분한 경우에 결과 줄의 OK/NG를 읽는다. 정상 위치와 업체 줄이 충분히 보이는 표본에서 비교한다. 확인된 라벨, 실제 댐퍼 범위가 불명확한 패드 검사, 별도 A/B형 검사를 구분해 집계한다. A/B형 줄을 댐퍼 2의 업체 판정으로 쓰려면 업체 레시피의 범위를 확인해야 한다.

**교대 촬영 계약.** 센서로 한 제품이 검사 위치에 들어왔음을 확인한 후 하드웨어 트리거로 해당 제품의 새 프레임을 얻는다. 동일 제품의 촬영 ID와 검사 결정 ID를 구분한다. 촬영 무효에서는 재촬영 상태와 사유를 기록하고 제품 OK/NG 및 공정 수량을 확정하지 않는다. 정해진 시간 내 정상 위치 프레임이 없을 때는 재시도 실패 상태로 남겨 조치한다. 합격·불합격 출력선, 재촬영 신호, 시간 제한과 운전 재개 동작은 현장 PLC 계약과 시험으로 확인한다.

## 032 A/B형 검사

정상 위치에서 세 부착 항목과 A/B형을 함께 검사한다. Cam1의 기대값은 A형이고 Cam2는 B형이다. 가운데 연결부의 좌우 구조를 한 좌표계로 보정하고, 카메라 관측 방향을 유지한 영상에서 A·B 기준에 대한 두 점수와 차이를 기록한다. 가운데 기둥·부착물·바깥 배경은 점수에서 제외한다. 형상이 기대와 다르면 형식 NG, 형상 근거가 부족하면 판단 불가다. 정상 위치가 확인되지 않은 사진의 전체 상태는 재촬영이다.

```sh
python -B -m field_replacement.vision_inspect.replay_capture --workspace LOCAL-WORKSPACE --head-type --crops
python -B -m field_replacement.vision_inspect.type_montage --workspace LOCAL-WORKSPACE
```

두 카메라의 보정 창·A/B 기준·마스크는 로컬 `profiles/type-032/`에 둔다. 업체 화면의 A/B형 상태는 형식 판정이 끝난 뒤 대조표에서 사용한다. 가림이나 제품 없음으로 판정된 사진은 검사하지 않는다. 앞단에서 연결부가 확인되지 않은 일부 사진만 반대 배치 가능성을 확인하며, 반전 재정합에서 세 검사 영역과 반대 형상이 함께 확인돼야 형식 NG를 낸다.

현재 가운데 연결부는 헤드 위치의 우선 후보이다. 업체 도구의 실제 영역과 반대 형식 부품의 현장 트리거·재촬영 동작은 오너 확인과 실물이 확보된 뒤 검증한다. 합성 반대 형식은 소프트웨어 경로를 점검하는 자료다.

## 033 앞면·방향 확인

오너가 확인한 헤드 위치는 가운데 넓은 연결부다. 033은 형식·부착 결과와 독립적으로 앞면과 위아래 방향을 확인한다. 원형 소켓, 성형 각인판, 위아래 리브, 두 소켓 외측 성형벽의 근거를 모두 요구한다. 좌우·상하·180° 반전 및 다른 카메라의 반전된 각인판과 경쟁 비교한다. 부착물과 추가 라벨은 구조 기준 대신 쓸 수 없다. 보정의 실제 좌표에서도 위쪽 소켓, 라벨 자리, 헤드, 아래쪽 소켓의 순서와 간격, 회전 범위를 확인한다.

```sh
python -B -m field_replacement.vision_inspect.replay_capture --workspace LOCAL-WORKSPACE --orientation --crops
```

파일 `orientation-results.csv`에 최종 방향 상태, 근거 상태, 위치 일관성, 특징별 점수를 나눠 저장한다. 전체가 보이고 위치가 확인된 사진에서 앞면 근거가 부족하거나 경쟁 반전 특징이 우세하면 방향 NG가 전체 OK를 막는다. 단일 부품 전체가 검사 위치에 들어왔음이 윤곽으로 확인되지만 기존 자세 보정이 실패한 경우도 방향 미확인 NG로 보류한다. 제품 없음, 실제 가림·겹침, 잘린 부분 촬영, 이상 영상은 재촬영으로 남긴다. 반전된 작업 영상만으로는 관측면의 앞면을 확인할 수 없다.

카메라별 기준·임계값은 로컬 `profiles/orientation-033/`에 둔다. 합성 회전과 반전으로 검증한 범위는 영상과 소프트웨어 경로다. 실물 뒷면 단서를 고정하고 블라인드 재평가한 뒤 현장 적용을 검토한다. [현장 실물 확인 절차](windows/orientation-acceptance.md)

## 다음 단계 설계

**그림자 운영.** 0.3.3a 비전 동반 모니터 옆에서 확정된 새 원본 파일만 처리한다. 파일 크기·수정 시각이 안정됐을 때 열고 날짜·카메라·파일 ID로 중복을 막는다. 작업자 창과 별도 실행 경로와 한 테스크로 CPU를 제한하며 대기 초과·저장 누락·판단 불가를 센다. 원래 RecordData의 카메라·시각·작업 대응을 현장에서 검증한 뒤 WJ에는 매칭 ID, 업체/자체 판정, 항목 상태, 사유, 시간, 프로필 버전만 보낸다. 이미지와 로컬 경로는 중앙 전송 대상에서 제외한다. 카메라·PLC는 그림자 단계에서 기존 앱이 소유한다.

**교대.** 검증된 카메라 하드웨어 입력과 노출·프레임의 관계를 먼저 확인한다. 기존 앱을 종료한 후 Python 앱이 장치를 단독 소유한다. 027에서 확인한 카메라 NG 출력선의 반전·레시피 대기·복귀를 그대로 대조하고, 작업 ID와 판정의 대응 및 장치 복귀를 검증한다. 027 WJ Vision C#은 기존 VPP 비교 및 소유권/출력 격리 시험용이다. 이 Python 경로는 독립부착 판정용으로 시작하고, 교대 후 하나의 카메라 소유·출력 경로만 남긴다.

| 역할 | 필요한 증거 | 완료 조건 |
| --- | --- | --- |
| 품질팀 | 원본별·항목별 부착/누락/들뜸·틀어짐/판단 불가 판정, 카메라와 항목 대응, 대표 양품과 의도적인 알려진 불량, 위치·기울기·들뜸의 허용 기준 | 양쪽 카메라의 근거와 승인 기준을 제조 레시피별로 확정. 실제 검사와 별개로 블라인드 검증 표본을 고정 |
| 현장 운영·Claude | 실제 PicPath의 기존 저장 상태, 대응되는 원본·업체 판정·MES 쇼트, 검사 전후 CPU 및 지연, 트리거와 프레임 ID, 실제 핸드오프 | 동일 기간에 필요한 검사 수 대비 누락 0, 알려진 불량 전수 검출, 동일 양품 표본에서 업체 과검률보다 낮음, 실제 Win10에서 5MP 판정 100 ms 예산 및 업체 대비 CPU·시간 감소 |
| 오너 | OK 저장 방식과 디스크·CPU 예산, 그림자 운영 승인, 교대·복귀 조건 | 각 단계의 실측으로 다음 단계 여부 결정 |

누락 비교는 작업별 MES 쇼트에 실제 카메라 수·검사 적용 시점과 트리거를 연결한다. 재시도와 중복은 별도로 센다. 목표는 시험 종료 조건으로 사용하고, 이번 정적 자료의 달성치로 사용하지 않는다.
