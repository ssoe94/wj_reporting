# 현장 앱 하루 요약

`GET /api/field/v1/daily-summary/?day=YYYY-MM-DD`는 기존 현장 모니터링 열람 권한을 그대로 쓰는 읽기 전용 API다. 선택적 필터는 `station`, `process=injection|assembly`, `line=A|B|C|D`다. 등록 앱은 기록이 없어도 반환하며 이벤트·하트비트에서 관측한 앱도 포함한다. 기존 조회·수신 API, 원장, 모델, 마이그레이션은 변경하지 않는다.

## 숫자 정의

| 항목 | 정의 |
| --- | --- |
| 업무일 | 상하이 08:00부터 다음 날 08:00 전까지, `occurred_at` 기준. `clock_suspect` 이벤트는 집계에서 빼고 건수만 따로 표시. |
| 집계 모드 | `production`만 집계. 비생산 기록 수를 별도 표시. 이관 archive 원장은 기존 기록 검색에서 별도 확인. |
| 계량·라벨 처리 | `weigh.result`의 `detail.quantity` 제품 수. 수량 미상 이벤트는 제품 수·OK/NG에서 제외하고 건수 표시. |
| 백커버·Stand 비전 처리 | `vision.cycle` 1건 = 1사이클. 기존 판정 충돌 제외와 유효한 Stand `stand_late_ng` 정정 규칙을 재사용. 정정은 조회 시점의 현재 근거로 원래 업무일에 적용. |
| UV 처리 | `vision.batch.products`의 제품 수. OK/NG는 부모 배치 결과가 아니라 각 제품 판정. |
| 촬영 처리 | `capture.pair` 또는 `capture.single` 1건 = 1촬영 기록. 제품 수로 간주하지 않음. |
| 바코드 처리 | `scan.recorded` 1건 = 1스캔. |
| 불량률 | NG ÷ (OK + NG). `error`·`info`는 분모에서 빼고 별도 이벤트 수로 표시. 분모가 없으면 `null`/—. |
| UPH | 그 시간대 처리 수(한 시간 칸). 08:00~07:00의 24칸. 처리 없는 칸은 빈칸이며 수집 누락이나 기계 정지를 뜻하지 않음. |
| 가동 시간·평균 UPH | 가동 시간 = 처리가 1건 이상 있던 시간 칸 수. 평균 UPH = 처리 수 ÷ 가동 시간. 실제 운전 시간과 다름. |
| 최고 UPH | 시간 칸 처리 수의 최댓값. 처리 기록 없으면 —. |
| 작업 수 | 각 앱의 당일 유효한 생산 처리 이벤트를 발생 시각·PK 순으로 읽은 연속 품번 구간 수(`part_segments`). 최초 품번도 1작업: A→A→B→A는 3작업이며 업무일마다 다시 시작. 현재 연동 앱에는 검증된 생산작업 ID 계약이 없으므로 개별 라벨/제품 job_id를 작업 수로 사용하지 않음. 품번 없는 처리 이벤트가 있으면 null/미확인, 처리 이벤트가 없으면 0(무기록 행은 —). 설정·라벨 예약/발행·재리딩은 새 생산작업 구간을 만들지 않음. |
| 전날 비교 | 전날 같은 시간의 동일 처리 정의. 기록 없는 칸은 null로 두고 비교선을 연결하지 않음. |
| 라벨 발행 | `label.dispatched`의 `info/print_submitted` 수량 합. 인쇄 요청 전송 수락이며 실물 인쇄 확인 아님. 오류·불확실 전송은 제외. |
| 재리딩 확인 | 당일 `label.reread`의 `ok/reread_match` 이벤트 수. 외부·로컬 라벨 포함. |
| 발행 후 미확인 | 당일 전송 수락된 고유 job 중 이후 정상 production/local/비시각이상 재리딩이 없는 job 수. 업무일 마감 또는 현재 조회 시점 기준. 이후 업무일 재리딩으로 과거 마감 숫자를 바꾸지 않음. |
| 누락 추정 | 미확인 job 중 전송 수락 후 30분을 넘긴 수. 스캔이 실제 누락되었다는 확정은 아님. job 연결 없는 전송은 별도 건수 표시. |
| 중량 이탈 | `weigh.result`의 `weight_outside_limit` 또는 `weight_at_or_below_zero` 이벤트 수. |
| 판단 보류 | 집계 대상 비전 주 처리 이벤트 중 유효 결과가 error인 건수. Stand 유효 NG 정정은 보류에서 제외. |
| 처리시간 p95 | 현재 producer/contract에 처리시간 필드가 없어 null/미수집. 수신 지연을 처리시간으로 대체하지 않음. |
| 스캔 중복·불일치 | `scan_duplicate`와 `scan_wrong_product_group` 이벤트 수. 후자는 정확한 품번 불일치가 아닌 제품군 불일치로 표시. |
| 끊김 구간 | 명시적 app.stopped→app.started, device_state disconnected/fault→connected 구간. 복구 이벤트를 보내지 않는 비전 fault는 관측 순간만 표시. 오늘의 현재 하트비트 지연은 마지막 수신+3분부터 표시. 과거 전체 하트비트 이력은 없으며 작업 공백으로 단절을 추정하지 않음. |
| 현재 수신 상태 | 앱이 포함된 최신 하트비트(없으면 당일 이벤트 마지막 서버 수신): 3분 이내 online, 15분 이내 stale, 이후 offline, 이력 없으면 never. 과거일을 선택해도 상태는 현재 기준. |

## 조회 범위와 검증

`FieldEvent.business_date`의 기존 `field_day_app_result` 및 `field_station_day_moment` 인덱스와 정확한 `occurred_at` 반개구간으로 선택일+전날 2일만 조회한다. 서버에서 1,000개씩 순회하며 스테이션·앱·시간대별 요약만 반환한다. 모순 비전 판정과 Stand 정정은 기존 읽기 함수와 동일한 원장 식별 규칙을 사용한다. 새 인덱스/마이그레이션 없음.

`field_monitoring.test_daily_summary`는 07:59/08:00 경계, clock_suspect, 비생산, error/info 분모 제외, 제품 수량·UV 판정, 첫 품번·재전환·업무일 경계·도착 순서가 뒤바뀐 품번 구간, 품번 미상, 라벨/제품 job 작업 수 제외, compact/legacy 라벨 연결, 라벨 확인 시간 범위, 비전 정정·충돌, 명시적 단절, 권한/GET 전용, 필터/쿼리 개수 및 기존 events.csv 대조를 검증한다.
