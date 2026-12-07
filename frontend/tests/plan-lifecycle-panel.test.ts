import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import ts from "typescript";
import * as contract from "../src/domains/production/plan-lifecycle.ts";
import type { LifecycleRun } from "../src/domains/production/plan-lifecycle-api.ts";

type Element = { type: unknown; props: Record<string, any> };
const nodes = (value: any): Element[] => Array.isArray(value) ? value.flatMap(nodes)
  : value?.props ? [value, ...nodes(value.props.children)] : [];
const text = (value: any): string => Array.isArray(value) ? value.map(text).join("")
  : value?.props ? text(value.props.children) : typeof value === "string" || typeof value === "number" ? String(value) : "";
const scope: contract.LifecycleScope = { date: "2026-12-06", plan_type: "injection" };
function snapshot(): contract.LifecycleData {
  return { business_date: scope.date, current_business_date: scope.date, can_operate: true, write_enabled: true,
    task_actions_enabled: true, automation_enabled: false,
    rows: contract.LIFECYCLE_STAGES.map((stage, index) => ({ uid: `row-${index}`, plan_uid: `plan-${index}`, order_uid: `order-${index}`,
      work_order_code: `SYNTHETIC-WO-${index}`, machine_name: "850T-1", sequence: index + 1, part_no: `P${index}`, stage,
      reported_quantity: index === 0 ? null : "0", inbound_quantity: index === 6 ? "100" : null, estimated_quantity: null,
      first_qc: index === 4 ? { state: "pending", result: null, done: 0, total: 1 } : null,
      patrol: index === 4 ? { done: 1, total: 3 } : null, warnings: index === 4 ? ["first_qc_pending"] : [], observed_at: null,
      can_start: index === 3, can_recheck: index === 2, action_uid: index === 2 ? "action-2" : null, start_key: `start-${index}` })),
    shift: { machines: [{ key: "shift-1", machine_name: "850T-1", can_execute: true, blockers: [] }] },
    changes: [{ key: "quantity-1", machine_name: "850T-1", part_no: "P2", kind: "quantity", plan_uid: "plan-2", order_uid: "order-2", can_execute: true, blockers: [] }] };
}
function fixture(attempts = new Set<string>()) {
  const source = ts.transpileModule(readFileSync(new URL("../src/domains/production/components/PlanLifecyclePanel.tsx", import.meta.url), "utf8"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX },
  }).outputText;
  const state: any[] = [], calls: { intent: contract.LifecycleIntent; reason: string }[] = [], pending: boolean[] = [];
  let index = 0, tree: Element, data = snapshot(), language = "ko", locked = false, fetching = false;
  let selectedPlanUid = "plan-3", projected: contract.LifecycleData | undefined;
  let resolve!: (value: LifecycleRun) => void;
  const api: Record<string, any> = {};
  const modules: Record<string, unknown> = {
    react: { useRef: (value: unknown) => { const slot = index++; return state[slot] ??= { current: value }; },
      useState: (value: unknown) => { const slot = index++; if (!(slot in state)) state[slot] = value;
        return [state[slot], (next: unknown) => { state[slot] = next; }]; } },
    "react/jsx-runtime": { jsx: (type: unknown, props: any) => ({ type, props }), jsxs: (type: unknown, props: any) => ({ type, props }) },
    "@tanstack/react-query": { useQuery: () => ({ data, isFetching: fetching, isError: false, isFetchedAfterMount: true }),
      useQueryClient: () => ({ invalidateQueries: async () => {} }) },
    "@/components/ui/button": { Button: "button" },
    "../plan-lifecycle": contract,
    "../plan-lifecycle-api": { getPlanLifecycle: () => { throw Error("Render must not call a provider"); },
      runPlanLifecycle: (_scope: unknown, intent: contract.LifecycleIntent, reason: string) => {
        calls.push({ intent, reason }); attempts.add(contract.lifecycleFence(scope, intent));
        return new Promise<LifecycleRun>(yes => { resolve = yes; });
      } },
  };
  new Function("require", "exports", source)((name: string) => { assert.ok(name in modules, name); return modules[name]; }, api);
  const render = () => { index = 0; tree = api.PlanLifecyclePanel({ scope, language, locked, attempts, selectedPlanUid,
    onPendingChange: (value: boolean) => pending.push(value),
    children: (value: contract.LifecycleData | undefined, detail: Element, manual: Element) => {
      projected = value;
      return { type: "fixture-board", props: { children: [manual, detail] } };
    },
  }); return tree; };
  const button = (label: string) => nodes(tree).find(node => node.type === "button" && text(node) === label)!;
  const field = (type: string) => nodes(tree).find(node => node.type === "input" && node.props.type === type)!;
  render();
  return { render, button, field, calls, pending, attempts, get tree() { return tree; },
    get projected() { return projected; },
    detail: () => nodes(tree).find(node => node.props.className === "plan-lifecycle__selected")!,
    select: (row: number) => { selectedPlanUid = `plan-${row}`; render(); },
    setData: (next: contract.LifecycleData) => { data = next; render(); },
    setLanguage: (value: string) => { language = value; render(); },
    setLocked: (value: boolean) => { locked = value; render(); },
    setFetching: (value: boolean) => { fetching = value; render(); },
    acknowledge: () => {
      nodes(tree).find(node => node.type === "input" && !node.props.type)!.props.onChange({ target: { value: "현장 교대 확인" } }); render();
      field("checkbox").props.onChange({ target: { checked: true } }); render();
    }, resolve: (value: LifecycleRun) => resolve(value),
  };
}

