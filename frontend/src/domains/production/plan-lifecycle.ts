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
};
export type LifecycleMachine = { machine_name: string; key: string; can_execute: boolean; blockers: string[] };
export type LifecycleChange = { key: string; kind: "quantity" | "replace" | "create" | "removed";
  order_uid: string | null; plan_uid: string | null; machine_name: string; part_no: string;
  can_execute: boolean; blockers: string[] };
export type LifecycleData = { business_date: string; current_business_date: string;
  can_operate: boolean; write_enabled: boolean; task_actions_enabled: boolean; automation_enabled: boolean;
  rows: LifecycleRow[]; shift: { machines: LifecycleMachine[] }; changes: LifecycleChange[] };
export type LifecycleIntent = { action: "shift" | "apply_change" | "start" | "recheck";
  key?: string; machine_name?: string; order_uid?: string; action_uid?: string };
export type LifecycleResult = { state: "confirmed" | "blocked" | "rejected" | "uncertain" | "complete";
  code: string; action_uid: string | null; more: boolean };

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
  task_quantity_mismatch: ["작업 수량 불일치", "任务数量不一致"], observation_stale: ["최신 조회 필요", "需刷新观测"],
  observation_unavailable: ["관측값 없음", "无观测记录"], output_quantity_unverified: ["생산량 미확인", "产量未核验"],
  schedule_unverified: ["일정 미확인", "计划时间未核验"], qc_incomplete: ["검사 미완료", "检验未完成"],
  inbound_record_unverified: ["입고 기록 미확인", "入库记录未核验"], report_ids_truncated: ["보고 기록 추가 확인", "需核对完整报工记录"],
  plan_changed: ["계획 변경 확인 필요", "需核对计划变更"], material_confirmation: ["원료 확정 필요", "需确认原料"],
  reported_removed_order: ["삭제된 계획에 생산보고 있음", "已删除计划存在报工"], pilot_disabled: ["시범 설비 아님", "非试点设备"],
  task_actions_disabled: ["작업 실행 OFF", "任务操作关闭"], current_business_date_required: ["현재 업무일만 실행 가능", "仅可执行当前业务日"],
  previous_order_unverified: ["이전 工单 확인 필요", "需核验前日工单"], current_order_not_dispatched: ["당일 工单 下发 필요", "当日工单尚未下发"],
  earlier_sequence_running: ["앞 순번 작업 중", "前序任务运行中"], lifecycle_readback_required: ["결과 재확인 필요", "需复查执行结果"],
  tracking_stale: ["최신 추적 확인 필요", "需更新跟踪记录"], tracking_version_changed: ["변경된 工单 재확인 필요", "需复查变更后的工单"],
  tracking_schema_unavailable: ["추적 기록 조회 불가", "暂无法读取跟踪记录"],
};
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
export function canRunLifecycle(data: LifecycleData, scope: LifecycleScope, intent: LifecycleIntent) {
  if (data.business_date !== scope.date) return false;
  if (intent.action === "recheck") return !!intent.action_uid;
  if (!data.can_operate || !data.write_enabled || data.current_business_date !== scope.date) return false;
  if (intent.action === "shift") return data.task_actions_enabled && data.shift.machines.some(row => row.key === intent.key
    && row.machine_name === intent.machine_name && row.can_execute && !row.blockers.length);
  if (intent.action === "apply_change") return data.changes.some(row => row.key === intent.key && row.can_execute && !row.blockers.length);
  return data.task_actions_enabled && data.rows.some(row => row.order_uid === intent.order_uid && row.can_start
    && typeof row.start_key === "string" && !!row.start_key && row.start_key === intent.key);
}

const object = (value: unknown): Record<string, unknown> => value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : {};
export function parseLifecycleData(value: unknown): LifecycleData {
  const data = object(value), shift = object(data.shift);
  if (typeof data.business_date !== "string" || typeof data.current_business_date !== "string"
    || !Array.isArray(data.rows) || !Array.isArray(data.changes) || !Array.isArray(shift.machines)) throw Error("Invalid lifecycle snapshot");
  // Unknown stages are not promoted to a completed production state.
  const rows = data.rows.map((value): LifecycleRow => {
    const row = object(value);
    if (typeof row.uid !== "string" || typeof row.machine_name !== "string" || typeof row.part_no !== "string" || !Array.isArray(row.warnings)) throw Error("Invalid lifecycle row");
    return { ...row, stage: LIFECYCLE_STAGES.includes(row.stage as LifecycleStage) ? row.stage : null,
      can_start: row.can_start === true && LIFECYCLE_STAGES.includes(row.stage as LifecycleStage)
        && typeof row.start_key === "string" && !!row.start_key, can_recheck: row.can_recheck === true } as LifecycleRow;
  });
  for (const item of [...shift.machines, ...data.changes]) {
    const row = object(item);
    if (typeof row.key !== "string" || typeof row.machine_name !== "string" || !Array.isArray(row.blockers)) throw Error("Invalid lifecycle capability");
  }
  return { ...data, rows, shift: { machines: shift.machines.map(value => ({ ...object(value), can_execute: object(value).can_execute === true })) },
    changes: data.changes.map(value => ({ ...object(value), can_execute: object(value).can_execute === true
      && ["quantity", "replace", "create", "removed"].includes(String(object(value).kind)) })),
    can_operate: data.can_operate === true, write_enabled: data.write_enabled === true,
    task_actions_enabled: data.task_actions_enabled === true, automation_enabled: data.automation_enabled === true } as LifecycleData;
}
export function parseLifecycleResult(value: unknown): LifecycleResult {
  const data = object(value);
  if (!["confirmed", "blocked", "rejected", "uncertain", "complete"].includes(String(data.state))
    || typeof data.code !== "string" || typeof data.more !== "boolean"
    || (data.action_uid !== null && typeof data.action_uid !== "string")) throw Error("Invalid lifecycle result");
  return data as LifecycleResult;
}
