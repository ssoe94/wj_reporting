# 오래된 사출 任务 정리 — 2026-12-06 고정 승인 범위

이 명령은 운영자가 명시적으로 실행하는 일회성 정리다. Codex는 구현·검증·배포만
담당하며 MES를 호출하지 않는다. 실제 dry-run과 apply는 Claude가 사용자 확인 후
실행한다. 일반 웹/cron 경로, 환경변수, DB, 工单 생성·开工은 변경하지 않는다.
C PR #198은 A 완료 통보 전까지 병합하지 않는다.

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
   실행한다. 이전 실행의 digest를 재사용하지 않는다. 현재 상태·동작 및
   `force_finish` 여부를 포함한 새 manifest가 검토한 digest와 같아야 쓰기를 시작할 수 있다.

## 1단계: 현재 상태별 任务 최종화

| 현재 상태 | 계획 동작 | MES 호출과 확인 |
| --- | --- | --- |
| 待执行(1) | `cancel` | v1 `_cancel` 1회 → 상세 상태 5 확인 |
| 执行中(2) | `finish` | v2 `_finish`, `forceFinish:false` 1회 → 상세 상태 4 확인 |
| 暂停中(3) | `resume_finish` | v2 `_resume` 1회 → 상세 상태 2 확인 → `_finish` 1회 → 상태 4 확인 |
| 已完工(4)·已取消(5) | `none` | 쓰기 없음 |

`--force-finish`를 명시하면 finish 단계에만 `forceFinish:true`를 보낸다.
옵션이 없으면 `false`이고, 待执行의 cancel과 暂停中의 resume 순서는 바뀌지 않는다.
`skipWeakControlRule`이나 `operatorId`는 보내지 않는다. 대상은 fixture 안의
아직 열린 工单뿐이며 기존 신원·Part·공정·날짜 검증은 그대로 적용한다.

신고 수량은 로그와 검증에만 쓰며 동작을 결정하지 않는다. null은 차단한다.
각 쓰기 직전 `_detail`로 fixture 신원·Part·공정 및 계획한 상태를 확인한다.
继续가 거절되면 完工을 보내지 않는다. 继续 뒤 상태가 2가 아니면 uncertain으로
중단하고 원상복구용 暂停를 보내지 않는다.

모든 쓰기는 한 번만 보내며 재시도하지 않는다. 읽기는 기존 3회 시도와 간격,
읽기 timeout (15, 30), 쓰기 timeout (15, 60)을 유지한다. code 3500060은
`no_permission`이며 재시도하지 않는다. 명시적 거절은 code·subCode·message
앞 80자를 남기고 계속하되 같은 사유가 연속 10건이면 중단한다. uncertain 또는
not_sent도 즉시 1단계를 중단한다. 취소된 任务는 되돌릴 수 없다.
`needCheck=1`은 `rejected / mes_confirmation_required`로 남기고 재전송하지 않는다.

## 2단계: 최종 상태 工单 关闭

1단계가 중단돼도 fixture 안의 工单을 다시 확인한다. 모든 任务가 상세 조회에서
4 또는 5이고 아직 열린 工单만 최대 30건씩 `batch_close`를 한 번 보낸다.
fixture 밖 工单과 미완료 任务가 남은 工单은 닫지 않는다. 工单 상태 5 및
모든 任务의 최종 상태를 readback으로 확인해야 `confirmed`다. 거절의
`failedReason`을 결과에 보존하며, 关闭의 불확실한 결과는 이후 关闭 배치를 중단한다.

`--max-tasks N`은 manifest 순서상 쓰기 대상 任务 앞 N개만 처리한다(N은 양의 정수).
한도 밖 任务는 `not_attempted`로 남기며 전송 실패인 `not_sent`와 구분한다.
이 옵션이 있으면 关闭 쓰기도 선택한 任务의 工单으로 한정하므로 N=1은 시험한
1건의 工单만 닫는다. 이미 닫힌 工单은 `already_closed`, 한도 밖 열린 工单은
`not_attempted`다. 이 의도적 생략은 성공 종료를 허용하지만 실제 거절·차단·불확실
결과 또는 `stop_reason`이 있으면 실패 종료한다. 한도는 digest를 바꾸지 않는다.

