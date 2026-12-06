# 날짜별 생산계획 → MES 工单 (B)

계획 한 행(공정·업무일·설비·순번)을 하루 工单 한 건으로 준비한다. 기간은
Asia/Shanghai 당일 08:00부터 다음 날 08:00이다. 이후 교대·开工·수량 수정·报工·入库는
이번 단계에 포함되지 않는다.

## 코드와 기존 기록

- 사출: `WJ-ZS-20261207-17-1`. 가공: `WJ-JG-20261207-LINE-A-1`처럼 설비명을 ASCII 코드로 정규화한다.
- 원본 UID/버전과 승인 스냅샷을 유지한다. identity 확인은 신규 일일 工单의 승인·생성 선행 조건이 아니다.
- 같은 행을 다시 준비하면 같은 코드와 요청을 찾는다. 같은 날짜·설비·순번이 중복되면 준비하지 않는다.
- 취소/종료된 코드라도 다른 UID가 차지한 슬롯은 재사용하거나 자동 번호 증가하지 않는다. `daily_order_code_conflict`로 검토한다. 후속 변경 기능에서 별도 세대 규칙을 정하기 전까지 자동 재생성하지 않는다.
- 기존 campaign 工单과 시험 2건은 그대로 보존하며 새 일일 下发 대상에서 제외한다.
- Part 없음·지원하지 않는 설비 코드·잘못된 수량은 생성 제외다.

## 원료 확인

기본값 우선순위는 같은 Part의 최근 WJ 확인값(같은 설비 우선), MES 工单 用料清单,
현재 BOM이다. 고정 자재·품질 통제는 현재 BOM이 결정하며 이력은 변경 가능한 원재료만 제안한다.
각 입력에 출처를 표시하고, 수량만 바뀌면 원래 확인자/확인일을 보존하면서 필요량을 다시 계산한다.
Part·설비 등 다른 값이 바뀌면 현재 버전의 재확인이 필요하다.

`GET /api/production/plan-workflow/`는 DB만 읽는다. 명시적 `refresh_materials` POST가
Part별 읽기를 수행하고 `PlanMaterialSourceSnapshot` 한 행에 10분간 저장한다.
BOM 조회와 工单 목록 1페이지(최대 100건), 최신 한 건의 입력 상세만 읽는다. 목록이 완전하지
않으면 최신이라고 추정하지 않고 검토 경고를 남긴다. `inputAmount` 실제 투입량과
`inputAmountNumerator/Denominator` 설정 비율을 구분한다. 실제 사용이 확인되지 않은
用料清单은 일괄 확인에서 제외한다.

`approve_batch`는 선택일의 검토 해시·UID·버전을 확인한다. 출처 충돌, BOM 없음, 재고 목록
누락, 투입 품질 상태 미검증 행을 건너뛴다. 승인 직전에 현재 BOM/hash와 품질 기본값을 다시
읽고, 네트워크 작업이 끝난 뒤 잠금을 잡아 계획·출처의 변경 여부를 재검사한다.
개별 확인은 기존 `approve`를 사용하며 `resource_code`는 계획 설비명과 같아야 한다.
기존 `master_gaps` 읽기도 명시적 POST로 옮겼다. GET은 MES를 호출하지 않는다.

## 생성·下发 및 안전 범위

- `MES_PLAN_WRITES_ENABLED`와 `MES_DAILY_ORDER_MACHINES`를 모두 만족해야 생성/下发가 가능하다. 새 목록의 기본값은 빈 값이며 이번 배포에서 활성화하지 않는다.
- 날짜별 버튼은 먼저 준비 후 최신 응답을 다시 확인하고, 한 HTTP 요청당 최대 3개의 요청을 순차 처리한다.
- 下发 전 `dispatch_info`의 工单 ID·공정·수량·단위와 실제 resource 후보를 승인 스냅샷에 대조한다. `bizCode`와 계획 설비명이 유일하게 정확 일치해야 하며 설비 별칭/ID/enum을 추정하지 않는다.
- 생성과 下发는 별도 상태/시도 횟수다. 쓰기 전 시도 사실을 커밋하며 타임아웃·401도 자동 재전송하지 않는다.
- 下发 ACK의 `data.id`는 업무 ID다. Task ID로 사용하지 않고, 사전에 읽은 `defaultTaskCode`로 Task 상세를 다시 조회하여 工单·Part·공정·설비를 확인한다.
- 불확실한 下发는 읽기 전용 `recheck`로만 해소한다. 생성만 나중에 확인된 경우 미시도 下发를 사용자가 명시적으로 이어갈 수 있다. 재조회 자체는 下发하지 않는다.
- 가공 라인도 동일한 정확 resource 비교를 적용한다. 운영 MES 후보와의 최종 일치 여부는 배포된 앱 경로에서 읽어 확인해야 한다. 합성 테스트는 운영 매핑 증거가 아니다.

