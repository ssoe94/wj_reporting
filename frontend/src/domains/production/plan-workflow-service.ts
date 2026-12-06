import type { WorkflowData, WorkflowGroup, WorkflowRequest, WorkflowRow, WorkflowScope } from "./plan-workflow-api";

export type PlanWorkflowStage = "plan" | "materials" | "issue" | "review" | "created";
/** Business queue only; never grants permissions or substitutes for send eligibility. */
export function planWorkflowStage(group: WorkflowGroup, rows: WorkflowRow[], state: string | null,
  mesId: string | null, dispatchState?: string): PlanWorkflowStage {
  if (group.blockers.some(code => ["missing_part", "plan_quantity_review", "work_target_changed_review"].includes(code))
    || rows.some(row => !row.part_no || row.quantity_valid === false)) return "plan";
  if (group.blockers.includes("material_confirmation") || rows.some(row => !row.approval)) return "materials";
  if (!rows.length || group.blockers.some(code => code !== "mes_observation_incomplete")
    || (state && ["checking", "sending", "uncertain", "readback_pending", "review", "failed", "blocked"].includes(state))) return "review";
  if (dispatchState && dispatchState !== "confirmed" && (mesId || state && ["created", "already_exists", "confirmed"].includes(state))) return "review";
  if (mesId && state && ["created", "already_exists", "confirmed"].includes(state)) return "created";
  if (mesId || group.blockers.length) return "review";
  return "issue";
}

export function planConfirmationTime(value: string): string {
  const time = new Date(value);
  if (!Number.isFinite(time.getTime())) return "—";
  return new Intl.DateTimeFormat("sv-SE", { timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit",
    day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false }).format(time);
}

/** The exclusive 08:00 finish belongs to the following day, not a second plan day. */
export function planDateLabel(group: Pick<WorkflowGroup, "planned_start" | "planned_end">, zh: boolean): string {
  const start = planConfirmationTime(group.planned_start).slice(0, 10);
  const finish = new Date(group.planned_end);
  if (start === "—" || !Number.isFinite(finish.getTime())) return "—";
  const last = planConfirmationTime(new Date(finish.getTime() - 86_400_000).toISOString()).slice(0, 10);
  const short = (date: string) => date.slice(5).replace("-", "/");
  return `${short(start)}${start === last ? "" : `–${short(last)}`} ${zh ? "计划" : "계획"}`;
}

export function planPeriodTitle(group: Pick<WorkflowGroup, "planned_start" | "planned_end">): string {
  return `${planConfirmationTime(group.planned_start)} → ${planConfirmationTime(group.planned_end)} (Asia/Shanghai)`;
}

export const PLAN_CREATE_BATCH_LIMIT = 50;
export const PLAN_CREATE_REQUEST_LIMIT = 3;
export function requestUid(value: unknown): value is string {
  return typeof value === "string" && /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value);
}
/** MES integers are returned as decimal strings; never repair a rounded number. */
export function safeMesId(value: unknown): string | null {
  return typeof value === "string" && /^[1-9][0-9]{0,19}$/.test(value) ? value : null;
}
/** A confirmed creation may continue with its first dispatch; this never retries creation. */
export function canResumePlanDispatch(request: WorkflowRequest | undefined): boolean {
  return !!request && requestUid(request.uid) && request.operation === "create" && request.can_send === true
    && ["created", "already_exists"].includes(request.state) && !!safeMesId(request.mes_id)
    && ["not_sent", "blocked"].includes(request.dispatch_state || "") && request.dispatch_attempt === 0
    && request.blockers.length === 0 && !request.dispatch_blockers?.includes("permission_required");
}
export function canSendPlanRequest(data: WorkflowData, group: WorkflowGroup, request: WorkflowRequest | undefined,
  attempted: ReadonlySet<string>): boolean {
  if (data.write_enabled !== true || data.can_edit !== true || group.blockers.length || !group.part_no.trim()
    || data.daily_order_machines !== undefined && !data.daily_order_machines.includes(group.machine_name)
    || !["create", "prepare", "unchanged"].includes(group.operation)
    || !request || !requestUid(request.uid) || request.can_send !== true || request.operation !== "create"
    || request.blockers.length || attempted.has(request.uid)) return false;
  if (canResumePlanDispatch(request)) {
    const day = planConfirmationTime(group.planned_start).slice(0, 10);
    return group.members.length === 1 && data.rows.some(row => row.uid === group.members[0] && row.plan_date === day
      && row.part_no === group.part_no && row.machine_name === group.machine_name && row.quantity_valid !== false && !!row.approval)
      && new Date(group.planned_end).getTime() - new Date(group.planned_start).getTime() === 86_400_000
      && (!group.mes_id || group.mes_id === request.mes_id);
  }
  return !group.mes_id && request.attempt === 0 && ["disabled", "prepared", "failed"].includes(request.state)
    && (request.mes_id == null || request.mes_id === "");
}
/** Only a fresh server snapshot may release preflight ambiguity or advance to first dispatch. */
export function canReleasePlanSendAttempt(request: WorkflowRequest): boolean {
  return canResumePlanDispatch(request) || (requestUid(request.uid) && request.state === "failed" && request.attempt === 0
    && request.can_send === true && request.operation === "create" && request.blockers.length === 0
    && (request.mes_id == null || request.mes_id === ""));
}
export function canRecheckPlanRequest(request: WorkflowRequest | undefined): boolean {
  return !!request && requestUid(request.uid) && request.can_recheck === true;
}
export function planRequestState(request: WorkflowRequest | undefined): string | null {
  if (!request) return null;
  const result = request.last_result;
  if (request.state === "created") return "created";
  if (request.state === "already_exists") return "already_exists";
  if (request.state === "confirmed") {
    if (result?.outcome === "already_exists") return "already_exists";
    if (result?.outcome === "created") return "created";
    return "confirmed";
  }
  return request.state;
}
export type PlanDispatchState = "confirmed" | "rejected" | "uncertain" | "not_sent" | "blocked";
export type PlanServiceResult = { uid: string; code: string; state: string; mes_id: string | null; blockers: string[];
  dispatch_state?: PlanDispatchState; dispatch_attempt?: number; dispatch_blockers?: string[] };
