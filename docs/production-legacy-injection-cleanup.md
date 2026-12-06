# 오래된 사출 任务 정리 — 2026-12-06 고정 승인 범위

이 명령은 운영자가 명시적으로 실행하는 일회성 정리다. Codex는 구현·검증·배포만
담당하며 MES를 호출하지 않는다. 실제 dry-run과 apply는 Claude가 사용자 확인 후
실행한다. 일반 웹/cron 경로, 환경변수, DB, 工单 생성·开工은 변경하지 않는다.
A3 run 종료가 확인되기 전에는 A4를 병합·배포하지 않는다.

## 범위와 dry-run

승인 범위는 `backend/production/fixtures/legacy_cleanup_scope_20261206.json`에
고정한 A3 dry-run의 **工单 162건**이다. 원본 digest는
`026b185eb4532bb6c72048af9b8dbe8746277d1e6653952f7e2023c81284e75b`이다.
일부 任务가 이미 최종 상태여도 범위는 줄이거나 늘리지 않는다. 열린 任务
150–180건 게이트는 더 이상 사용하지 않는다.

1. `python manage.py cleanup_legacy_injection_tasks --dry-run`을 실행한다.
   옵션이 없어도 dry-run이며 쓰기는 없다. fixture 안의 工单만 조회한다.
2. JSONL 출력의 工单·任务 신원, 현재 상태, 계획 동작, 关闭 대상 여부와
   `apply_allowed`, blockers, 새 `digest`를 확인하고 로그를 보존한다.
   fixture의 工单 ID·코드, 任务 ID·코드·Part·공정이 달라지거나 `WJ-` 코드,
   2026-09-01 이후 날짜, 알 수 없는 날짜·상태·신고 수량이면 차단한다.
3. 사용자 확인 후에만
   `python manage.py cleanup_legacy_injection_tasks --apply --expected-digest <새 dry-run digest>`를
   실행한다. A3 digest를 apply 인자로 재사용하지 않는다. 현재 상태와 동작을
   포함한 새 manifest가 검토한 digest와 같아야 쓰기를 시작할 수 있다.

## 1단계: 현재 상태별 任务 최종화

| 현재 상태 | 계획 동작 | MES 호출과 확인 |
| --- | --- | --- |
| 待执行(1) | `cancel` | v1 `_cancel` 1회 → 상세 상태 5 확인 |
| 执行中(2) | `finish` | v2 `_finish`, `forceFinish:false` 1회 → 상세 상태 4 확인 |
| 暂停中(3) | `resume_finish` | v2 `_resume` 1회 → 상세 상태 2 확인 → `_finish` 1회 → 상태 4 확인 |
| 已完工(4)·已取消(5) | `none` | 쓰기 없음 |

신고 수량은 로그와 검증에만 쓰며 동작을 결정하지 않는다. null은 차단한다.
각 쓰기 직전 `_detail`로 fixture 신원·Part·공정 및 계획한 상태를 확인한다.
继续가 거절되면 完工을 보내지 않는다. 继续 뒤 상태가 2가 아니면 uncertain으로
중단하고 원상복구용 暂停를 보내지 않는다.

모든 쓰기는 한 번만 보내며 재시도하지 않는다. 읽기는 기존 3회 시도와 간격,
읽기 timeout (15, 30), 쓰기 timeout (15, 60)을 유지한다. code 3500060은
`no_permission`이며 재시도하지 않는다. 명시적 거절은 code·subCode·message
앞 80자를 남기고 계속하되 같은 사유가 연속 10건이면 중단한다. uncertain 또는
not_sent도 즉시 1단계를 중단한다. 취소된 任务는 되돌릴 수 없다.

## 2단계: 최종 상태 工单 关闭

1단계가 중단돼도 fixture 안의 工单을 다시 확인한다. 모든 任务가 상세 조회에서
4 또는 5이고 아직 열린 工单만 최대 30건씩 `batch_close`를 한 번 보낸다.
fixture 밖 工单과 미완료 任务가 남은 工单은 닫지 않는다. 工单 상태 5 및
모든 任务의 최종 상태를 readback으로 확인해야 `confirmed`다. 거절의
`failedReason`을 결과에 보존하며, 关闭의 불확실한 결과는 이후 关闭 배치를 중단한다.

결과의 동작별·상태별 집계, 주요 거절 사유, 任务 결과와 关闭 결과를 함께 확인한다.
실패·불확실 결과를 자동 재실행하지 않는다. `reverse_candidates`는 关闭가
confirmed인 工单만 포함하며, 이 명령은 반关闭를 실행하지 않는다. 별도 승인된
`/med/open/v2/work_order/batch_reverse_close` 검토도 任务 취소나 QC·재고 등
부수효과를 복원한다는 뜻은 아니다.