test("selected detail retains every server stage and unknown versus zero without a duplicate tracking table", () => {
  const f = fixture();
  assert.equal(f.projected?.rows.length, contract.LIFECYCLE_STAGES.length);
  assert.equal(nodes(f.tree).some(node => node.type === "table"), false);
  contract.LIFECYCLE_STAGES.forEach((stage, index) => {
    f.select(index);
    assert.equal(nodes(f.tree).filter(node => node.props.className === "plan-lifecycle__selected").length, 1);
    assert.ok(text(f.detail()).includes(contract.lifecycleLabel(stage, false)));
  });
  f.select(0); assert.match(text(f.detail()), /보고 —/);
  f.select(1); assert.match(text(f.detail()), /보고 0/);
  f.select(6); assert.match(text(f.detail()), /工单 마감/); assert.doesNotMatch(text(f.detail()), /입고 확인 완료/);
  f.select(7); assert.match(text(f.detail()), /입고 확인 완료/);
  f.select(4); assert.match(text(f.detail()), /초품 검사 미완료/);
  assert.equal(f.calls.length, 0);
  f.setLanguage("zh"); assert.match(text(f.tree), /工单跟踪/); assert.match(text(f.detail()), /首检未完成/);
});

test("execution requires reason, explicit acknowledgement and an unlocked fresh view", () => {
  const f = fixture(); assert.equal(f.button("开工").props.disabled, true);
  f.acknowledge(); assert.equal(f.button("开工").props.disabled, false);
  f.setLocked(true); assert.equal(f.button("开工").props.disabled, true);
  f.setLocked(false); f.setFetching(true); assert.equal(f.button("开工").props.disabled, true);
  const readonly = snapshot(); readonly.write_enabled = false; f.setFetching(false); f.setData(readonly);
  assert.equal(f.button("开工").props.disabled, true);
  assert.equal(nodes(f.tree).some(node => node.type === "input"), false);
});

