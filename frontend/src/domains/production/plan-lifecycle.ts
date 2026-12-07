export const LIFECYCLE_STAGES = ["draft", "material", "created", "dispatched", "started", "finished", "closed", "complete"] as const;
export type LifecycleStage = typeof LIFECYCLE_STAGES[number];
export type LifecycleScope = { date: string; plan_type: "injection" | "machining" };
export type LifecycleRow = {
  uid: string; plan_uid: string | null; order_uid: string | null; work_order_code: string | null;
  machine_name: string; sequence: number; part_no: string; stage: LifecycleStage | null;
  reported_quantity: string | null; inbound_quantity: string | null; estimated_quantity: string | null;
  first_qc: { state: string; result: string | null; done: number; total: number } | null;
  patrol: { done: number; total: number } | null; warnings: string[]; observed_at: string | null;
  can_start: boolean; can_recheck: boolean; action_uid: string | null; start_key: string;
  mes_id?: string | null; actual_started_at?: string | null;
  stage_events?: { stage: "created" | "dispatched" | "started" | "finished" | "closed"; actor_name: string | null; confirmed_at: string }[];
  task_planned_quantity?: string | null; planned_quantity?: string | null;
};
export type LifecycleMachine = { machine_name: string; key: string; can_execute: boolean; blockers: string[];
  start_recovery_code?: "plan_changed" | null };
export type LifecycleChange = { key: string; kind: "quantity" | "replace" | "create" | "removed";
  order_uid: string | null; plan_uid: string | null; machine_name: string; part_no: string;
  can_execute: boolean; blockers: string[]; action_uid?: string | null; can_recheck?: boolean;
  failed_reason?: string | null; review?: LifecycleRemovedReview | null };
export type LifecycleFinishReview = { key: string; action_uid: string; reason_code: "material_input_review_required";
  task_code: string; reported_quantity: string };
export type LifecycleRemovedReview = Omit<LifecycleFinishReview, "reason_code"> & { reason_code: "reported_removed_order" };
export type LifecyclePreparationRow = { machine_name: string; sequence: number; part_no: string;
  work_order_code: string | null; material_confirmed: boolean; order_created: boolean; dispatch_confirmed: boolean;
  warning: boolean; recovery_code?: "plan_changed" | null };
export type LifecyclePreparation = { business_date: string; warning_after: string; rows: LifecyclePreparationRow[] };
export type LifecycleBacklogRow = { order_uid: string; work_order_code: string; business_date: string;
  machine_name: string; part_no: string; reason_code: string; failed_reason?: string | null;
  action_uid?: string | null; can_recheck?: boolean; late_progress_report?: boolean; review?: LifecycleFinishReview | null };
export type LifecycleBacklog = { count: number; oldest_date: string | null; rows: LifecycleBacklogRow[]; truncated?: boolean };
export type LifecycleData = { business_date: string; current_business_date: string;
  can_operate: boolean; write_enabled: boolean; task_actions_enabled: boolean; automation_enabled: boolean;
  auto_start_enabled?: boolean; next_day_changes_enabled?: boolean; backlog?: LifecycleBacklog;
  next_day_preparation?: LifecyclePreparation;
  rows: LifecycleRow[]; shift: { machines: LifecycleMachine[] }; changes: LifecycleChange[] };
export type LifecycleIntent = { action: "shift" | "apply_change" | "start" | "recheck" | "approve_finish" | "approve_removed";
  key?: string; machine_name?: string; order_uid?: string; action_uid?: string };
export type LifecycleResult = { state: "confirmed" | "blocked" | "rejected" | "uncertain" | "complete" | "review";
  code: string; action_uid: string | null; more: boolean; warnings?: string[] };

