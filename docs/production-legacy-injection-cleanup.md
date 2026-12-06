# 오래된 사출 任务 정리 — 2026-12-06 승인 범위

배포된 백엔드의 Render one-off job에서만 실행한다. Render shell, 로컬 운영
자격증명 호출, 직접 DB 변경, 工单 생성·开工은 이 작업에 포함하지 않는다.
일반 웹/cron 경로 및 `MES_TASK_ACTIONS_ENABLED` 설정은 변경하지 않는다.

1. `python manage.py cleanup_legacy_injection_tasks --dry-run`을 실행한다.
   옵션이 없어도 dry-run이다. JSONL 로그를 `output/plan-mes-daily-20261206/`에
   보존한다. `orders`는 工单 ID·코드·이전 상태·날짜와 任务 코드·Part·신고 수량을 포함한다.
2. `task_count`가 150–180, `apply_allowed=true`, 대상 날짜가 모두
   `2026-09-01` 이전인지 확인한다. 수량은 열린 **任务 수**이며 工单 수는
   `order_count`로 별도 표시한다. 최근 工单, `WJ-` 工单은 대상에서 제외한다.
   날짜 둘 다 없거나, 알려진 날짜 중 하나라도 최근이면 대상이 되지 않는다.
   다른 공정의 열린 任务가 같은 工单에 있으면 apply 전체를 차단한다.
3. 조건을 만족할 때만 같은 서비스에서
   `python manage.py cleanup_legacy_injection_tasks --apply --expected-digest <dry-run의 digest>`를
   one-off job으로 실행한다. 새 조회의 전체 대상·상태·수량·날짜가 달라지면 쓰기 전에 중단한다.
4. 30工单 이하씩 직전 재조회 후 한 번만 전송한다. 사유는
   `WJ 일일 工单 전환 전 정리`로 고정한다. 工单 상세의 상태 5(关闭)와 대상
   任务 상세의 상태 5(已取消)를 재조회해야 `confirmed`이며, 명시적 거절과
   동일 상태는 `rejected`이다. 검색엔진 기반 목록의 지연을 피하려고 실행
   직전·직후 상태 확인은 `/mfg/open/v2/produce_task/_detail`을 사용한다.
   timeout·모호한 응답·readback 불일치는 `uncertain`으로 기록하고 이후 배치도 중단한다.
   실패/불확실 작업을 재실행하지 말고 남긴 로그를 보고한다.

되돌림 검토 경로는 `/med/open/v2/work_order/batch_reverse_close`이다.
apply 결과의 `reverse_candidates`에 ID·코드·이전 상태를 남긴다. 이 명령은
반关闭를 실행하지 않으며, 반关闭가 수량·QC·재고의 부수효과까지 복원한다는 뜻은 아니다.
별도 승인된 되돌림 절차에서 현재 상태와 공식 요청 계약을 확인한다.

조회는 전체 열린 任务 최대 2,000개, 후보 工单 최대 500개, 工单별 任务 최대
500개로 제한한다. 페이지 누락·중복·합계 변화·권한 오류·알 수 없는 날짜/상태는
차단한다. 공급자 원문 오류와 자격증명은 로그에 기록하지 않는다.