test("double gestures dispatch once and an uncertain action remains fenced across component remount", async () => {
  const f = fixture(); f.acknowledge(); const start = f.button("开工");
  const first = start.props.onClick(); start.props.onClick(); assert.equal(f.calls.length, 1);
  f.resolve({ result: { state: "uncertain", code: "lifecycle_readback_required", action_uid: "action-3", more: false },
    snapshot: snapshot(), steps: 1, stopped: true, uncertain: true, reason: "result" });
  await first; await new Promise(resolve => setImmediate(resolve)); f.render();
  assert.match(text(f.tree), /불확실/); assert.equal(f.button("开工").props.disabled, true);
  const remount = fixture(f.attempts); remount.acknowledge(); assert.equal(remount.button("开工").props.disabled, true);
  assert.deepEqual(f.pending, [true, false]);
});

test("shift selects one machine and a fresh key; a selection change clears acknowledgement", async () => {
  const f = fixture(); f.acknowledge();
  nodes(f.tree).find(node => node.type === "select" && node.props["aria-label"] === "교대 설비")!.props.onChange({ target: { value: "850T-1" } }); f.render();
  assert.equal(f.button("교대 실행").props.disabled, true); f.acknowledge();
  f.button("교대 실행").props.onClick();
  assert.deepEqual(f.calls[0].intent, { action: "shift", machine_name: "850T-1", key: "shift-1" });
  f.resolve({ result: { state: "complete", code: "shift_complete", action_uid: null, more: false }, snapshot: snapshot(), steps: 3, stopped: false, uncertain: false, reason: "result" });
  await new Promise(resolve => setImmediate(resolve)); f.render();
  assert.doesNotMatch(text(f.tree), /확인 필요 \(shift_complete\)/);
});

test("read-only recheck stays available with writes OFF and sends no write operation", () => {
  const f = fixture(), data = snapshot(); data.write_enabled = false; f.setData(data); f.select(2);
  const recheck = f.button("재확인"); assert.equal(recheck.props.disabled, false); recheck.props.onClick();
  assert.deepEqual(f.calls[0].intent, { action: "recheck", action_uid: "action-2" });
  assert.equal(f.calls[0].reason, "");
});

test("permission denial is visible in lifecycle result and row warning in both languages without resend", async () => {
  const f = fixture(); f.acknowledge(); f.button("开工").props.onClick();
  f.resolve({ result: { state: "rejected", code: "permission_required", action_uid: "action-permission", more: false },
    snapshot: snapshot(), steps: 1, stopped: true, uncertain: false, reason: "result" });
  await new Promise(resolve => setImmediate(resolve)); f.render();
  assert.match(text(f.tree), /MES 권한 필요/); assert.equal(f.button("开工").props.disabled, true);
  f.setLanguage("zh"); assert.match(text(f.tree), /需开通 MES 权限/); assert.equal(f.calls.length, 1);
  const data = snapshot(); data.rows[4].warnings = ["start_failed", "permission_required"];
  f.setData(data); f.select(4);
  const row = f.detail();
  assert.match(text(row), /需开通 MES 权限/); assert.equal(f.calls.length, 1);
});

test("unverified task status remains distinct while confirmed output quantities stay visible", () => {
  const f = fixture(), data = snapshot();
  data.rows[4].warnings = ["task_state_unverified"];
  data.rows[4].reported_quantity = "560"; data.rows[4].inbound_quantity = "400";
  f.setData(data); f.select(4);
  const rowText = () => text(f.detail());
  assert.match(rowText(), /작업 상태 미확인/); assert.match(rowText(), /560/); assert.match(rowText(), /400/);
  f.setLanguage("zh"); assert.match(rowText(), /任务状态未核验/); assert.equal(f.calls.length, 0);
});

test("only a fresh server start key with can_start releases a blocked action for another explicit click", () => {
  const attempts = new Set([contract.lifecycleFence(scope, { action: "start", order_uid: "order-3", key: "start-3" })]);
  const f = fixture(attempts); f.acknowledge(); assert.equal(f.button("开工").props.disabled, true);
  const fresh = snapshot(); fresh.rows[3].start_key = "start-after-readback"; f.setData(fresh);
  assert.equal(f.button("开工").props.disabled, false); assert.equal(f.calls.length, 0);
  fresh.rows[3].can_start = false; f.setData(fresh);
  assert.equal(nodes(f.tree).some(node => node.type === "button" && text(node) === "开工"), false);
});