export function parsePlanSendResult(value: unknown, requested: readonly string[]): PlanServiceResult[] {
  const results = (value as { results?: unknown } | null)?.results;
  if (!Array.isArray(results) || results.length !== requested.length) throw Error("Incomplete plan send response");
  const expected = new Set(requested), seen = new Set<string>();
  return results.map(row => {
    const code = row?.work_order_code ?? row?.code ?? (row?.state === "blocked" ? "" : undefined);
    if (!row || !requestUid(row.uid) || !expected.has(row.uid) || seen.has(row.uid)
      || typeof code !== "string" || code.length > 160
      || !["created", "already_exists", "uncertain", "readback_pending", "review", "failed", "rejected", "blocked", "checking", "sending"].includes(row.state)
      || !Array.isArray(row.blockers) || row.blockers.some((code: unknown) => typeof code !== "string" || !/^[a-z][a-z0-9_]{0,79}$/.test(code))
      || (row.dispatch_state !== undefined && !["confirmed", "rejected", "uncertain", "not_sent", "blocked"].includes(row.dispatch_state))
      || (row.dispatch_attempt !== undefined && (!Number.isInteger(row.dispatch_attempt) || row.dispatch_attempt < 0))
      || (row.dispatch_blockers !== undefined && (!Array.isArray(row.dispatch_blockers)
        || row.dispatch_blockers.some((code: unknown) => typeof code !== "string" || !/^[a-z][a-z0-9_]{0,79}$/.test(code))))
      || (row.mes_id !== null && row.mes_id !== undefined && row.mes_id !== "" && !safeMesId(row.mes_id))) throw Error("Invalid plan send response");
    seen.add(row.uid);
    return { uid: row.uid, code, state: row.state, mes_id: safeMesId(row.mes_id), blockers: [...row.blockers],
      ...(row.dispatch_state !== undefined ? { dispatch_state: row.dispatch_state } : {}),
      ...(row.dispatch_attempt !== undefined ? { dispatch_attempt: row.dispatch_attempt } : {}),
      ...(row.dispatch_blockers !== undefined ? { dispatch_blockers: [...row.dispatch_blockers] } : {}) };
  });
}
export function parsePlanRecheckResult(value: unknown, uid: string): PlanServiceResult {
  if (!value || typeof value !== "object" || Array.isArray(value)) throw Error("Invalid plan readback response");
  const row = value as Record<string, unknown>;
  return parsePlanSendResult({ results: [{ ...row, work_order_code: row.work_order_code ?? row.code ?? "" }] }, [uid])[0];
}
export function planSendBody(scope: WorkflowScope, uids: readonly string[]) {
  if (!uids.length || uids.length > PLAN_CREATE_REQUEST_LIMIT || !uids.every(requestUid)
    || new Set(uids.map(uid => uid.toLowerCase())).size !== uids.length)
    throw Error("Invalid selected plan requests");
  return { ...scope, action: "send", request_uids: [...uids] };
}
export function splitPlanSelection(uids: readonly string[]): string[][] {
  if (!uids.length || uids.length > PLAN_CREATE_BATCH_LIMIT || !uids.every(requestUid)
    || new Set(uids.map(uid => uid.toLowerCase())).size !== uids.length) throw Error("Invalid selected plan requests");
  const chunks: string[][] = [];
  for (let offset = 0; offset < uids.length; offset += PLAN_CREATE_REQUEST_LIMIT) chunks.push(uids.slice(offset, offset + PLAN_CREATE_REQUEST_LIMIT));
  return chunks;
}