export const lifecycleLabels: Record<string, [string, string]> = {
  permission_required: ["MES 권한 필요", "需开通 MES 权限"],
  task_state_unverified: ["작업 상태 미확인", "任务状态未核验"],
  task_finish_requires_review: ["실행 중 任务만 完工 가능 · MES 상태 확인 필요", "仅执行中任务可完工，请核对 MES 状态"],
  waiting_tasks_block_close: ["대기 任务 남음 · 工单 마감 불가", "待执行任务未结束，工单不可关闭"],
  unfinished_tasks_block_close: ["실행·중지 任务 남음 · 工单 마감 불가", "运行或暂停任务未结束，工单不可关闭"],
  task_closure_unverified: ["전체 任务 상태 미확인 · 工单 마감 불가", "未核验全部任务状态，工单不可关闭"],
  draft: ["계획", "草稿"], material: ["원료 확정", "原料确认"], created: ["생성", "创建"],
  dispatched: ["下发", "下发"], started: ["开工", "开工"], finished: ["작업 종료", "完工"],
  closed: ["工单 마감", "工单关闭"], complete: ["입고 확인 완료", "入库确认完成"],
  confirmed: ["확인됨", "已核验"], blocked: ["차단 · 확인 필요", "受阻 · 需核对"],
  rejected: ["거절됨", "已拒绝"], uncertain: ["불확실 · 재확인 필요", "不确定 · 需复查"],
  quantity: ["계획수량 변경", "计划量变更"], replace: ["품번·설비 변경", "产品／设备变更"],
  create: ["신규 계획", "新增计划"], removed: ["삭제된 계획 마감", "关闭已删除计划"],
  start_failed: ["开工 실패", "开工失败"], zero_report_at_close: ["보고 0 · 교대 마감", "报工为0 · 交班关闭"],
  first_qc_pending: ["초품 검사 미완료", "首检未完成"],
  counter_report_gap: ["보고·카운터 차이 큼", "报工与计数差异较大"],
  inbound_below_report: ["입고 < 보고", "入库少于报工"],
  pending: ["대기", "待处理"], passed: ["합격", "合格"], failed: ["불합격", "不合格"],
  conditional: ["조건부 합격", "让步接收"], unknown: ["미확인", "未核验"],
  task_quantity_not_updated: ["工单 수량 변경 확인 · 任务 수량 불일치", "工单数量已变更，任务数量不一致"],
  task_quantity_unverified: ["工单 수량 변경 확인 · 任务 수량 미확인", "工单数量已变更，任务数量尚未核验"],
  next_day_changes_disabled: ["익일 계획 변경 꺼짐", "次日计划变更已关闭"],
  next_day_task_not_pending: ["익일 변경은 开工·报工 전 대기 任务만 가능", "仅待执行且未报工的次日任务可变更"],
  report_quantity_unverified: ["报工 수량 확인 필요", "需核验报工数量"],
  review: ["검토·승인 대기", "待核对批准"],
  task_quantity_mismatch: ["작업 수량 불일치", "任务数量不一致"], observation_stale: ["최신 조회 필요", "需刷新观测"],
  observation_unavailable: ["관측값 없음", "无观测记录"], output_quantity_unverified: ["생산량 미확인", "产量未核验"],
  schedule_unverified: ["일정 미확인", "计划时间未核验"], qc_incomplete: ["검사 미완료", "检验未完成"],
  inbound_record_unverified: ["입고 기록 미확인", "入库记录未核验"], report_ids_truncated: ["보고 기록 추가 확인", "需核对完整报工记录"],
  plan_changed: ["계획 변경 확인 필요", "需核对计划变更"], material_confirmation: ["원료 확정 필요", "需确认原料"],
  reported_removed_order: ["빠진 계획에 报工 있음 · 마감 승인 필요", "已移除计划存在报工，需批准完工"], pilot_disabled: ["시범 설비 아님", "非试点设备"],
  task_actions_disabled: ["작업 실행 OFF", "任务操作关闭"], current_business_date_required: ["현재 업무일만 실행 가능", "仅可执行当前业务日"],
  previous_order_unverified: ["이전 工单 확인 필요", "需核验前日工单"], current_order_not_dispatched: ["당일 工单 下发 필요", "当日工单尚未下发"],
  earlier_sequence_running: ["앞 순번 작업 중", "前序任务运行中"], lifecycle_readback_required: ["결과 재확인 필요", "需复查执行结果"],
  tracking_stale: ["최신 추적 확인 필요", "需更新跟踪记录"], tracking_version_changed: ["변경된 工单 재확인 필요", "需复查变更后的工单"],
  tracking_schema_unavailable: ["추적 기록 조회 불가", "暂无法读取跟踪记录"],
  previous_close_failed: ["이전 工单 마감 실패", "前序工单关闭失败"],
  close_rejected: ["MES가 工单 마감을 거절함", "MES 拒绝关闭工单"],
  previous_task_active: ["이전 任务 실행·중지 중", "前序任务仍在运行或暂停"],
  report_sync_pending: ["报工 동기화 대기", "等待报工同步"],
  late_progress_report: ["마감 후 报工", "完工后报工"],
  material_input_review_required: ["투입 기록 확인 필요", "需核对投料记录"],
  material_input_required: ["필수 원료 투입 필요", "存在必投物料未投料"],
  mes_confirmation_required: ["MES 약관리 확인 필요", "需在 MES 确认弱管控"],
  zero_report_force_finished: ["0 수량 강제 完工", "零报工强制完工"],
  approved_force_finished: ["승인한 강제 完工 확인", "已核验批准的强制完工"],
  report_quantity_changed: ["报工 수량 변경 · 재확인 필요", "报工数量已变更，请复查"],
  auto_start_disabled: ["자동 开工 끔 · 报工 전 开工 필요", "关闭自动开工，报工前须开工"],
  cancelled: ["任务 취소 확인", "任务取消已核验"],
  resumed: ["任务 재개 확인", "任务继续已核验"],
  previous_order_open: ["이전 工单 마감 대기", "前序工单待关闭"],
};
/** A current-day open order is not overdue when reviewing tomorrow's plan. */
export function lifecycleBacklogNeedsAttention(row: LifecycleBacklogRow, currentBusinessDate: string): boolean {
  return row.business_date < currentBusinessDate
    || !["previous_order_open", "report_sync_pending"].includes(row.reason_code);
}
export function lifecycleLabel(code: string | null | undefined, zh: boolean) {
  return code && lifecycleLabels[code] ? lifecycleLabels[code][zh ? 1 : 0] : "—";
}
export function lifecycleQuantity(value: unknown, zh: boolean) {
  if (typeof value !== "string" || !/^\d+(?:\.\d+)?$/.test(value) || !Number.isFinite(Number(value))) return "—";
  return Number(value).toLocaleString(zh ? "zh-CN" : "ko-KR", { maximumFractionDigits: 2 });
}
export function lifecycleFence(scope: LifecycleScope, intent: LifecycleIntent) {
  return [scope.date, scope.plan_type, intent.action, intent.key || intent.order_uid || intent.action_uid || ""].join(":");
}
export function validLifecycleScope(scope: LifecycleScope) {
  return /^\d{4}-\d{2}-\d{2}$/.test(scope.date) && ["injection", "machining"].includes(scope.plan_type);
}
export function isNextLifecycleDay(date: string, current: string) {
  if (!isDate(date) || !isDate(current)) return false;
  const stamp = Date.parse(`${current}T00:00:00Z`);
  return Number.isFinite(stamp) && new Date(stamp).toISOString().slice(0, 10) === current
    && new Date(stamp + 86_400_000).toISOString().slice(0, 10) === date;
}
export function canRunLifecycle(data: LifecycleData, scope: LifecycleScope, intent: LifecycleIntent) {
  if (data.business_date !== scope.date) return false;
  if (intent.action === "recheck") return !!intent.action_uid;
  if (!data.can_operate || !data.write_enabled) return false;
  const current = data.current_business_date === scope.date;
  if (intent.action === "apply_change") {
    const nextDay = data.next_day_changes_enabled === true && isNextLifecycleDay(scope.date, data.current_business_date);
    return (current || nextDay) && data.changes.some(row => row.key === intent.key && row.can_execute && !row.blockers.length
      && (!intent.order_uid || row.order_uid === intent.order_uid));
  }
  if (!current) return false;
  if (intent.action === "shift") return data.task_actions_enabled && data.shift.machines.some(row => row.key === intent.key
    && row.machine_name === intent.machine_name && row.can_execute && !row.blockers.length);
  if (intent.action === "approve_removed") return data.task_actions_enabled && !!intent.key && !!intent.action_uid
    && data.changes.some(row => row.kind === "removed" && row.order_uid === intent.order_uid
      && row.review?.reason_code === "reported_removed_order"
      && row.review.key === intent.key && row.review.action_uid === intent.action_uid);
  if (intent.action === "approve_finish") return data.task_actions_enabled && !!intent.key && !!intent.action_uid
    && !!data.backlog?.rows.some(row => row.order_uid === intent.order_uid && row.business_date < data.current_business_date
      && row.review?.reason_code === "material_input_review_required"
      && row.review.key === intent.key && row.review.action_uid === intent.action_uid);
  return data.task_actions_enabled && data.rows.some(row => row.order_uid === intent.order_uid && row.can_start
    && typeof row.start_key === "string" && !!row.start_key && row.start_key === intent.key);
}

