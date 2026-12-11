import assert from "node:assert/strict";
import test from "node:test";
import { getKioskMachineState, groupKioskMachines } from "../src/domains/production/board-kiosk-state.ts";

const row = { hasPlan: true, isRunning: true, shotCount: 100, lastShotAt: "2026-12-11T10:00:00+08:00" };

test("stale evidence never becomes stopped or a minimal no-plan machine", () => {
  for (const hasPlan of [true, false]) {
    assert.deepEqual(getKioskMachineState({ tone: "stale", row: { ...row, hasPlan } }), {
      group: "unknown", reason: "stale", attention: true,
    });
  }
  assert.equal(getKioskMachineState({ tone: "idle" }).group, "unknown");
});

test("unplanned running stays a full production card and requires attention", () => {
  assert.deepEqual(getKioskMachineState({ tone: "unplanned", row: { ...row, hasPlan: false } }), {
    group: "running", reason: "unplanned", attention: true,
  });
  assert.deepEqual(getKioskMachineState({ tone: "idle", row: { ...row, hasPlan: false, isRunning: false } }), {
    group: "no_plan", reason: "no_plan", attention: false,
  });
});

test("confirmed setup, unconfirmed changeover, and unstarted plan have different reasons", () => {
  const changeover = { phase: "changeover" as const, confirmation_status: "confirmed" as const };
  assert.deepEqual(getKioskMachineState({ tone: "stopped", row: { ...row, transition: changeover } }), {
    group: "preparing", reason: "preparing", attention: false,
  });
  assert.deepEqual(getKioskMachineState({ tone: "transition_review", row: { ...row, transition: { ...changeover, confirmation_status: "pending" } } }), {
    group: "unknown", reason: "transition_review", attention: true,
  });
  assert.deepEqual(getKioskMachineState({ tone: "shot_issue", row: { ...row, isRunning: false, shotCount: 0, lastShotAt: null } }), {
    group: "preparing", reason: "waiting", attention: true,
  });
});

test("a stopped observed run is an estimate and completed plans remain distinct", () => {
  assert.deepEqual(getKioskMachineState({ tone: "production_stopped", row: { ...row, isRunning: false } }), {
    group: "stopped", reason: "production_stopped", attention: true,
  });
  assert.deepEqual(getKioskMachineState({ tone: "completed", row: { ...row, isRunning: false } }), {
    group: "completed", reason: "completed", attention: false,
  });
});

test("production warnings do not relabel an observed running machine as stopped", () => {
  for (const tone of ["running", "warning", "shot_issue", "overproducing"] as const) {
    const state = getKioskMachineState({ tone, row });
    assert.equal(state.group, "running");
    assert.equal(state.reason, tone);
    assert.equal(state.attention, tone !== "running");
  }
});

test("an inferred new run remains in production and requires field confirmation", () => {
  const transition = { phase: "new_running" as const, confirmation_status: "pending" as const };

  assert.deepEqual(getKioskMachineState({ tone: "running", row: { ...row, transition } }), {
    group: "running", reason: "new_run_estimate", attention: true,
  });
  assert.deepEqual(getKioskMachineState({ tone: "shot_issue", row: { ...row, transition } }), {
    group: "running", reason: "shot_issue", attention: true,
  });
  assert.deepEqual(getKioskMachineState({ tone: "running", row: { ...row, transition: { ...transition, confirmation_status: "confirmed" } } }), {
    group: "running", reason: "running", attention: false,
  });
});

test("grouping keeps every machine once and numeric order within each group", () => {
  const machines = Array.from({ length: 17 }, (_, i) => ({ machineNumber: 17 - i, tone: "running" as const, row }));
  const grouped = groupKioskMachines(machines);
  assert.deepEqual(grouped.running.map(item => item.machineNumber), Array.from({ length: 17 }, (_, i) => i + 1));
  assert.equal(Object.values(grouped).flat().length, 17);
  assert.equal(machines[0].machineNumber, 17);
});
