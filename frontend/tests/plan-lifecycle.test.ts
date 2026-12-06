import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import ts from "typescript";
import * as contract from "../src/domains/production/plan-lifecycle.ts";
import type * as Api from "../src/domains/production/plan-lifecycle-api.ts";

const scope: contract.LifecycleScope = { date: "2026-12-06", plan_type: "injection" };
const shift = { action: "shift", key: "stage-1", machine_name: "850T-1" } as const;
const snapshot = (key = "stage-1"): contract.LifecycleData => ({ business_date: scope.date, current_business_date: scope.date,
  can_operate: true, write_enabled: true, task_actions_enabled: true, automation_enabled: false,
  rows: [], changes: [], shift: { machines: [{ key, machine_name: "850T-1", can_execute: true, blockers: [] }] } });
const result = (patch: Partial<contract.LifecycleResult> = {}): contract.LifecycleResult => ({
  state: "confirmed", code: "observed", action_uid: "action-1", more: false, ...patch });
const pendingReview = (key = "force-review-1"): contract.LifecycleBacklog => ({
  count: 1, oldest_date: "2026-12-03", rows: [{
    order_uid: "order-1", work_order_code: "SYNTHETIC-WO", business_date: "2026-12-03", machine_name: "850T-1", part_no: "P1",
    reason_code: "material_input_review_required",
    review: { key, action_uid: "rejected-action-1", reason_code: "material_input_review_required", reported_quantity: "5", task_code: "TASK-1" },
  }],
});