const object = (value: unknown): Record<string, unknown> => value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : {};
const isDate = (value: unknown): value is string => typeof value === "string" && /^\d{4}-\d{2}-\d{2}$/.test(value);
const nonempty = (value: unknown): value is string => typeof value === "string" && !!value.trim();
const optionalText = (value: unknown) => typeof value === "string" ? value : null;
const positiveDecimal = (value: unknown): value is string =>
  typeof value === "string" && /^\d+(?:\.\d+)?$/.test(value) && /[1-9]/.test(value);

function parseReview<Reason extends LifecycleFinishReview["reason_code"] | LifecycleRemovedReview["reason_code"]>(
  value: unknown, reason: Reason,
) {
  const review = object(value);
  return nonempty(review.key) && nonempty(review.action_uid) && review.reason_code === reason
    && nonempty(review.task_code) && positiveDecimal(review.reported_quantity)
    ? { key: review.key, action_uid: review.action_uid, reason_code: reason,
      task_code: review.task_code, reported_quantity: review.reported_quantity } : null;
}

function parsePreparation(value: unknown): LifecyclePreparation | undefined {
  if (value === undefined) return undefined;
  const preparation = object(value);
  if (!isDate(preparation.business_date) || typeof preparation.warning_after !== "string"
    || !/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(preparation.warning_after)
    || !Array.isArray(preparation.rows)) throw Error("Invalid next-day preparation");
  const rows = preparation.rows.map((value): LifecyclePreparationRow => {
    const row = object(value);
    if (!nonempty(row.machine_name) || typeof row.part_no !== "string"
      || typeof row.sequence !== "number" || !Number.isSafeInteger(row.sequence) || row.sequence < 0) {
      throw Error("Invalid next-day preparation row");
    }
    return { machine_name: row.machine_name, sequence: row.sequence, part_no: row.part_no,
      work_order_code: optionalText(row.work_order_code), material_confirmed: row.material_confirmed === true,
      order_created: row.order_created === true, dispatch_confirmed: row.dispatch_confirmed === true,
      warning: row.warning === true, recovery_code: row.recovery_code === "plan_changed" ? "plan_changed" : null };
  });
  return { business_date: preparation.business_date, warning_after: preparation.warning_after, rows };
}