const closureCases = [
  ["waiting_tasks_block_close", "대기 任务 남음 · 工单 마감 불가", "待执行任务未结束，工单不可关闭"],
  ["unfinished_tasks_block_close", "실행·중지 任务 남음 · 工单 마감 불가", "运行或暂停任务未结束，工单不可关闭"],
  ["task_closure_unverified", "전체 任务 상태 미확인 · 工单 마감 불가", "未核验全部任务状态，工单不可关闭"],
] as const;
test("each all-task closure blocker is prioritized over quantity warnings and explains later tasks in both languages", () => {
  for (const [code, ko, zh] of closureCases) {
    const f = fixture(), data = snapshot(); data.rows[4].warnings = ["counter_report_gap", code];
    f.setData(data); f.select(4);
    const warning = () => nodes(f.detail()).find(node => node.props.className === "plan-workflow__blocked")!;
    assert.equal(text(warning()), ko);
    assert.match(text(f.detail()), /보고·카운터 차이 큼/);
    assert.match(warning().props.title, /다음 순번.*모든 任务.*완료\(4\).*취소\(5\)/);
    f.setLanguage("zh"); assert.equal(text(warning()), zh);
    assert.match(warning().props.title, /全部任务（含后续顺序）.*已完工\(4\).*已取消\(5\)/);
    assert.equal(f.calls.length, 0);
  }
});
test("permission and closure blockers lead the tooltip without hiding either behind ordinary warnings", () => {
  const f = fixture(), data = snapshot();
  data.rows[4].warnings = ["counter_report_gap", "waiting_tasks_block_close", "permission_required"];
  f.setData(data); f.select(4);
  const warnings = nodes(f.detail()).filter(node => node.props.className === "plan-workflow__blocked");
  assert.equal(text(warnings[0]), "MES 권한 필요");
  assert.match(text(warnings[1]), /대기 任务 남음/);
  assert.match(text(warnings[2]), /보고·카운터 차이 큼/);
  assert.ok(warnings.every(node => typeof node.props.title === "string"));
});
test("shift closure denials show the exact reason and do not resubmit or claim a closed order", async () => {
  const denialCases = [...closureCases,
    ["task_finish_requires_review", "실행 중 任务만 完工 가능 · MES 상태 확인 필요", "仅执行中任务可完工，请核对 MES 状态"],
  ];
  for (const [code, ko, zh] of denialCases) {
    const f = fixture();
    nodes(f.tree).find(node => node.type === "select" && node.props["aria-label"] === "교대 설비")!
      .props.onChange({ target: { value: "850T-1" } }); f.render(); f.acknowledge();
    f.button("교대 실행").props.onClick();
    f.resolve({ result: { state: "blocked", code, action_uid: null, more: false }, snapshot: snapshot(),
      steps: 1, stopped: true, uncertain: false, reason: "result" });
    await new Promise(resolve => setImmediate(resolve)); f.render();
    const notice = () => nodes(f.tree).find(node => node.props.className === "plan-lifecycle__notice")!;
    assert.ok(text(notice()).includes(ko)); assert.equal(f.button("교대 실행").props.disabled, true);
    f.setLanguage("zh"); assert.ok(text(notice()).includes(zh)); assert.equal(f.calls.length, 1);
  }
});