function fixture() {
  const source = ts.transpileModule(readFileSync(new URL("../src/domains/production/plan-lifecycle-api.ts", import.meta.url), "utf8"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText;
  let owner = "SYNTHETIC-OWNER", snapshotReads = 0;
  const calls: { method: string; body: any; options: any }[] = [];
  const gets: unknown[] = [], posts: unknown[] = [];
  const api = {} as typeof Api;
  const modules: Record<string, unknown> = {
    "./plan-lifecycle": contract,
    "@/domains/auth/auth-storage": { getAuthSessionSnapshot: () => { snapshotReads++; return { id: owner }; } },
    "@/domains/auth/auth-transition": { assertAuthSessionCurrent: (value: string) => { if (value !== owner) throw Error("owner changed"); } },
    "@/shared/api/http": { http: {
      get: async (path: string, options: any) => { assert.equal(path, "/production/plan-lifecycle/"); calls.push({ method: "GET", body: null, options });
        const value = gets.shift(); if (value instanceof Error) throw value; return { data: value }; },
      post: async (path: string, body: any, options: any) => { assert.equal(path, "/production/plan-lifecycle/"); calls.push({ method: "POST", body, options });
        const value = posts.shift(); if (value instanceof Error) throw value; return { data: value }; },
    } },
  };
  new Function("require", "exports", source)((key: string) => { assert.ok(key in modules, key); return modules[key]; }, api);
  return { api, calls, gets, posts, replaceOwner: () => { owner = "SYNTHETIC-REPLACED"; }, get snapshotReads() { return snapshotReads; } };
}

test("manual shift rereads each confirmed stage and advances with only the new server key under one owner", async () => {
  const f = fixture(), attempts = new Set<string>();
  f.gets.push(snapshot(), snapshot("stage-2"), snapshot("stage-3"));
  f.posts.push(result({ more: true }), result({ state: "complete" }));
  const outcome = await f.api.runPlanLifecycle(scope, shift, "교대 확인", attempts);
  assert.equal(outcome.steps, 2); assert.equal(outcome.stopped, false);
  assert.deepEqual(f.calls.map(row => row.method), ["GET", "POST", "GET", "POST", "GET"]);
  assert.deepEqual(f.calls.filter(row => row.method === "POST").map(row => row.body.key), ["stage-1", "stage-2"]);
  f.calls.forEach(row => { assert.equal(row.options.authSessionId, "SYNTHETIC-OWNER"); assert.equal(row.options.skipAuthRefresh, true); });
  assert.equal(f.snapshotReads, 1); assert.equal(attempts.size, 2);
});

test("a timeout, malformed response or unknown state fences its key and does not replay on a second click", async () => {
  for (const response of [Error("timeout"), {}, result({ state: "NEW_STATE" as never })]) {
    const f = fixture(), attempts = new Set<string>(); f.gets.push(snapshot(), snapshot()); f.posts.push(response);
    const first = await f.api.runPlanLifecycle(scope, shift, "교대", attempts);
    assert.equal(first.uncertain, true); assert.equal(first.reason, "network");
    const second = await f.api.runPlanLifecycle(scope, shift, "교대", attempts);
    assert.equal(second.reason, "fenced"); assert.equal(f.calls.filter(row => row.method === "POST").length, 1);
  }
});

test("uncertain, rejected and blocked results stop even if more is true", async () => {
  for (const state of ["uncertain", "rejected", "blocked"] as const) {
    const f = fixture(); f.gets.push(snapshot(), snapshot("stage-2")); f.posts.push(result({ state, more: true }));
    const outcome = await f.api.runPlanLifecycle(scope, shift, "교대", new Set());
    assert.equal(outcome.stopped, true); assert.equal(f.calls.filter(row => row.method === "POST").length, 1);
  }
});

test("a definite prior close rejection can advance with a new key and remains visible after successful start", async () => {
  const f = fixture();
  f.gets.push(snapshot(), snapshot("stage-2"), snapshot("stage-3"));
  f.posts.push(result({state: "rejected", code: "close_rejected", more: true, warnings: ["previous_close_failed"]}),
    result({code: "started"}));
  const outcome = await f.api.runPlanLifecycle(scope, shift, "교대 확인", new Set());
  assert.equal(outcome.stopped, false);
  assert.equal(outcome.result?.code, "started");
  assert.deepEqual(outcome.warnings, ["previous_close_failed"]);
  assert.deepEqual(f.calls.filter(row => row.method === "POST").map(row => row.body.key), ["stage-1", "stage-2"]);

  for (const denial of [result({state: "rejected", code: "close_rejected", more: true}),
    result({state: "uncertain", code: "close_rejected", more: true, warnings: ["previous_close_failed"]}),
    result({state: "rejected", code: "material_input_review_required", more: true, warnings: ["previous_close_failed"]})]) {
    const blocked = fixture();
    blocked.gets.push(snapshot(), snapshot("stage-2"));
    blocked.posts.push(denial);
    assert.equal((await blocked.api.runPlanLifecycle(scope, shift, "교대 확인", new Set())).stopped, true);
    assert.equal(blocked.calls.filter(row => row.method === "POST").length, 1);
  }
});

test("human force approval sends only the reviewed task action and refuses a revoked or stale capability", async () => {
  const intent = { action: "approve_finish", order_uid: "order-1", action_uid: "rejected-action-1", key: "force-review-1" } as const;
  const f = fixture(), data = { ...snapshot(), backlog: pendingReview() };
  f.gets.push(data, data); f.posts.push(result({ more: true }));
  await f.api.runPlanLifecycle(scope, intent, "투입 기록 확인", new Set());
  assert.deepEqual(f.calls.filter(row => row.method === "POST").map(row => row.body), [{ ...scope, ...intent, reason: "투입 기록 확인" }]);
  for (const current of [{ ...data, backlog: pendingReview("new-key") }, { ...data, can_operate: false },
    { ...data, backlog: { ...pendingReview(), rows: [{ ...pendingReview().rows[0], review: null }] } }]) {
    const stale = fixture(); stale.gets.push(current);
    assert.equal((await stale.api.runPlanLifecycle(scope, intent, "투입 기록 확인", new Set())).reason, "unavailable");
    assert.equal(stale.calls.filter(row => row.method === "POST").length, 0);
  }
  const review = pendingReview(), row = review.rows[0];
  for (const patch of [{ reason_code: "mes_confirmation_required" }, { reported_quantity: "0.00" }, { task_code: null }]) {
    const malformed = contract.parseLifecycleData({ ...snapshot(), backlog: { ...review,
      rows: [{ ...row, review: { ...row.review, ...patch } }] } });
    assert.equal(malformed.backlog?.rows[0].review, null);
  }
});

test("permission denial at preflight, write or readback stays distinct and stops shift without retry", async () => {
  for (const state of ["blocked", "rejected", "uncertain"] as const) {
    const f = fixture(), attempts = new Set<string>(); f.gets.push(snapshot(), snapshot(), snapshot());
    f.posts.push(result({ state, code: "permission_required", more: true }));
    const outcome = await f.api.runPlanLifecycle(scope, shift, "교대 확인", attempts);
    assert.equal(outcome.result?.code, "permission_required"); assert.equal(outcome.result?.state, state);
    assert.equal(outcome.stopped, true); assert.equal(f.calls.filter(row => row.method === "POST").length, 1);
    assert.equal((await f.api.runPlanLifecycle(scope, shift, "교대 확인", attempts)).reason, "fenced");
    assert.equal(f.calls.filter(row => row.method === "POST").length, 1);
  }
});

test("unchanged key and changed owner each stop before a second write", async () => {
  const same = fixture(); same.gets.push(snapshot(), snapshot()); same.posts.push(result({ more: true }));
  assert.equal((await same.api.runPlanLifecycle(scope, shift, "교대", new Set())).reason, "unchanged_key");
  const changed = fixture(); changed.gets.push(snapshot()); changed.posts.push(result({ more: true }));
  const outcome = await changed.api.runPlanLifecycle(scope, shift, "교대", new Set(), changed.replaceOwner);
  assert.equal(outcome.reason, "network"); assert.equal(changed.calls.filter(row => row.method === "POST").length, 1);
  assert.equal(changed.snapshotReads, 1);
});

test("shift stops at fifty steps and never runs an unbounded continuation", async () => {
  const f = fixture(); for (let i = 1; i <= 51; i++) f.gets.push(snapshot(`stage-${i}`));
  for (let i = 0; i < 50; i++) f.posts.push(result({ more: true }));
  const outcome = await f.api.runPlanLifecycle(scope, shift, "교대", new Set());
  assert.equal(outcome.reason, "limit"); assert.equal(outcome.steps, 50);
  assert.equal(f.calls.filter(row => row.method === "POST").length, 50);
});

test("future dates, disabled pilot and stale change keys cause zero writes", async () => {
  for (const data of [{ ...snapshot(), current_business_date: "2026-12-05" }, { ...snapshot(), write_enabled: false },
    { ...snapshot(), task_actions_enabled: false }, { ...snapshot(), can_operate: false }, snapshot("replaced-key")]) {
    const f = fixture(); f.gets.push(data);
    assert.equal((await f.api.runPlanLifecycle(scope, shift, "교대", new Set())).reason, "unavailable");
    assert.equal(f.calls.filter(row => row.method === "POST").length, 0);
  }
});

test("a selected plan change performs one action only; read-only recheck sends no reason or shift continuation", async () => {
  const f = fixture(), data = snapshot(); data.changes = [{ key: "change-1", kind: "quantity", machine_name: "850T-1", part_no: "P1", order_uid: "o1", plan_uid: "p1", can_execute: true, blockers: [] }];
  f.gets.push(data, data); f.posts.push(result({ more: true }));
  assert.equal((await f.api.runPlanLifecycle(scope, { action: "apply_change", key: "change-1" }, "수량 변경", new Set())).steps, 1);
  const read = fixture(); read.gets.push({ ...snapshot(), write_enabled: false }, snapshot()); read.posts.push(result({ more: true }));
  await read.api.runPlanLifecycle(scope, { action: "recheck", action_uid: "action-1" }, "", new Set());
  const post = read.calls.find(row => row.method === "POST")!;
  assert.deepEqual(post.body, { ...scope, action: "recheck", action_uid: "action-1" });
  assert.equal(read.calls.filter(row => row.method === "POST").length, 1);
});

test("unknown metrics and lifecycle stages stay unknown, while actual zero remains zero", () => {
  for (const value of [null, undefined, "", "NaN", "-1", "1e400", 0]) assert.equal(contract.lifecycleQuantity(value, false), "—");
  assert.equal(contract.lifecycleQuantity("0", false), "0"); assert.equal(contract.lifecycleQuantity("1200.5", true), "1,200.5");
  assert.equal(contract.lifecycleLabel("new_server_stage", false), "—");
  const data = contract.parseLifecycleData({ ...snapshot(), rows: [{ uid: "row-1", machine_name: "850T-1", part_no: "P1", stage: "unrecognized", can_start: "true", warnings: [] }] });
  assert.equal(data.rows[0].stage, null); assert.equal(data.rows[0].can_start, false);
  const caps = contract.parseLifecycleData({ ...snapshot(), shift: { machines: [{ ...snapshot().shift.machines[0], can_execute: "true" }] } });
  assert.equal(caps.shift.machines[0].can_execute, false);
});

test("start requires the latest server key and capability; an old key never sends", async () => {
  const data = snapshot(); data.rows = [{ uid: "row-1", order_uid: "order-1", plan_uid: "plan-1", work_order_code: "SYNTHETIC-WO",
    machine_name: "850T-1", sequence: 1, part_no: "P1", stage: "dispatched", reported_quantity: null, inbound_quantity: null,
    estimated_quantity: null, first_qc: null, patrol: null, warnings: [], observed_at: null, can_start: true,
    can_recheck: false, action_uid: null, start_key: "start-current" }];
  const stale = fixture(); stale.gets.push(data);
  await stale.api.runPlanLifecycle(scope, { action: "start", order_uid: "order-1", key: "start-old" }, "금형 교체", new Set());
  assert.equal(stale.calls.filter(row => row.method === "POST").length, 0);
  const f = fixture(); f.gets.push(data, data); f.posts.push(result());
  const intent = { action: "start", order_uid: "order-1", key: "start-current" } as const;
  await f.api.runPlanLifecycle(scope, intent, "금형 교체", new Set());
  assert.deepEqual(f.calls.find(row => row.method === "POST")!.body, { ...scope, ...intent, reason: "금형 교체" });
});

const removed = (key: string, order = "removed-order"): contract.LifecycleChange => ({
  key, kind: "removed", order_uid: order, plan_uid: null, machine_name: "850T-1", part_no: "P1",
  can_execute: true, blockers: [],
});
const changed = (...changes: contract.LifecycleChange[]) => ({ ...snapshot(), changes });

test("removed change advances only a confirmed stage with a fresh key on the same order", async () => {
  const f = fixture();
  f.gets.push(changed(removed("cancel")), changed(removed("other", "unrelated"), removed("close")), changed());
  f.posts.push(result({ more: true, code: "cancelled" }), result({ code: "closed" }));
  const outcome = await f.api.runPlanLifecycle(scope, {action: "apply_change", key: "cancel"}, "마감 확인", new Set());
  assert.equal(outcome.steps, 2);
  assert.deepEqual(f.calls.filter(row => row.method === "POST").map(row => row.body.key), ["cancel", "close"]);

  for (const next of [changed(removed("other", "unrelated")), changed({ ...removed("new"), kind: "quantity" }), changed(removed("cancel"))]) {
    const blocked = fixture();
    blocked.gets.push(changed(removed("cancel")), next);
    blocked.posts.push(result({ more: true }));
    assert.equal((await blocked.api.runPlanLifecycle(scope, {action: "apply_change", key: "cancel"}, "마감", new Set())).stopped, true);
    assert.equal(blocked.calls.filter(row => row.method === "POST").length, 1);
  }

  const uncertain = fixture();
  uncertain.gets.push(changed(removed("resume")), changed(removed("finish")));
  uncertain.posts.push(result({ state: "uncertain", more: true }));
  assert.equal((await uncertain.api.runPlanLifecycle(scope, {action: "apply_change", key: "resume"}, "마감", new Set())).uncertain, true);
  assert.equal(uncertain.calls.filter(row => row.method === "POST").length, 1);
});

test("reported removal approval requires its own target capability and sends only one step", async () => {
  const change: contract.LifecycleChange = { ...removed("change"), can_execute: false, blockers: ["reported_removed_order"],
    review: { key: "review", action_uid: "approval-action", task_code: "TASK", reason_code: "reported_removed_order", reported_quantity: "0.005" } };
  const intent = { action: "approve_removed", key: "review", order_uid: change.order_uid!, action_uid: "approval-action" } as const;
  const f = fixture();
  f.gets.push(changed(change), changed(removed("close"))); f.posts.push(result({ more: true }));
  const outcome = await f.api.runPlanLifecycle(scope, intent, "실적 확인", new Set());
  assert.equal(outcome.steps, 1);
  assert.deepEqual(f.calls.filter(row => row.method === "POST").map(row => row.body), [{ ...scope, ...intent, reason: "실적 확인" }]);
  for (const falseIntent of [{ ...intent, order_uid: "elsewhere" }, { ...intent, action_uid: "stale" }]) {
    const denied = fixture(); denied.gets.push(changed(change));
    assert.equal((await denied.api.runPlanLifecycle(scope, falseIntent, "실적 확인", new Set())).reason, "unavailable");
    assert.equal(denied.calls.filter(row => row.method === "POST").length, 0);
  }
});

test("future write capabilities permit only an exact tomorrow change with the option enabled", async () => {
  const tomorrow = { ...scope, date: "2026-12-07" };
  const data = { ...changed({ ...removed("change-1"), kind: "quantity" }), business_date: tomorrow.date };
  const change = { action: "apply_change", key: "change-1" } as const;
  assert.equal(contract.canRunLifecycle(data, tomorrow, change), false);
  const on = { ...data, next_day_changes_enabled: true };
  assert.equal(contract.canRunLifecycle(on, tomorrow, shift), false);
  assert.equal(contract.canRunLifecycle(on, tomorrow, { action: "approve_removed", key: "change-1" }), false);
  assert.equal(contract.canRunLifecycle({ ...on, current_business_date: "2026-12-05" }, tomorrow, change), false);
  assert.equal(contract.canRunLifecycle({ ...on, changes: [{ ...on.changes[0], can_execute: false }] }, tomorrow, change), false);
  const f = fixture(); f.gets.push(on, on); f.posts.push(result());
  assert.equal((await f.api.runPlanLifecycle(tomorrow, change, "익일 수량 확인", new Set())).steps, 1);
  assert.equal(f.calls.find(row => row.method === "POST")?.body.date, tomorrow.date);
  assert.equal(contract.isNextLifecycleDay("2027-01-01", "2026-12-31"), true);
  assert.equal(contract.isNextLifecycleDay("2026-03-02", "2026-02-30"), false);
});

test("reported removal review is a known result and stops before any subsequent write", async () => {
  const f = fixture(), data = changed(removed("initial"));
  f.gets.push(data, changed({ ...removed("review-required"), can_execute: false, blockers: ["reported_removed_order"] }));
  f.posts.push(result({ state: "review", code: "reported_removed_order", action_uid: "review-action", more: true }));
  const outcome = await f.api.runPlanLifecycle(scope, { action: "apply_change", key: "initial" }, "마감", new Set());
  assert.equal(outcome.reason, "result");
  assert.equal(outcome.result?.state, "review");
  assert.equal(outcome.uncertain, false);
  assert.equal(f.calls.filter(row => row.method === "POST").length, 1);
});