function parseBacklog(value: unknown): LifecycleBacklog | undefined {
  if (value === undefined) return undefined;
  const backlog = object(value);
  if (typeof backlog.count !== "number" || !Number.isSafeInteger(backlog.count) || backlog.count < 0
    || !Array.isArray(backlog.rows) || backlog.count < backlog.rows.length
    || (backlog.count === 0 ? backlog.oldest_date !== null : !isDate(backlog.oldest_date))) throw Error("Invalid lifecycle backlog");
  const rows = backlog.rows.map((value): LifecycleBacklogRow => {
    const row = object(value);
    if (!nonempty(row.order_uid) || !nonempty(row.work_order_code) || !isDate(row.business_date)
      || typeof row.machine_name !== "string" || typeof row.part_no !== "string" || !nonempty(row.reason_code)) {
      throw Error("Invalid lifecycle backlog order");
    }
    return { order_uid: row.order_uid, work_order_code: row.work_order_code, business_date: row.business_date,
      machine_name: row.machine_name, part_no: row.part_no, reason_code: row.reason_code,
      failed_reason: optionalText(row.failed_reason), action_uid: optionalText(row.action_uid),
      can_recheck: row.can_recheck === true, late_progress_report: row.late_progress_report === true,
      review: parseReview(row.review, "material_input_review_required") };
  });
  return { count: backlog.count, oldest_date: backlog.oldest_date as string | null, rows,
    truncated: backlog.truncated === true || rows.length < backlog.count };
}