공식 계약: [dispatch_info](https://v3-hw-openapi.blacklake.cn/document/api?detailId=1686645473258372&url=%2Fmed%2Fopen%2Fv2%2Fwork_order%2Fdispatch_info%2F_get),
[下发](https://v3-hw-openapi.blacklake.cn/document/api?detailId=1686645473258362&url=%2Fmed%2Fopen%2Fv2%2Fwork_order%2F_dispatch),
[Task 상세](https://v3-hw-openapi.blacklake.cn/document/api?detailId=1686645473258379&url=%2Fmfg%2Fopen%2Fv2%2Fproduce_task%2F_detail).

## 배포·복구

`production.0019_daily_order_material_sources`는 원료 출처 캐시 테이블과 工单 下发 상태 필드를
추가한다. 기존 행의 下发 상태는 `not_sent`, 시도 횟수는 0이며 legacy 보호 조건이 적용된다.
일반 Render 시작 경로의 migration으로 적용하고 별도 shell/DB 작업은 하지 않는다.
롤백 시 직전 앱 배포로 되돌리고 추가 테이블/컬럼은 유지한다. 삭제·백필·기존 데이터 재작성은 없다.

합성 검수는 `scripts/check-plan-workflow.py --preview --daily-fixture --preview-port=8033`와
`scripts/serve-plan-workflow-fixture.mjs --daily-fixture`를 사용한다. 실제 네트워크는 차단되며
시범 목록도 비어 있다. 운영 승인 없이 생성·下发·开工 시험을 실행하지 않는다.

A 관련 확인: [공식 batch_close 계약](https://v3-hw-openapi.blacklake.cn/document/api?detailId=1686645473258368&url=%2Fmed%2Fopen%2Fv2%2Fwork_order%2Fbatch_close)은 연결 任务의 상태 전이를 보장하지 않는다.
따라서 기존 정리의 工单 상태5 + 대상 任务 상태5 검증이 맞지 않으면 uncertain으로 멈춘다. A 정리 코드는 변경하지 않았다.


## C 교대 마감과 报工 확인

08:00 업무일이 바뀌면 이전 미마감 일일 工单을 오래된 순서로 처리한다.
동기화 근거는 해당 工单의 업무일 전체(08:00–다음 날 08:00) 报工 조회와 로컬
저장을 끝냈을 때만 남는다. 대기 任务는 取消, 실행 중은 完工, 일시 정지는
继续를 보내고 직접 조회 상태 2를 확인한 뒤 完工한다. 모두 4/5여야 工单을 닫는다.
关闭만 거절된 工单은 원인을 계속 표시하고, 남은 실행·정지 任务가 없는 설비의
다음 开工은 허용한다. 불확실한 쓰기는 새로 보내지 않고 실제 상태를 조회한다.

`MES_ZERO_REPORT_FORCE_FINISH`는 기본 true다. 해당 任务의 报工이 정확히 0이고
1500159로 거절된 것이 확인됐을 때만 별도 강제 完工을 한 번 보낸다. 양수면
권한 있는 운영자가 추적 화면에서 해당 任务에 대해 직접 승인한다.
`needCheck=1`이면 담당자가 MES에서 확인한 뒤 추적 화면에서 상태를 재조회한다.

`MES_SHIFT_AUTO_START`는 기본 true며 교대 중 첫 工单의 자동 开工만 제어한다.
false인 경우 화면의 수동 开工이 가능하다. 현재 WJ의 报工 동기화는 MES에서
가져오는 경로이므로, 첫 报工을 송신하기 직전의 자동 开工은 실제 WJ 송신 경로가
추가될 때 연결한다. 마감 후 도착한 报工은 일치하는 주문·작업에서 별도로 표시한다.
