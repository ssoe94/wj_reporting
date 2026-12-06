import { http } from "@/shared/api/http";
import { getAuthSessionSnapshot } from "@/domains/auth/auth-storage";
import { assertAuthSessionCurrent } from "@/domains/auth/auth-transition";
import { canRunLifecycle, lifecycleFence, parseLifecycleData, parseLifecycleResult, validLifecycleScope,
  type LifecycleScope, type LifecycleIntent, type LifecycleResult, type LifecycleData } from "./plan-lifecycle";

export async function getPlanLifecycle(scope: LifecycleScope, owner?: string | null) {
  if (!validLifecycleScope(scope)) throw Error("Invalid lifecycle scope");
  if (owner !== undefined) assertAuthSessionCurrent(owner);
  const { data } = await http.get("/production/plan-lifecycle/", { params: scope,
    ...(owner !== undefined ? { authSessionId: owner, skipAuthRefresh: true } : {}) });
  if (owner !== undefined) assertAuthSessionCurrent(owner);
  return parseLifecycleData(data);
}
export type LifecycleRun = { result: LifecycleResult | null; snapshot: LifecycleData | null; steps: number;
  warnings?: string[];
  stopped: boolean; uncertain: boolean; reason: "result" | "network" | "fenced" | "unavailable" | "limit" | "unchanged_key" };
const persistentNotices = new Set(["zero_report_force_finished", "approved_force_finished", "previous_close_failed", "auto_start_disabled"]);
/** A manual shift advances with a fresh server key after confirmation or a definite, nonblocking close rejection. */
export async function runPlanLifecycle(scope: LifecycleScope, initial: LifecycleIntent, reason: string,
  attempts: Set<string>, onStep?: (result: LifecycleResult, steps: number) => void): Promise<LifecycleRun> {
  const fixedScope = { ...scope }, intent = { ...initial }, owner = getAuthSessionSnapshot().id;
  if (!validLifecycleScope(fixedScope) || (intent.action !== "recheck" && (!reason.trim() || reason.trim().length > 200))) throw Error("Invalid lifecycle action");
  let result: LifecycleResult | null = null, snapshot: LifecycleData | null = null, steps = 0;
  const warnings = new Set<string>();
  let admitted = false;
  const finish = (why: LifecycleRun["reason"], uncertain = false): LifecycleRun => ({ result, snapshot, steps, warnings: [...warnings],
    stopped: why !== "result" || !result || !["confirmed", "complete"].includes(result.state), uncertain, reason: why });
  try {
    snapshot = await getPlanLifecycle(fixedScope, owner);
    for (let step = 0; step < 50; step += 1) {
      const fence = lifecycleFence(fixedScope, intent);
      if (intent.action !== "recheck" && attempts.has(fence)) return finish("fenced", true);
      if (!canRunLifecycle(snapshot, fixedScope, intent)) return finish("unavailable");
      assertAuthSessionCurrent(owner);
      if (intent.action !== "recheck") attempts.add(fence);
      admitted = true;
      const response = await http.post("/production/plan-lifecycle/", { ...fixedScope, ...intent,
        ...(intent.action === "recheck" ? {} : { reason: reason.trim() }) }, { authSessionId: owner, skipAuthRefresh: true });
      assertAuthSessionCurrent(owner);
      result = parseLifecycleResult(response.data); steps += 1;
      result.warnings?.forEach(code => warnings.add(code));
      if (persistentNotices.has(result.code)) warnings.add(result.code);
      onStep?.(result, steps);
      admitted = false;
      const closeRejected = result.state === "rejected" && result.code === "close_rejected"
        && result.warnings?.includes("previous_close_failed");
      if (!result.more || intent.action !== "shift" || (result.state !== "confirmed" && !closeRejected)) {
        snapshot = await getPlanLifecycle(fixedScope, owner);
        return finish("result", result.state === "uncertain");
      }
      snapshot = await getPlanLifecycle(fixedScope, owner);
      const next = snapshot.shift.machines.find(row => row.machine_name === intent.machine_name);
      if (!next) return finish("unavailable");
      if (next.key === intent.key) return finish("unchanged_key");
      intent.key = next.key;
    }
    return finish("limit");
  } catch {
    return finish("network", admitted);
  }
}