test("previous open orders and their reasons remain visible with writes off, including late reports", () => {
  const f = fixture(), data = snapshot();
  data.write_enabled = false;
  data.rows[7].warnings = ["counter_report_gap", "late_progress_report"];
  data.backlog = { count: 2, oldest_date: "2026-12-02", rows: [{
    order_uid: "prior-02", work_order_code: "WO-02", business_date: "2026-12-02", machine_name: "850T-1",
    part_no: "P02", reason_code: "close_rejected", failed_reason: "需关闭前序任务",
  }, {
    order_uid: "prior-04", work_order_code: "WO-04", business_date: "2026-12-04", machine_name: "850T-1",
    part_no: "P04", reason_code: "report_sync_pending", late_progress_report: true,
  }] };
  f.setData(data);
  const backlog = () => text(nodes(f.tree).find(node => node.props.className === "plan-lifecycle__backlog"));
  assert.match(backlog(), /마감 안 된 이전 工单2건가장 오래된 날짜 2026-12-02/);
  assert.match(backlog(), /WO-02.*close_rejected需关闭前序任务.*WO-04.*报工 동기화 대기/);
  assert.match(backlog(), /마감 후 报工/);
  f.setLanguage("zh");
  assert.match(backlog(), /未关闭的前序工单2 单最早 2026-12-02/);
  assert.match(text(f.tree), /完工后报工/);
  assert.equal(f.calls.length, 0);
});

test("forced finish review requires a separate acknowledgement of the exact task before posting", async () => {
  const f = fixture(), data = snapshot();
  data.backlog = { count: 1, oldest_date: "2026-12-02", rows: [{
    order_uid: "prior-02", work_order_code: "WO-02", business_date: "2026-12-02", machine_name: "850T-1",
    part_no: "P02", reason_code: "material_input_review_required",
    review: { key: "approval-key", action_uid: "rejected-action", reason_code: "material_input_review_required",
      reported_quantity: "0.004", task_code: "TASK-02" },
  }] };
  f.setData(data); f.acknowledge();
  f.button("투입 기록 검토").props.onClick(); f.render();
  assert.match(text(f.tree), /TASK-02 · 报工 0\.004/);
  assert.equal(f.button("강제 完工 승인").props.disabled, true);
  const review = nodes(f.tree).find(node => node.props.className === "plan-lifecycle__review")!;
  nodes(review).find(node => node.type === "input")!.props.onChange({ target: { checked: true } });
  f.render();
  assert.equal(f.button("강제 完工 승인").props.disabled, false);
  f.button("강제 完工 승인").props.onClick();
  assert.deepEqual(f.calls[0].intent, {
    action: "approve_finish", order_uid: "prior-02", action_uid: "rejected-action", key: "approval-key",
  });
  f.resolve({ result: { state: "confirmed", code: "finished", action_uid: "force-result", more: false },
    snapshot: data, steps: 1, stopped: false, uncertain: false, reason: "result" });
  await new Promise(resolve => setImmediate(resolve));
  f.render();
  assert.equal(f.button("투입 기록 검토").props.disabled, true);
  assert.equal(f.calls.length, 1);
});

test("D+1 preparation and plan mismatch recovery stay visible with writes off in both languages", () => {
  const f = fixture(), data = snapshot(); data.write_enabled = false;
  data.next_day_preparation = { business_date: "2026-12-07", warning_after: "07:35", rows: [
    { machine_name: "850T-1", sequence: 0, part_no: "P-READY", work_order_code: "WO-0",
      material_confirmed: true, order_created: true, dispatch_confirmed: true, warning: false },
    { machine_name: "1400T-4", sequence: 1, part_no: "P-BLOCKED", work_order_code: null,
      material_confirmed: false, order_created: false, dispatch_confirmed: false, warning: true, recovery_code: "plan_changed" },
  ] };
  data.rows[3].sequence = 0;
  f.setData(contract.parseLifecycleData(data));
  const preparation = () => nodes(f.tree).find(node => node.props.className === "plan-lifecycle__preparation");
  const readiness = () => nodes(preparation()).filter(node => node.type === "li");
  assert.match(text(preparation()), /D\+1 준비2026-12-07.*07:35/);
  assert.match(text(readiness()[0]), /850T-1 · 0P-READY.*工单 생성 확인.*下发 확인/);
  assert.equal(f.projected?.rows[3].sequence, 0);
  assert.match(text(readiness()[1]), /P-BLOCKED.*원료 확정 대기.*08:00 开工 준비 미완료.*새 工单/);
  f.setLanguage("zh");
  assert.match(text(readiness()[0]), /850T-1 · 0P-READY/);
  assert.match(text(readiness()[1]), /待确认原料.*08:00 开工准备未完成.*创建并下发新工单/);
  assert.equal(f.calls.length, 0);
});

