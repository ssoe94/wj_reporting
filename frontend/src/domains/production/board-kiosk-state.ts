import type { BoardTone } from "./board-machine-status";
import type { RealtimeProgressRow } from "./realtime-progress";

export type KioskGroup = "running" | "preparing" | "stopped" | "completed" | "no_plan" | "unknown";
export type KioskReason = "running" | "warning" | "unplanned" | "overproducing" | "preparing"
  | "waiting" | "production_stopped" | "shot_issue" | "new_run_estimate"
  | "transition_review" | "completed" | "no_plan" | "stale";
type MachineEvidence = {
  tone: BoardTone;
  row?: Pick<RealtimeProgressRow, "hasPlan" | "isRunning" | "shotCount" | "lastShotAt" | "transition">;
};
export type KioskMachineState = { group: KioskGroup; reason: KioskReason; attention: boolean };

/** Presentation groups preserve the board's observed/inferred status distinction. */
export function getKioskMachineState({ tone, row }: MachineEvidence): KioskMachineState {
  if (tone === "stale" || !row) return { group: "unknown", reason: "stale", attention: true };
  if (tone === "transition_review") return { group: "unknown", reason: "transition_review", attention: true };
  if (tone === "stopped" && row.transition?.phase === "changeover"
    && row.transition.confirmation_status === "confirmed") {
    return { group: "preparing", reason: "preparing", attention: false };
  }
  if (row.isRunning) {
    const pendingNewRun = row.transition?.phase === "new_running" && row.transition.confirmation_status === "pending";
    const reason = tone === "shot_issue" ? "shot_issue"
      : !row.hasPlan ? "unplanned"
      : pendingNewRun ? "new_run_estimate"
      : tone === "warning" ? "warning"
      : tone === "overproducing" ? "overproducing" : "running";
    return { group: "running", reason, attention: reason !== "running" };
  }
  if (!row.hasPlan) return { group: "no_plan", reason: "no_plan", attention: false };
  if (tone === "completed") return { group: "completed", reason: "completed", attention: false };
  if (tone === "production_stopped" || row.shotCount > 0 || row.lastShotAt) {
    return { group: "stopped", reason: "production_stopped", attention: true };
  }
  // An unstarted plan is waiting evidence, not proof of physical setup activity.
  return { group: "preparing", reason: "waiting", attention: true };
}

export function groupKioskMachines<T extends MachineEvidence & { machineNumber: number }>(machines: T[]): Record<KioskGroup, T[]> {
  const groups: Record<KioskGroup, T[]> = { running: [], preparing: [], stopped: [], completed: [], no_plan: [], unknown: [] };
  for (const machine of [...machines].sort((a, b) => a.machineNumber - b.machineNumber)) {
    groups[getKioskMachineState(machine).group].push(machine);
  }
  return groups;
}
