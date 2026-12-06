import { http } from "@/shared/api/http";
import { getAuthSessionSnapshot } from "@/domains/auth/auth-storage";
import { assertAuthSessionCurrent } from "@/domains/auth/auth-transition";
import type { WorkflowData, WorkflowScope } from "./plan-workflow-api";
import { canSendPlanRequest, parsePlanRecheckResult, parsePlanSendResult, planSendBody, requestUid, splitPlanSelection,
  type PlanServiceResult } from "./plan-workflow-service";

export async function sendPlanRequests(scope: WorkflowScope, uids: readonly string[],
  ownerSession?: string | null, beforeRequest?: () => void) {
  const body = planSendBody(scope, uids);
  const session = ownerSession === undefined ? getAuthSessionSnapshot().id : ownerSession;
  assertAuthSessionCurrent(session);
  beforeRequest?.();
  const response = await http.post("/production/plan-workflow/", body, { authSessionId: session, skipAuthRefresh: true });
  assertAuthSessionCurrent(session);
  return parsePlanSendResult(response.data, uids);
}
export type PlanSelectionCallbacks = {
  beforeChunk?: (uids: readonly string[]) => void;
  onChunk?: (results: PlanServiceResult[], completed: number, total: number) => void;
};
export type PlanSelectionOutcome = { completed: number; total: number; attempted: number;
  uncertainUids: string[]; remainingUids: string[]; stopped: boolean; skippedKeys?: string[] };
/** One captured WJ owner, sequential bounded requests, no replay after ambiguity. */
export async function sendPlanSelection(scope: WorkflowScope, uids: readonly string[], callbacks: PlanSelectionCallbacks = {}, ownerSession?: string | null): Promise<PlanSelectionOutcome> {
  const chunks = splitPlanSelection(uids), selection = chunks.flat(), fixedScope = { ...scope };
  const session = ownerSession === undefined ? getAuthSessionSnapshot().id : ownerSession;
  let completed = 0, attempted = 0;
  for (const chunk of chunks) {
    let started = false;
    let results: PlanServiceResult[];
    try {
      results = await sendPlanRequests(fixedScope, chunk, session, () => {
        callbacks.beforeChunk?.([...chunk]);
        started = true; attempted += chunk.length;
      });
    } catch {
      return { completed, total: selection.length, attempted, uncertainUids: started ? [...chunk] : [],
        remainingUids: selection.slice(attempted), stopped: true };
    }
    completed += chunk.length;
    callbacks.onChunk?.(results, completed, selection.length);
  }
  return { completed, total: selection.length, attempted, uncertainUids: [], remainingUids: [], stopped: false };
}

/** Prepare one selected date, re-read server eligibility, then send under one owner. */
export async function prepareAndSendPlanDay(scope: WorkflowScope, keys: readonly string[],
  attempted: ReadonlySet<string>, callbacks: PlanSelectionCallbacks = {}): Promise<PlanSelectionOutcome> {
  if (scope.start !== scope.end || !keys.length || keys.length > 50 || new Set(keys).size !== keys.length
    || keys.some(key => typeof key !== "string" || !key || key.length > 200)) throw Error("Invalid daily plan selection");
  const fixedScope = { ...scope }, selectedKeys = [...keys], session = getAuthSessionSnapshot().id;
  assertAuthSessionCurrent(session);
  await http.post("/production/plan-workflow/", { ...fixedScope, action: "prepare", keys: selectedKeys },
    { authSessionId: session, skipAuthRefresh: true });
  assertAuthSessionCurrent(session);
  const response = await http.get<WorkflowData>("/production/plan-workflow/",
    { params: fixedScope, authSessionId: session, skipAuthRefresh: true });
  assertAuthSessionCurrent(session);
  const data = response.data;
  if (!Array.isArray(data?.preview) || !Array.isArray(data.requests) || !Array.isArray(data.rows)) throw Error("Invalid daily plan snapshot");
  const skippedKeys: string[] = [];
  const uids = selectedKeys.flatMap(key => {
    const group = data.preview.find(candidate => candidate.key === key);
    if (!group || group.members.length !== 1 || !data.rows.some(row => row.uid === group.members[0] && row.plan_date === fixedScope.start)) { skippedKeys.push(key); return []; }
    const request = data.requests.find(candidate => candidate.work_order_code === group.work_order_code && candidate.can_send === true);
    if (canSendPlanRequest(data, group, request, attempted) && request) return [request.uid];
    skippedKeys.push(key); return [];
  });
  if (!uids.length) return { completed: 0, total: selectedKeys.length, attempted: 0, uncertainUids: [], remainingUids: [], stopped: true, skippedKeys };
  return { ...await sendPlanSelection(fixedScope, uids, callbacks, session), skippedKeys };
}
export async function recheckPlanRequest(scope: WorkflowScope, uid: string) {
  if (!requestUid(uid)) throw Error("Invalid plan request");
  const session = getAuthSessionSnapshot().id;
  assertAuthSessionCurrent(session);
  const response = await http.post("/production/plan-workflow/", { ...scope, action: "recheck", request_uid: uid },
    { authSessionId: session, skipAuthRefresh: true });
  assertAuthSessionCurrent(session);
  return parsePlanRecheckResult(response.data, uid);
}
