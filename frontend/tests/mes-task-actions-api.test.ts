import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import ts from "typescript";
import type * as Api from "../src/domains/production/mes-task-actions-api.ts";

const item: Api.MesTaskActionItem = { action: "start", task_id: "task-1", task_code: "SYNTHETIC-T1", machine_number: 1,
  expected_status: 1, work_order_code: "SYNTHETIC-WO", part_no: "P1" };
const response = { request_id: "SYNTHETIC-REQUEST", results: [{ ...item, outcome: "confirmed", status_before: 1, status_after: 2 }] };
function fixture() {
  const source = ts.transpileModule(readFileSync(new URL("../src/domains/production/mes-task-actions-api.ts", import.meta.url), "utf8"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText;
  let session = "SYNTHETIC-OWNER";
  let reply: unknown = response, beforeReply = () => {};
  const calls: { body: unknown; options: unknown }[] = [];
  const api = {} as typeof Api;
  const modules: Record<string, unknown> = {
    "@/domains/auth/auth-storage": { getAuthSessionSnapshot: () => ({ id: session }) },
    "@/domains/auth/auth-transition": { assertAuthSessionCurrent: (owner: string) => { if (owner !== session) throw Error("owner changed"); } },
    "@/shared/api/http": { http: { post: async (_path: string, body: unknown, options: unknown) => {
      calls.push({ body, options }); beforeReply(); if (reply instanceof Error) throw reply; return { data: reply };
    }, get: async () => ({ data: reply }) } },
  };
  new Function("require", "exports", source)((name: string) => { assert.ok(name in modules, name); return modules[name]; }, api);
  return { api, calls, setReply: (value: unknown) => { reply = value; }, setBeforeReply: (fn: () => void) => { beforeReply = fn; },
    replaceOwner: () => { session = "SYNTHETIC-OTHER"; } };
}
test("task writes capture one owner, bypass auth refresh and retain a fence across a remounted dialog", async () => {
  const f = fixture(), attempts = new Set<string>();
  await f.api.postMesTaskActions([item], "금형 교체 확인", "SYNTHETIC-OWNER", attempts);
  assert.deepEqual(f.calls[0].options, { authSessionId: "SYNTHETIC-OWNER", skipAuthRefresh: true });
  await assert.rejects(f.api.postMesTaskActions([item], "동일 작업", "SYNTHETIC-OWNER", attempts));
  assert.equal(f.calls.length, 1);
});
test("timeout and malformed task readback are not replayed", async () => {
  for (const reply of [Error("timeout"), {}, { results: [] }, { results: [{ ...response.results[0], outcome: "unknown" }] },
    { results: [{ ...response.results[0], work_order_code: "OTHER" }] }]) {
    const f = fixture(), attempts = new Set<string>(); f.setReply(reply);
    await assert.rejects(f.api.postMesTaskActions([item], "시작", "SYNTHETIC-OWNER", attempts));
    await assert.rejects(f.api.postMesTaskActions([item], "시작", "SYNTHETIC-OWNER", attempts));
    assert.equal(f.calls.length, 1);
  }
});
test("an owner replaced before submission sends nothing; an owner replaced in flight cannot accept the response", async () => {
  const before = fixture(); before.replaceOwner();
  await assert.rejects(before.api.postMesTaskActions([item], "시작", "SYNTHETIC-OWNER"));
  assert.equal(before.calls.length, 0);
  const during = fixture(), attempts = new Set<string>(); during.setBeforeReply(during.replaceOwner);
  await assert.rejects(during.api.postMesTaskActions([item], "시작", "SYNTHETIC-OWNER", attempts));
  assert.equal(during.calls.length, 1); assert.equal(attempts.size, 1);
});
test("availability fails closed when the pilot list is absent or malformed", async () => {
  const f = fixture(); f.setReply({ enabled: true, permitted: true });
  assert.deepEqual((await f.api.getMesTaskActionAvailability()).daily_order_machines, []);
  f.setReply({ enabled: true, permitted: true, daily_order_machines: ["850T-1", null, 2] });
  assert.deepEqual((await f.api.getMesTaskActionAvailability()).daily_order_machines, ["850T-1"]);
});

test("provider permission denial is preserved for task actions and never retried", async () => {
  for (const action of ["start", "close_work_order"] as const) {
    const f = fixture(), attempts = new Set<string>(), target = { ...item, action };
    f.setReply({ request_id: "SYNTHETIC-DENIED", results: [{ ...response.results[0], action,
      outcome: "rejected", reason: "permission_required", mes_code: 3500060, mes_message: "SYNTHETIC raw provider denial" }] });
    const denied = await f.api.postMesTaskActions([target], "현장 확인", "SYNTHETIC-OWNER", attempts);
    assert.equal(denied.results[0].reason, "permission_required");
    await assert.rejects(f.api.postMesTaskActions([target], "현장 확인", "SYNTHETIC-OWNER", attempts));
    assert.equal(f.calls.length, 1);
  }
});
