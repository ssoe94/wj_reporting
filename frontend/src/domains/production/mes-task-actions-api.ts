import { http } from "@/shared/api/http";
import { getAuthSessionSnapshot } from "@/domains/auth/auth-storage";
import { assertAuthSessionCurrent } from "@/domains/auth/auth-transition";
import type { TaskActionKind } from "./injection-machine-board";

export type MesTaskActionItem = {
  action: TaskActionKind;
  task_id: string;
  task_code: string;
  machine_number: number;
  expected_status: 1 | 2 | 3;
  work_order_code: string;
  part_no: string;
};

export type MesTaskActionOutcome = "confirmed" | "rejected" | "uncertain" | "blocked";

export type MesTaskActionResult = {
  task_id: string;
  task_code: string;
  action: TaskActionKind;
  machine_number: number;
  work_order_code: string;
  part_no: string;
  status_before: number;
  status_after: number | null;
  outcome: MesTaskActionOutcome;
  reason: string;
  mes_code: number | null;
  mes_sub_code: string;
  mes_message: string;
  need_check: number | null;
};

export type MesTaskActionAvailability = { enabled: boolean; permitted: boolean; daily_order_machines: string[] };

export async function getMesTaskActionAvailability(signal?: AbortSignal) {
  const { data } = await http.get<MesTaskActionAvailability>("/production/mes-task-actions/", { signal });
  return { enabled: data?.enabled === true, permitted: data?.permitted === true,
    daily_order_machines: Array.isArray(data?.daily_order_machines) ? data.daily_order_machines.filter(value => typeof value === "string") : [] };
}

export function mesTaskActionFence(item: MesTaskActionItem) {
  return [item.task_id, item.work_order_code, item.action, item.expected_status].join(":");
}

export async function postMesTaskActions(items: MesTaskActionItem[], reason: string,
  owner = getAuthSessionSnapshot().id, attempts = new Set<string>()) {
  const fixed = items.map(item => ({ ...item }));
  if (!fixed.length || !reason.trim() || reason.trim().length > 200 || fixed.some(item => attempts.has(mesTaskActionFence(item)))) throw Error("Action already attempted or invalid");
  assertAuthSessionCurrent(owner);
  fixed.forEach(item => attempts.add(mesTaskActionFence(item)));
  const { data } = await http.post<{ request_id: string; results: MesTaskActionResult[] }>(
    "/production/mes-task-actions/",
    { items: fixed, reason: reason.trim() },
    { authSessionId: owner, skipAuthRefresh: true },
  );
  assertAuthSessionCurrent(owner);
  if (!Array.isArray(data?.results) || data.results.length !== fixed.length
    || new Set(data.results.map(row => row.task_id)).size !== fixed.length
    || fixed.some(item => !data.results.some(row => row.task_id === item.task_id && row.action === item.action
      && row.work_order_code === item.work_order_code && ["confirmed", "rejected", "uncertain", "blocked"].includes(row.outcome)))) throw new Error("Invalid action response");
  return data;
}