export function parseLifecycleData(value: unknown): LifecycleData {
  const data = object(value), shift = object(data.shift);
  if (typeof data.business_date !== "string" || typeof data.current_business_date !== "string"
    || !Array.isArray(data.rows) || !Array.isArray(data.changes) || !Array.isArray(shift.machines)) throw Error("Invalid lifecycle snapshot");
  // Unknown stages are not promoted to a completed production state.
  const rows = data.rows.map((value): LifecycleRow => {
    const row = object(value);
    if (typeof row.uid !== "string" || typeof row.machine_name !== "string" || typeof row.part_no !== "string" || !Array.isArray(row.warnings)) throw Error("Invalid lifecycle row");
    const stageEvents = Array.isArray(row.stage_events) ? row.stage_events.flatMap(value => {
      const event = object(value);
      return ["created", "dispatched", "started", "finished", "closed"].includes(String(event.stage))
        && typeof event.confirmed_at === "string" && Number.isFinite(Date.parse(event.confirmed_at))
        ? [{ stage: event.stage, actor_name: optionalText(event.actor_name), confirmed_at: event.confirmed_at }] : [];
    }) : undefined;
    return { ...row, stage: LIFECYCLE_STAGES.includes(row.stage as LifecycleStage) ? row.stage : null,
      stage_events: stageEvents, actual_started_at: optionalText(row.actual_started_at), mes_id: optionalText(row.mes_id),
      can_start: row.can_start === true && LIFECYCLE_STAGES.includes(row.stage as LifecycleStage)
        && typeof row.start_key === "string" && !!row.start_key, can_recheck: row.can_recheck === true } as LifecycleRow;
  });
  for (const item of [...shift.machines, ...data.changes]) {
    const row = object(item);
    if (typeof row.key !== "string" || typeof row.machine_name !== "string" || !Array.isArray(row.blockers)) throw Error("Invalid lifecycle capability");
  }
  return { ...data, rows, backlog: parseBacklog(data.backlog),
    auto_start_enabled: typeof data.auto_start_enabled === "boolean" ? data.auto_start_enabled : undefined,
    next_day_changes_enabled: data.next_day_changes_enabled === true,
    next_day_preparation: parsePreparation(data.next_day_preparation),
    shift: { machines: shift.machines.map(value => {
      const machine = object(value);
      return { ...machine, can_execute: machine.can_execute === true,
        start_recovery_code: machine.start_recovery_code === "plan_changed" ? "plan_changed" : null };
    }) },
    changes: data.changes.map(value => {
      const change = object(value);
      return { ...change, can_execute: change.can_execute === true && ["quantity", "replace", "create", "removed"].includes(String(change.kind)),
        review: change.kind === "removed" && nonempty(change.order_uid) ? parseReview(change.review, "reported_removed_order") : null,
        can_recheck: change.can_recheck === true, action_uid: optionalText(change.action_uid) };
    }),
    can_operate: data.can_operate === true, write_enabled: data.write_enabled === true,
    task_actions_enabled: data.task_actions_enabled === true, automation_enabled: data.automation_enabled === true } as LifecycleData;
}
export function parseLifecycleResult(value: unknown): LifecycleResult {
  const data = object(value);
  if (!["confirmed", "blocked", "rejected", "uncertain", "complete", "review"].includes(String(data.state))
    || typeof data.code !== "string" || typeof data.more !== "boolean"
    || (data.action_uid !== null && typeof data.action_uid !== "string")) throw Error("Invalid lifecycle result");
  return { ...data, warnings: Array.isArray(data.warnings) ? data.warnings.filter(nonempty) : undefined } as LifecycleResult;
}