결과의 동작별·상태별 집계, 주요 거절 사유, 任务 결과와 关闭 결과를 함께 확인한다.
실패·불확실 결과를 자동 재실행하지 않는다. `reverse_candidates`는 关闭가
confirmed인 工单만 포함하며, 이 명령은 반关闭를 실행하지 않는다. 별도 승인된
`/med/open/v2/work_order/batch_reverse_close` 검토도 任务 취소나 QC·재고 등
부수효과를 복원한다는 뜻은 아니다.

## 강제 完工 1건 시험 후 남은 범위 실행

사용자는 남은 오래된 任务의 강제 完工을 승인했지만, `forceFinish=true`가
필수 투입 원료 검사(`1500159`, `存在必投物料未投料`)를 넘기는지는 아직 확인되지 않았다.
Claude는 먼저 1건만 시험하고 결과를 확인한다. 아래의 각 digest는 바로 앞
dry-run의 출력값이며, 두 번째 dry-run에도 `--force-finish`가 필요하다.

```bash
python manage.py cleanup_legacy_injection_tasks --dry-run --force-finish
python manage.py cleanup_legacy_injection_tasks --apply --force-finish --max-tasks 1 --expected-digest <첫-dry-run-digest>
# 시험 결과와 readback을 확인한 뒤 상태가 바뀐 범위를 새로 조회한다.
python manage.py cleanup_legacy_injection_tasks --dry-run --force-finish
python manage.py cleanup_legacy_injection_tasks --apply --force-finish --expected-digest <새-dry-run-digest>
```

각 출력의 `force_finish`, `max_tasks`(지정한 경우), 동작·상태 집계, 거절 사유 및
关闭 결과를 함께 보존한다. 1건 시험이 거절·불확실하면 나머지를 자동 실행하지 않는다.

## A6 9월 이전 미마감 工单 정리

A6의 별도 명령 `cleanup_legacy_orders_pre_sept`는 모든 공정에 적용된다.
생성일이 2026-09-01 00:00 CST 미만인 미마감 工单만 대상으로 한다. 계획
시작일은 참고로 표시한다. WJ 번호, A4 fixture의 번호 또는 ID, 생성일을
확인할 수 없는 工单은 제외한다. 2026-11-06 00:00 CST 이후 변경은
`recent_activity`로 따로 출력한다. 포함하려면 dry-run과 apply 양쪽에
`--include-recent`를 지정한다. 변경일이 없는 工单은 제외한다.

`base/_list`는 미마감 상태만 지정해 20건씩 읽고, 총건수·중복을 검증한 뒤
응답의 생성일에 9월 기준을 적용한다. 제외 후 600–700건이고
조회 차단이 없어야 apply가 가능하다. dry-run은 任务별 공정·상태·报工·계획 동작,
각 工单의 关闭 가능 여부, 상태·공정·동작 집계를 기록한다.

```bash
python manage.py cleanup_legacy_orders_pre_sept --dry-run --force-finish
python manage.py cleanup_legacy_orders_pre_sept --apply --force-finish --max-tasks 1 --max-close 1 --expected-digest <검토한-digest>
```

두 한도는 독립적이다. 예시의 关闭는 manifest 순서상 먼저 적격인 工单 한 건이며
시험한 任务의 工单과 다를 수 있다. 다음 실행 전 같은 옵션으로 새 상태와
digest를 검토한다. 강제 옵션을 생략하면 기존 완공 검사를 사용한다.

닫기만 할 工单은 목록을 한 번 읽고, 关闭 전 직접 조회로 주문의 신원·날짜·상태와
변경일을 재확인한다. 열린 任务가 있던 주문은 형제 任务 집합도 다시 확인한다.
2단계는 任务가 없거나 모두 최종 상태인 工单만 최대 30개씩 전송하고,
직접 조회 상태 5로 확인한다. 1단계가 중단돼도 적격 工单의 关闭는 진행한다.
쓰기 재전송 없이 실패 사유와 关闭가 확인된 `reverse_candidates`를 출력한다.