test("reported removal has a separate affirmative review even if ordinary change is blocked", async () => {
  const f = fixture(), data = snapshot();
  data.changes = [{ key: "change", kind: "removed", order_uid: "order-3", plan_uid: null, part_no: "P3", machine_name: "850T-1",
    can_execute: false, blockers: ["reported_removed_order"], review: { key: "review-key", action_uid: "pending-approval",
      reason_code: "reported_removed_order", task_code: "TASK-3", reported_quantity: "0.005" } }];
  f.setData(contract.parseLifecycleData(data)); f.acknowledge();
  f.button("报工 검토").props.onClick(); f.render();
  assert.match(text(f.tree), /TASK-3 · 报工 0\.005/);
  assert.equal(f.button("完工 처리 승인").props.disabled, true);
  const review = nodes(f.tree).find(node => node.props.className === "plan-lifecycle__review")!;
  nodes(review).find(node => node.type === "input")!.props.onChange({ target: { checked: true } });
  f.render(); f.button("完工 처리 승인").props.onClick();
  assert.deepEqual(f.calls[0].intent, { action: "approve_removed", key: "review-key", order_uid: "order-3", action_uid: "pending-approval" });
  f.resolve({ result: { state: "confirmed", code: "finished", action_uid: "confirmed-approval", more: true }, snapshot: data,
    steps: 1, stopped: false, uncertain: false, reason: "result" });
  await new Promise(resolve => setImmediate(resolve)); f.render();
  assert.match(text(f.tree), /당일 변경 반영에서 工单 마감을 계속/);
  f.setData({ ...data, write_enabled: false });
  assert.match(text(f.tree), /빠진 계획에 报工 있음/);
  assert.equal(f.button("报工 검토"), undefined);
});

test("quantity readback mismatch visibly retains both verified values", () => {
  const f = fixture(), data = snapshot(); data.rows[4].warnings = ["counter_report_gap", "task_quantity_not_updated"];
  data.rows[4].planned_quantity = "150"; data.rows[4].task_planned_quantity = "125";
  f.setData(data); f.select(4);
  assert.match(text(f.detail()), /任务 수량 불일치.*工单 150 · 任务 125/);
  f.setLanguage("zh");
  assert.match(text(f.detail()), /任务数量不一致.*工单 150 · 任务 125/);
});
test("tomorrow's manual area stays collapsed for today's running order but opens for overdue or rejected closure", () => {
  const f = fixture(), data = snapshot();
  data.current_business_date = "2026-12-05";
  data.changes = [];
  data.backlog = { count: 1, oldest_date: "2026-12-05", rows: [{ order_uid: "today", work_order_code: "TODAY",
    business_date: "2026-12-05", machine_name: "850T-1", part_no: "P", reason_code: "previous_order_open" }] };
  const open = () => nodes(f.tree).find(node => node.type === "details" && node.props.className === "plan-lifecycle")!.props.open;
  f.setData(data); assert.equal(open(), false);
  data.backlog.rows[0].reason_code = "report_sync_pending";
  f.setData(data); assert.equal(open(), false);
  data.backlog.oldest_date = "2026-12-04"; data.backlog.rows[0].business_date = "2026-12-04";
  f.setData(data); assert.equal(open(), true);
  data.backlog.oldest_date = "2026-12-05"; data.backlog.rows[0].business_date = "2026-12-05"; data.backlog.rows[0].reason_code = "close_rejected";
  f.setData(data); assert.equal(open(), true);
});
