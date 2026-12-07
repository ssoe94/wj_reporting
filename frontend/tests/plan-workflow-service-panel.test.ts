import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import ts from 'typescript';
import * as contract from '../src/domains/production/plan-workflow-service.ts';
import * as dates from '../src/shared/utils/date.ts';
import * as flowContract from '../src/domains/production/plan-flow-board.ts';
import { materialRequirement } from '../src/domains/production/plan-workflow-form.ts';
import { planBomErrorMessage, planApprovalErrorMessage } from '../src/domains/production/plan-bom-errors.ts';
import { serviceWorkflowFixture, serviceBomFixture, serviceUid, SERVICE_SCOPE } from './fixtures/plan-workflow-service.ts';
import type { WorkflowData } from '../src/domains/production/plan-workflow-api.ts';

// Execute the real editor with deferred network stubs. No browser/auth/MES is available.
const compiled = ts.transpileModule(readFileSync(new URL('../src/domains/production/components/PlanWorkflowPanel.tsx', import.meta.url), 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX },
}).outputText + '\nexports.WorkflowEditor = WorkflowEditor;';
const apiCompiled = ts.transpileModule(readFileSync(new URL('../src/domains/production/plan-workflow-service-api.ts', import.meta.url), 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText;
const workflowApiCompiled = ts.transpileModule(readFileSync(new URL('../src/domains/production/plan-workflow-api.ts', import.meta.url), 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText;
const bomCompiled = ts.transpileModule(readFileSync(new URL('../src/domains/production/components/PlanBomInputs.tsx', import.meta.url), 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX },
}).outputText;
const flowCompiled = ts.transpileModule(readFileSync(new URL('../src/domains/production/components/PlanFlowBoard.tsx', import.meta.url), 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX },
}).outputText;
type Element = { type: unknown; props: Record<string, any> };
const nodes = (value: any): Element[] => Array.isArray(value) ? value.flatMap(nodes)
  : value?.props ? [value, ...nodes(value.props.children)] : [];
const deferred = () => {
  let resolve!: (value: any) => void, reject!: (error: any) => void;
  const promise = new Promise<any>((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
};
function fixture(initial = serviceWorkflowFixture(), attempts = new Set<string>(), fresh = true, deferredBom = false) {
  const hooks: any[] = [], componentHooks = new Map<unknown, any[]>();
  let activeHooks = hooks;
  const effects: (() => void)[] = [];
  const calls: { action: string; uids: string[]; scope: unknown; reply: ReturnType<typeof deferred>; options: any }[] = [];
  const mutations: Record<string, unknown>[] = [];
  const invalidationKeys: unknown[][] = [];
  const pendingRefreshes: { queryKey: unknown[]; reply: ReturnType<typeof deferred> }[] = [];
  let holdRefreshes = false;
  const bomReads: { params: any; reply: ReturnType<typeof deferred> }[] = [];
  let mutationOptions: any;
  const withPilots = (value: WorkflowData) => ({ ...value, daily_order_machines: value.daily_order_machines ?? value.preview.map(row => row.machine_name) });
  let index = 0, pending = false, data = withPilots(initial), language = 'ko', dirty = false, saving = false, invalidations = 0;
  let tree: Element | null = null;
  let updatedAt = 1, isFetchedAfterMount = fresh, isError = false, isFetching = false;
  let session = 'SYNTHETIC-WJ-CHUNK-OWNER';
  let date = SERVICE_SCOPE.start;
  const api: Record<string, any> = {};
  const apiDependencies: Record<string, any> = {
    '@/shared/api/http': { http: { get: async (path: string) => {
      assert.equal(path, '/production/plan-workflow/'); return { data };
    }, post: (_path: string, body: any, options: any) => {
      if (body.action === 'refresh_materials') {
        const entry = { params: body, reply: deferred() }; bomReads.push(entry);
        if (!deferredBom) entry.reply.resolve(serviceBomFixture(body.plan_id));
        return entry.reply.promise.then(source => ({ data: source.bom_source !== undefined ? source : {
          bom_source: source, inputs: source.inputs, material_options: source.inputs.filter((row: any) => row.category_code === 'CAT-011').flatMap((row: any) => [row, ...(initial.catalog.materials.filter(item => item.material_code !== row.material_code).map(item => ({ ...row, ...item, source: { kind: 'wj_confirmation' } })))]), resource_code: data.rows.find(row => row.id === body.plan_id)?.machine_name,
          source: { kind: 'bom' }, warnings: [], can_batch_approve: true, proposal_hash: 'SYNTHETIC-PROPOSAL', refreshed_at: null,
        } }));
      }
      const entry = { scope: { start:body.start, end:body.end, plan_type:body.plan_type },
        uids: body.action === 'send' ? body.request_uids : [body.request_uid], action:body.action, reply:deferred(), options };
      calls.push(entry); return entry.reply.promise.then(value => ({ data:body.action==='send' ? {results:value} : value }));
    } } },
    '@/domains/auth/auth-storage': { getAuthSessionSnapshot: () => ({id:session}) },
    '@/domains/auth/auth-transition': { assertAuthSessionCurrent: (owner: string) => { if(owner!==session) throw Error('SYNTHETIC session changed'); } },
    './plan-workflow-service': contract,
  };
  new Function('require','exports',apiCompiled)((name:string)=>{ assert.ok(name in apiDependencies,name); return apiDependencies[name]; },api);
  const workflowApi: Record<string, any> = {};
  new Function('require', 'exports', workflowApiCompiled)((name: string) => { assert.ok(name in apiDependencies, name); return apiDependencies[name]; }, workflowApi);
  const jsx = (type: unknown, props: any) => {
    if (typeof type !== 'function') return { type, props };
    const parentHooks = activeHooks, parentIndex = index;
    if (!componentHooks.has(type)) componentHooks.set(type, []);
    activeHooks = componentHooks.get(type)!; index = 0;
    try { return type(props); } finally { activeHooks = parentHooks; index = parentIndex; }
  };
  const react = { Fragment: 'Fragment',
      useState: (initialValue: any) => { const values = activeHooks, slot = index++; if (!(slot in values)) values[slot] = typeof initialValue === 'function' ? initialValue() : initialValue;
        return [values[slot], (value: any) => { values[slot] = typeof value === 'function' ? value(values[slot]) : value; pending = true; }]; },
      useRef: (value: any) => { const values = activeHooks, slot = index++; if (!(slot in values)) values[slot] = { current: value }; return values[slot]; },
      useEffect: (callback: () => void, deps: unknown[]) => { const values = activeHooks, slot = index++; if (!values[slot] || deps.some((value, i) => value !== values[slot][i])) {
        values[slot] = deps; effects.push(callback); } },
    };
  const Button = (props: any) => ({ type: 'button', props });
  const shared: Record<string, any> = {
    react, 'react/jsx-runtime': { jsx, jsxs: jsx }, '@/components/ui/button': { Button },
    '../plan-workflow-form': { materialRequirement }, './plan-material-options.css': {},
    '../plan-flow-board': flowContract, '../plan-workflow-service': contract,
  };
  const bom: Record<string, any> = {};
  new Function('require', 'exports', bomCompiled)((name: string) => { assert.ok(name in shared, name); return shared[name]; }, bom);
  const board: Record<string, any> = {};
  const listeners = { addEventListener() {}, removeEventListener() {} };
  new Function('require', 'exports', 'window', flowCompiled)((name: string) => { assert.ok(name in shared, name); return shared[name]; }, board, listeners);
  const dependencies: Record<string, any> = {
    ...shared, '@/shared/utils/date': dates,
    './PlanFlowBoard': board,
    './PlanLifecyclePanel': { PlanLifecyclePanel: (props: any) => props.children(undefined, null, null) },
    'react/jsx-runtime': { jsx, jsxs: jsx },
    '@tanstack/react-query': {
      useQuery: () => ({ data, isLoading: false, isError, isFetching, dataUpdatedAt: updatedAt, isFetchedAfterMount, refetch: async () => ({ data }) }),
      useQueryClient: () => ({ invalidateQueries: async ({ queryKey }: { queryKey: unknown[] }) => {
        invalidations += 1; invalidationKeys.push(queryKey);
        if (holdRefreshes) { const reply = deferred(); pendingRefreshes.push({ queryKey, reply }); await reply.promise; }
      }, getQueryData: () => data }),
      useMutation: (options: any) => { mutationOptions = options; return { isPending: false, mutate: (body: Record<string, unknown>) => mutations.push(body) }; },
    },
    '../plan-workflow-api': workflowApi, './PlanBomInputs': bom,
    '../plan-workflow-form': { materialRequirement }, '../plan-workflow-service': contract,
    '../plan-bom-errors': { planBomErrorMessage, planApprovalErrorMessage },
    '../plan-workflow-service-api': api, './plan-workflow.css': {},
  };
  const exports: Record<string, any> = {};
  new Function('require', 'exports', compiled)((name: string) => { assert.ok(name in dependencies, name); return dependencies[name]; }, exports);
  const dirtyChanged = (value: boolean) => { dirty = value; }, pendingChanged = (value: boolean) => { saving = value; };
  const render = () => { activeHooks = hooks; index = 0; pending = false; tree = exports.WorkflowEditor({ date, language,
    onDirtyChange: dirtyChanged, onPendingChange: pendingChanged, sendAttempts: attempts, lifecycleAttempts: new Set() }); effects.splice(0).forEach(effect => effect()); };
  const flush = async () => { for (let n = 0; n < 12; n += 1) { await Promise.resolve(); if (pending) render(); } };
  const alias = (label: string) => label === '선택일 원료 불러오기' ? '① 원료 불러오기' : label === '원료 모두 확인 (1)' ? '② 일괄 확정 1' : label;
  const findButton = (label: string) => nodes(tree).find(node => node.type === 'button' && node.props.children === alias(label));
  const button = (label: string) => { const found = findButton(label); assert.ok(found, label); return found; };
  const open = (n = 0) => {
    const row = nodes(tree).find(node => node.props['data-group-key'] === `synthetic-${n + 1}`);
    if (row) { row.props.onClick(); for (let count=0; pending && count<8; count+=1) render(); }
  };
  const checkbox = (n = 0) => { open(n); return nodes(tree).find(node => node.type === 'input' && node.props.type === 'checkbox' && String(node.props['aria-label'] || '').startsWith(language === 'ko' ? '선택 ' : '选择 '))!; };
  const visibleText = () => nodes(tree).flatMap(node => typeof node.props.children === 'string' || typeof node.props.children === 'number' ? [String(node.props.children)] : Array.isArray(node.props.children) ? node.props.children.filter((v: unknown) => typeof v === 'string' || typeof v === 'number').map(String) : []).join(' ').replace(/\s+/g, ' ');
  render();
  return { calls, attempts, mutations, bomReads, invalidationKeys, pendingRefreshes, holdRefreshes: () => { holdRefreshes = true; }, flush, button, checkbox, open,
    batchDisabled: () => findButton('선택 工单 생성·下发')?.props.disabled ?? true,
    mutationSuccess: async (result: unknown, next: WorkflowData) => {
      data = withPilots(next); updatedAt += 1;
      await mutationOptions.onSuccess(result, mutations.at(-1)); await flush();
    },
    mutationError: async (status: number, detail?: string) => { mutationOptions.onError({ response: { status, data: detail ? { detail } : undefined } }); await flush(); },
    date: async (next: string) => { date = next; render(); await flush(); },
    scopeType: async (next: string) => { button(next === 'machining' ? '가공' : '사출').props.onClick(); await flush(); },
    queue: async (stage: string) => { nodes(tree).find(node => node.type === 'button' && node.props['data-stage'] === (stage === 'issue' ? 'order' : stage))!.props.onClick(); await flush(); },
    expand: async (position = 0) => { const row = nodes(tree).filter(node => node.props['data-group-key'])[position]; row?.props.onClick(); await flush(); },
    mesEvidence: () => { open(0); return visibleText(); },
    stages: () => nodes(tree).filter(node => node.type === 'button' && node.props['data-stage']).map(node => node.props['data-stage']),
    elements: () => nodes(tree),
    changeMaterial: async (position: number, key: string) => { void position; nodes(tree).find(node => node.type === 'input' && node.props.type === 'radio' && String(node.props['aria-label']).startsWith(key))!.props.onChange(); await flush(); },
    changeRatio: async (value: string) => { nodes(tree).find(node => node.type === 'input' && String(node.props['aria-label'] || '').startsWith('개당 원료 배합'))!.props.onChange({ target: { value } }); await flush(); },
    select: async (n = 0) => { const box = checkbox(n); assert.equal(box.props.disabled, false); box.props.onChange({ target: { checked: true } }); await flush(); },
    text: visibleText,
    setData: async (next: WorkflowData) => { data = withPilots(next); updatedAt += 1; isFetchedAfterMount = true; isError = false; isFetching = false; render(); await flush(); },
    failedGet: async () => { isError = true; isFetching = false; isFetchedAfterMount = true; render(); await flush(); },
    replaceSession: () => { session='SYNTHETIC-REPLACEMENT-OWNER'; },
    language: async (next: string) => { language = next; render(); await flush(); },
    edit: async (part = 'SYN-PART-1') => { const row = nodes(tree).find(node => node.props['data-group-key'] === `synthetic-${part.replace('SYN-PART-', '')}`); assert.ok(row); const control = nodes(row).find(node => node.type === 'button' && String(node.props['aria-label']).startsWith('원료 선택')); if (control) control.props.onClick(); else { row.props.onClick(); await flush(); button('원료 확인·수정').props.onClick(); } await flush(); },
    changeReason: async (value: string) => { if (!nodes(tree).some(node => node.type === 'input' && node.props['aria-label'] === '확인 사유 / 근거')) { button('직접 입력').props.onClick(); await flush(); } nodes(tree).find(node => node.type === 'input' && node.props['aria-label'] === '확인 사유 / 근거')!.props.onChange({ target: { value } }); await flush(); },
    confirmMaterial: async () => { nodes(nodes(tree).find(node => node.props.className === 'plan-workflow__check' && nodes(node).some(child => child.type === 'input' && !child.props['aria-label']))).find(node => node.type === 'input')!.props.onChange({ target: { checked: true } }); await flush(); },
    saveMaterial: () => nodes(tree).find(node => node.type === 'form' && node.props.id === 'plan-material-draft')!.props.onSubmit({ preventDefault() {} }),
    reason: () => nodes(tree).find(node => node.type === 'input' && node.props['aria-label'] === '확인 사유 / 근거')?.props.value,
    state: () => ({ dirty, saving, invalidations }),
  };
}
test('daily sequence zero stays visible and selectable beside sequence one in both languages', async () => {
  const data = serviceWorkflowFixture();
  data.preview.forEach((group, index) => { group.machine_name = '850T-1'; group.sequence = index; });
  const f = fixture(data); await f.flush();
  assert.ok(f.elements().some(node => /순번 0/.test(node.props['aria-label'] || ''))); assert.ok(f.elements().some(node => /순번 1/.test(node.props['aria-label'] || '')));
  await f.select(0); assert.equal(f.checkbox(0).props.checked, true);
  assert.equal(f.calls.length, 0);
  await f.language('zh'); assert.ok(f.elements().some(node => /序号 0/.test(node.props['aria-label'] || ''))); assert.ok(f.elements().some(node => /序号 1/.test(node.props['aria-label'] || '')));
});
test('business queue follows current approvals and preserves actual actor and time', async () => {
  const data = serviceWorkflowFixture(); data.rows[0].approval = null; data.preview[0].blockers = ['material_confirmation'];
  const f = fixture(data); await f.queue('materials'); assert.match(f.text(), /SYN-PART-1/); assert.doesNotMatch(f.text(), /SYN-PART-2/);
  await f.queue('issue'); assert.doesNotMatch(f.text(), /SYN-PART-1/); assert.match(f.text(), /SYN-PART-2/);
  await f.expand();
  assert.match(f.text(), /SYNTHETIC QA/); assert.match(f.text(), /2026-10-10 07:00/);
  assert.doesNotMatch(f.text(), /실제 확인: 韦凯/); assert.equal(f.calls.length, 0);
});
test('a refreshed approval cannot hide the active draft from its previous queue', async () => {
  const data = serviceWorkflowFixture(); data.rows[0].approval = null; data.preview[0].blockers = ['material_confirmation'];
  const f = fixture(data); await f.queue('materials'); await f.edit(); await f.changeReason('Keep draft across refresh');
  await f.setData(serviceWorkflowFixture());
  assert.equal(f.reason(), 'Keep draft across refresh'); assert.equal(f.state().dirty, true);
  assert.ok(f.button('취소')); assert.equal(f.calls.length, 0);
});
test('unversioned materials and absent mold can be explicitly approved while MES creation stays OFF', async () => {
  const data = serviceWorkflowFixture(); data.write_enabled = false;
  data.catalog.materials[0].material_version = '';
  data.rows[0].approval!.snapshot.inputs[0].material_version = '';
  data.rows[0].approval!.snapshot.output_version = '';
  data.rows[0].approval!.snapshot.mold_code = '';
  const f = fixture(data); await f.edit(); await f.changeReason('MES has no material version');
  assert.equal(f.button('원료 확정').props.disabled, true);
  await f.confirmMaterial(); assert.equal(f.button('원료 확정').props.disabled, false);
  f.saveMaterial();
  assert.equal(f.mutations[0].action, 'approve'); assert.equal(f.mutations[0].output_version, undefined);
  assert.equal(f.mutations[0].mold_code, '');
  assert.deepEqual(f.mutations[0].inputs, [{ source_row_id: 'SYN-ROW-1-RAW', material_code: 'SYN-ABS' }]);
  assert.equal(f.mutations[0].bom_hash, 'SYN-HASH-1-A');
  assert.equal(f.calls.length, 0); assert.equal(f.batchDisabled(), true);
});
test('one selected creation is explicit and double gestures are fenced before React renders', async () => {
  const f = fixture(); await f.flush(); assert.equal(f.calls.length, 0);
  await f.select(); const stale = f.button('선택 工单 생성·下发'); stale.props.onClick(); stale.props.onClick(); await f.flush();
  assert.equal(f.calls.length, 1); assert.deepEqual(f.calls[0].uids, [serviceUid(1)]); assert.deepEqual(f.calls[0].scope, SERVICE_SCOPE);
  assert.equal(f.state().saving, true); assert.equal(f.checkbox().props.disabled, true);
  f.calls[0].reply.resolve([{ uid: serviceUid(1), code: 'SYNTHETIC-WJ-1', state: 'created', mes_id: '12345678901234567', blockers: [] }]);
  await f.flush(); assert.match(f.text(), /생성 성공/); assert.match(f.mesEvidence(), /MES #12345678901234567/);
  assert.equal(f.checkbox().props.disabled, true); assert.equal(f.state().saving, false);
});
test('an uncreated prepared daily order is creation-pending, never dispatch-pending', async () => {
  for (const state of ['disabled', 'prepared', 'failed']) {
    const data = serviceWorkflowFixture([state]); data.preview[0].operation = 'unchanged';
    Object.assign(data.requests[0], { attempt: 0, can_send: true, dispatch_state: 'not_sent', dispatch_attempt: 0 });
    const f = fixture(data); await f.flush();
    assert.match(f.text(), /생성 대기/); assert.doesNotMatch(f.text(), /下发 전/);
    assert.equal(f.button('생성·下发').props.disabled, false);
    await f.language('zh'); assert.match(f.text(), /待创建/); assert.doesNotMatch(f.text(), /待下发/);
    assert.equal(f.button('创建·下发').props.disabled, false); assert.equal(f.calls.length, 0);
  }
});
test('one row gesture prepares then sends only after a fresh eligible snapshot, without a second click', async () => {
  for (const alreadyPrepared of [false, true]) {
    const initial = serviceWorkflowFixture(['prepared']);
    if (alreadyPrepared) initial.requests[0].can_send = false; else initial.requests = [];
    const f = fixture(initial); const button = f.button('생성·下发');
    assert.equal(button.props.disabled, false); button.props.onClick(); button.props.onClick(); await f.flush();
    assert.equal(f.calls.length, 1); assert.equal(f.calls[0].action, 'prepare'); assert.equal(f.state().saving, true);
    await f.setData(serviceWorkflowFixture(['prepared']));
    f.calls[0].reply.resolve({ results: [] }); await f.flush();
    assert.equal(f.calls.length, 2); assert.equal(f.calls[1].action, 'send');
    assert.deepEqual(f.calls[1].uids, [serviceUid(1)]); assert.equal(f.mutations.length, 0);
    f.calls[1].reply.resolve([{ uid: serviceUid(1), code: 'SYNTHETIC-WJ-1', state: 'created',
      mes_id: '17000000000000001', blockers: [], dispatch_state: 'confirmed', dispatch_attempt: 1 }]); await f.flush();
    assert.equal(f.state().saving, false); assert.equal(f.calls.length, 2);
    assert.deepEqual(f.invalidationKeys, [['production', 'plan-workflow'], ['production', 'plan-lifecycle']]);
  }
});
test('preparation never bypasses fresh server send denial, and writes OFF cannot start preparation', async () => {
  const denied = serviceWorkflowFixture(['prepared']); denied.requests[0].can_send = false;
  const f = fixture(denied); f.button('생성·下发').props.onClick();
  f.calls[0].reply.resolve({ results: [] }); await f.flush();
  assert.equal(f.calls.length, 1); assert.equal(f.calls[0].action, 'prepare');
  assert.match(f.text(), /최신 조회에서 1건은 제외/); assert.equal(f.state().saving, false);
  const off = serviceWorkflowFixture(['prepared']); off.write_enabled = false; off.requests = [];
  const locked = fixture(off); const button = locked.button('생성·下发'); assert.equal(button.props.disabled, true);
  button.props.onClick(); await locked.flush(); assert.equal(locked.calls.length, 0);
});
test('scope rejection gives an actionable status and a fresh eligible snapshot never clears the replay fence', async () => {
  const data = serviceWorkflowFixture(['prepared']); data.requests[0].dispatch_state = 'not_sent';
  const f = fixture(data); f.button('생성·下发').props.onClick();
  f.calls[0].reply.resolve([{ uid: serviceUid(1), code: 'SYNTHETIC-WJ-1', state: 'blocked',
    mes_id: null, blockers: ['request_scope_or_replay_rejected'] }]); await f.flush();
  assert.match(f.text(), /계획·원료 최신 상태 확인 필요/);
  assert.doesNotMatch(f.text(), /下发 전/); assert.equal(f.checkbox().props.disabled, true);
  await f.setData(structuredClone(data));
  assert.equal(f.checkbox().props.disabled, true); assert.equal(f.calls.length, 1);
  await f.language('zh'); assert.match(f.text(), /需核对计划与原料的最新状态/);
  assert.equal(f.calls.length, 1);
});
test('creation and explicit readback keep actions locked until workflow and lifecycle refresh finish', async () => {
  for (const action of ['send', 'recheck']) {
    const data = serviceWorkflowFixture(action === 'send' ? ['prepared'] : ['uncertain']);
    const f = fixture(data); f.holdRefreshes();
    f.button(action === 'send' ? '생성·下发' : 'MES 재조회').props.onClick();
    const result = { uid: data.requests[0].uid, code: data.requests[0].work_order_code,
      state: 'created', mes_id: '17000000000000001', blockers: [], dispatch_state: 'not_sent', dispatch_attempt: 0 };
    assert.equal(f.calls[0].action, action);
    f.calls[0].reply.resolve(action === 'send' ? [result] : result); await f.flush();
    assert.deepEqual(f.invalidationKeys, [['production', 'plan-workflow'], ['production', 'plan-lifecycle']]);
    assert.equal(f.state().saving, true, 'refreshing either projection keeps repeated actions locked');
    f.pendingRefreshes[0].reply.resolve(undefined); await f.flush();
    assert.equal(f.state().saving, true, 'lifecycle refresh must finish before unlocking');
    f.pendingRefreshes[1].reply.resolve(undefined); await f.flush();
    assert.equal(f.state().saving, false);
    assert.equal(f.calls.length, 1, 'refresh never creates, dispatches or rechecks automatically');
  }
});
test('lost response remains uncertain across stale GET, language and remount; only explicit readback follows', async () => {
  const attempts = new Set<string>(), f = fixture(serviceWorkflowFixture(), attempts); await f.select();
  f.button('선택 工单 생성·下发').props.onClick(); f.calls[0].reply.reject(Error('SYNTHETIC timeout')); await f.flush();
  assert.match(f.text(), /결과 불확실/); assert.equal(f.checkbox().props.disabled, true);
  const next = serviceWorkflowFixture(); next.requests[0].can_recheck = true;
  await f.setData(next); await f.language('zh'); assert.match(f.text(), /结果不确定/); assert.equal(f.calls.length, 1);
  f.button('复查MES').props.onClick(); f.button('复查MES').props.onClick(); assert.equal(f.calls.length, 2);
  assert.equal(f.calls[1].action, 'recheck'); f.calls[1].reply.resolve({ uid:serviceUid(1), code:'', state: 'review', mes_id:null, blockers:[] }); await f.flush();
  assert.equal(f.checkbox().props.disabled, true);
  const remount = fixture(next, attempts); assert.equal(remount.checkbox().props.disabled, true); assert.equal(remount.calls.length, 0);
});
test('a concurrent preflight checking result is shown as pending and never offers a second send', async () => {
  const f = fixture(); await f.select(); f.button('선택 工单 생성·下发').props.onClick();
  f.calls[0].reply.resolve([{ uid:serviceUid(1), code:'SYNTHETIC-WJ-1', state:'checking', mes_id:null, blockers:[] }]); await f.flush();
  assert.match(f.text(), /생성 전 조회 중/); assert.equal(f.checkbox().props.disabled,true);
  const data=serviceWorkflowFixture(['checking']); data.requests[0].attempt=0; data.requests[0].can_recheck=true;
  await f.setData(data); assert.equal(f.checkbox().props.disabled,true); assert.equal(f.button('MES 재조회').props.disabled,false);
  assert.equal(f.calls.length,1);
});
test('OFF preserves the plan and material draft while disabling creation', async () => {
  const data = serviceWorkflowFixture(); data.write_enabled = false; const f = fixture(data);
  assert.ok(f.elements().some(node => /MES 생성 OFF/.test(node.props.title || ''))); assert.match(f.text(), /SYN-PART-1/); assert.equal(f.checkbox().props.disabled, true);
  assert.ok(!f.elements().some(node => node.type === 'button' && node.props.children === 'MES 생성'));
  const tasks = f.elements().filter(node => node.props.className === 'plan-workflow__task');
  assert.ok(tasks.every(node => !JSON.stringify(node).includes('徐佳')));
  await f.edit(); await f.changeReason('SYNTHETIC approval draft'); assert.equal(f.state().dirty, true);
  await f.language('zh'); assert.equal(f.reason(), undefined); // Korean label changed, the same input value remains.
  await f.language('ko'); assert.equal(f.reason(), 'SYNTHETIC approval draft');
  assert.equal(f.batchDisabled(), true); assert.equal(f.calls.length, 0); assert.equal(f.mutations.length, 0);
});
test('partial results keep each row state and a later authoritative GET resolves uncertainty', async () => {
  const f = fixture(); await f.select(0); await f.select(1); f.button('선택 工单 생성·下发').props.onClick();
  f.calls[0].reply.resolve([{ uid: serviceUid(1), code: 'SYNTHETIC-WJ-1', state: 'already_exists', mes_id: '12345678901234567', blockers: [] },
    { uid: serviceUid(2), code: 'SYNTHETIC-WJ-2', state: 'uncertain', mes_id: null, blockers: ['readback_required'] }]); await f.flush();
  assert.match(f.text(), /기존 工单 확인됨/); assert.match(f.text(), /결과 불확실/);
  await f.setData(serviceWorkflowFixture(['already_exists', 'created'])); assert.match(f.text(), /생성 성공/); assert.doesNotMatch(f.text(), /결과 불확실/);
  assert.equal(f.calls.length, 1);
});
test('only server-confirmed failed preflight at attempt zero releases the latch for an explicit selection', async () => {
  const f = fixture(); await f.select(); f.button('선택 工单 생성·下发').props.onClick();
  f.calls[0].reply.reject(Error('SYNTHETIC lost preflight response')); await f.flush();
  for (const state of ['checking', 'uncertain', 'failed']) {
    const data = serviceWorkflowFixture([state]); data.requests[0].attempt = state === 'failed' ? 1 : 0;
    data.requests[0].can_send = true; await f.setData(data); assert.equal(f.checkbox().props.disabled, true);
  }
  const aborted = serviceWorkflowFixture(['failed']); aborted.requests[0].attempt = 0; aborted.requests[0].can_send = true;
  await f.setData(aborted); assert.equal(f.checkbox().props.disabled, false); assert.equal(f.calls.length, 1);
  assert.equal(f.batchDisabled(), true);
  await f.select(); f.button('선택 工单 생성·下发').props.onClick(); assert.equal(f.calls.length, 2);
  f.calls[1].reply.resolve([{ uid: serviceUid(1), code: 'SYNTHETIC-WJ-1', state: 'created', mes_id: '12345678901234567', blockers: [] }]);
  await f.flush(); assert.equal(f.checkbox().props.disabled, true);
});
test('a cached failed0 snapshot cannot release ambiguity after remount or a failed GET', async () => {
  const data=serviceWorkflowFixture(['failed']); data.requests[0].attempt=0; data.requests[0].can_send=true;
  const attempts=new Set<string>(), f=fixture(data,attempts); await f.select();
  f.button('선택 工单 생성·下发').props.onClick(); f.calls[0].reply.reject(Error('SYNTHETIC lost response')); await f.flush();
  assert.equal(f.checkbox().props.disabled,true, 'an unchanged prior successful read is not a new GET');
  assert.match(f.text(),/결과 불확실/, 'old failed0 cache cannot hide the newly ambiguous send');
  const reopened=fixture(data,attempts,false); await reopened.flush(); assert.equal(reopened.checkbox().props.disabled,true);
  await reopened.failedGet(); assert.equal(reopened.checkbox().props.disabled,true); assert.equal(reopened.calls.length,0);
  await reopened.setData(data); assert.equal(reopened.checkbox().props.disabled,false);
  assert.equal(reopened.batchDisabled(),true, 'new successful GET permits only explicit reselection');
});
test('MES creation outcome does not hide a new quantity approval blocker', async () => {
  const data=serviceWorkflowFixture(['created']); data.preview[0].blockers=['plan_quantity_review'];
  const f=fixture(data); assert.match(f.text(),/생성 성공/); assert.match(f.text(),/계획수량 범위·소수 정밀도 확인 필요/);
  assert.equal(f.checkbox().props.disabled,true); await f.language('zh');
  assert.match(f.text(),/需确认计划量范围及小数精度/); assert.equal(f.calls.length,0);
});
const createdRows = (uids: string[]) => uids.map((uid,index)=>({uid,code:`SYNTHETIC-WJ-${index+1}`,state:'created',mes_id:`12345678901234${String(index+1).padStart(3,'0')}`,blockers:[]}));
test('seven selections use sequential 3/3/1 requests and immediately show rows and progress throughout one pending sequence', async () => {
  const f=fixture(serviceWorkflowFixture(Array(7).fill('disabled')));
  for(let index=0;index<7;index+=1) await f.select(index);
  const stale=f.button('선택 工单 생성·下发'); stale.props.onClick(); stale.props.onClick(); await f.flush();
  assert.deepEqual(f.calls.map(call=>call.uids),[[1,2,3].map(serviceUid)]);
  assert.deepEqual([...f.attempts],[1,2,3].map(serviceUid)); assert.equal(f.state().saving,true);
  f.calls[0].reply.resolve(createdRows(f.calls[0].uids)); await f.flush();
  assert.deepEqual(f.calls.map(call=>call.uids.length),[3,3]); assert.match(f.text(),/3 \/ 7/);
  assert.match(f.text(), /생성 성공/); assert.equal(f.state().saving,true);
  assert.equal(f.checkbox(6).props.checked,true); assert.equal(f.checkbox(6).props.disabled,true);
  f.calls[1].reply.resolve(f.calls[1].uids.map((uid,index)=>({uid,code:`SYNTHETIC-WJ-${index+4}`,state:index===0?'failed':index===1?'blocked':'created',mes_id:index===2?'12345678901234567':null,blockers:[]}))); await f.flush();
  assert.deepEqual(f.calls.map(call=>call.uids.length),[3,3,1]); assert.match(f.text(),/6 \/ 7/);
  assert.match(f.text(),/생성 실패/); assert.match(f.text(),/생성 차단/); assert.equal(f.state().saving,true);
  f.calls[2].reply.resolve(createdRows(f.calls[2].uids)); await f.flush();
  assert.match(f.text(),/7 \/ 7/); assert.equal(f.state().saving,false); assert.equal(f.calls.length,3); assert.match(f.mesEvidence(), /MES #12345678901234001/);
  assert.ok(f.calls.every(call=>call.options.authSessionId==='SYNTHETIC-WJ-CHUNK-OWNER' && call.options.skipAuthRefresh===true));
});
test('second request timeout preserves first results, marks only that chunk uncertain and leaves the seventh selected without a latch', async () => {
  const f=fixture(serviceWorkflowFixture(Array(7).fill('disabled')));
  for(let index=0;index<7;index+=1) await f.select(index);
  f.button('선택 工单 생성·下发').props.onClick(); f.calls[0].reply.resolve(createdRows(f.calls[0].uids)); await f.flush();
  f.calls[1].reply.reject(Error('SYNTHETIC second request timeout')); await f.flush();
  assert.equal(f.calls.length,2); assert.equal(f.attempts.has(serviceUid(7)),false);
  assert.deepEqual([...f.attempts],[1,2,3,4,5,6].map(serviceUid)); assert.match(f.text(),/3 \/ 7/);
  assert.match(f.text(),/미확인 3건 · 미전송 1건/); assert.match(f.mesEvidence(),/MES #12345678901234001/);
  assert.equal(f.checkbox(0).props.disabled,true); assert.equal(f.checkbox(3).props.disabled,true);
  assert.equal(f.checkbox(6).props.checked,true); assert.equal(f.checkbox(6).props.disabled,false);
  assert.equal(f.batchDisabled(),false); assert.equal(f.state().saving,false);
});
test('login replacement during the second request cannot send the remaining chunk using the replacement account', async () => {
  const f=fixture(serviceWorkflowFixture(Array(7).fill('disabled')));
  for(let index=0;index<7;index+=1) await f.select(index);
  f.button('선택 工单 생성·下发').props.onClick(); f.calls[0].reply.resolve(createdRows(f.calls[0].uids)); await f.flush();
  f.replaceSession(); f.calls[1].reply.resolve(createdRows(f.calls[1].uids)); await f.flush();
  assert.equal(f.calls.length,2); assert.equal(f.attempts.has(serviceUid(7)),false);
  assert.match(f.text(),/미확인 3건 · 미전송 1건/); assert.match(f.mesEvidence(),/MES #12345678901234001/);
  assert.equal(f.checkbox(6).props.checked,true); assert.equal(f.checkbox(6).props.disabled,false);
});

// The row action shares the batch write fence but only submits its own current request.
test('row creation ignores other selected rows and double gestures still dispatch once', async () => {
  const f = fixture(); await f.select(1);
  const rowAction = f.button('생성·下发'); rowAction.props.onClick(); rowAction.props.onClick(); await f.flush();
  assert.equal(f.calls.length, 1); assert.deepEqual(f.calls[0].uids, [serviceUid(1)]);
  assert.equal(f.checkbox(1).props.checked, true);
  f.calls[0].reply.resolve(createdRows([serviceUid(1)])); await f.flush();
  assert.equal(f.checkbox(0).props.disabled, true); assert.equal(f.checkbox(1).props.checked, true);
  assert.equal(f.calls.length, 1);
});
test('row creation cannot send while material editing owns the draft guard', async () => {
  const f = fixture(); await f.edit(); await f.changeReason('keep material draft');
  assert.equal(f.button('생성·下发').props.disabled, true);
  f.button('생성·下发').props.onClick(); await f.flush();
  assert.equal(f.calls.length, 0); assert.equal(f.reason(), 'keep material draft');
  assert.equal(f.state().dirty, true);
});
test('all seven stages stay visible while a refreshed draft remains reachable outside its former queue', async () => {
  const data = serviceWorkflowFixture(); data.rows[0].approval = null; data.preview[0].blockers = ['material_confirmation'];
  const f = fixture(data); assert.deepEqual(f.stages(), flowContract.PLAN_FLOW_STAGES);
  await f.queue('materials'); await f.edit(); await f.changeReason('retained outside filter');
  await f.setData(serviceWorkflowFixture());
  assert.deepEqual(f.stages(), flowContract.PLAN_FLOW_STAGES); assert.equal(f.reason(), 'retained outside filter');
  assert.equal(f.button('원료 확정').props.disabled, true); assert.equal(f.calls.length, 0);
});

function withSubstitute() {
  const data = serviceWorkflowFixture();
  const substitute = { ...data.catalog.materials[0], key: 'synthetic-substitute', material_id: '3003', material_code: 'SYN-ABS-B' };
  data.catalog.materials.push(substitute);
  return data;
}
function threeRowBom() {
  const source = serviceBomFixture();
  const metal = (index: number) => ({ ...source.inputs[0], source_row_id: `SYN-METAL-ROW-${index}`, seq: String(index),
    material_id: `SYN-METAL-ID-${index}`, material_code: `SYN-METAL-${index}`, material_name: `SYNTHETIC METAL ${index}`,
    unit_id: 'SYN-PIECE-UNIT', unit_name: '个', numerator: String(index + 1),
    category_code: 'CAT-FIXED', category_name: 'Hardware', replaceable: false });
  source.inputs = [metal(1), metal(2), { ...source.inputs[0], seq: '3' }];
  return source;
}
const rawSelects = (f: ReturnType<typeof fixture>) => f.elements().filter(node => node.type === 'input' && node.props.type === 'radio' && node.props.checked);

test('selected detail exposes every approved component and daily quantity without a provider read', () => {
  const data = serviceWorkflowFixture(), source = threeRowBom();
  const snapshot = data.rows[0].approval!.snapshot;
  snapshot.bom_source = source;
  snapshot.inputs = source.inputs.map(input => ({ ...snapshot.inputs[0], ...input }));
  snapshot.inputs[2].material_code = 'SYN-ABS-B';
  const f = fixture(data); f.open();
  assert.equal(f.bomReads.length, 0);
  assert.match(f.text(), /SYNTHETIC ABS.*20/);
  assert.match(f.text(), /SYNTHETIC METAL 1.*2000/); assert.match(f.text(), /SYNTHETIC METAL 2.*3000/);
  assert.ok(!f.elements().some(node => node.props.className === 'plan-workflow__approval-summary'));
});

test('date and LOT identify same-part same-machine orders without displaying the exclusive finish as a plan day', async () => {
  const data = serviceWorkflowFixture();
  data.rows.forEach((row, index) => { row.part_no = 'SAME-PART'; row.machine_name = 'SAME-MACHINE'; row.lot_no = `LOT-${index + 1}`;
    data.preview[index].part_no = row.part_no; data.preview[index].machine_name = row.machine_name; });
  const f = fixture(data);
  assert.match(f.text(), /오늘 진행\s+10\/10/); assert.match(f.text(), /LOT-1/); assert.match(f.text(), /LOT-2/);
  f.open();
  assert.ok(f.elements().some(node => node.props.title === '2026-10-10 08:00 → 2026-10-11 08:00 (Asia/Shanghai)'));
  assert.equal(f.bomReads.length, 0, 'no automatic per-row MES calls before field focus');
  await f.language('zh'); assert.match(f.text(), /今日进度\s+10\/10/);
});

test('daily material approval ignores legacy identity gate but preserves version and confirmation guards', async () => {
  const data = serviceWorkflowFixture(); data.rows[0].identity_state = 'confirmation'; data.rows[0].approval = null;
  data.rows[0].version = 2; data.preview[0].blockers = ['material_confirmation'];
  const f = fixture(data); await f.edit();
  assert.ok(!f.elements().some(node => String(node.props['aria-label']).startsWith('이전 작업 연결')));
  assert.equal(f.button('원료 확정').props.disabled, true); assert.equal(f.bomReads.length, 1);
  await f.changeReason('Daily material confirmed'); await f.confirmMaterial(); f.saveMaterial();
  assert.equal(f.mutations[0].action, 'approve'); assert.equal(f.mutations[0].version, 2);
  assert.equal(f.mutations[0].resource_code, data.rows[0].machine_name);
  assert.equal(f.mutations[0].previous_uid, undefined);
  await f.mutationError(409); await f.confirmMaterial();
  assert.equal(f.button('원료 확정').props.disabled, true); assert.equal(f.calls.length, 0);
});

test('failed ratio save preserves the marked draft, requires confirmation again and cancellation restores accepted values', async () => {
  const f = fixture(withSubstitute()); await f.edit(); await f.changeMaterial(0, 'SYN-ABS-B'); await f.changeRatio('0.4312500001');
  await f.changeReason('Review per-piece resin'); await f.confirmMaterial(); f.saveMaterial();
  assert.equal((f.mutations[0].inputs as any[])[0].numerator, '0.4312500001');
  await f.mutationError(500);
  assert.match(f.text(), /저장 실패.*초안을 보존/); assert.match(f.text(), /미저장/); assert.match(f.text(), /저장된 자재/);
  assert.equal(f.reason(), 'Review per-piece resin'); assert.equal(f.button('원료 확정').props.disabled, true);
  assert.equal(rawSelects(f)[0].props.value, 'SYN-ABS-B');
  assert.ok(f.elements().some(node => node.type === 'input' && node.props.value === '0.4312500001'));
  assert.match(f.text(), /431.2500001 kg/);
  f.button('취소').props.onClick(); await f.flush(); f.button('초안 버리고 이동').props.onClick(); await f.flush();
  assert.equal(f.state().dirty, false); assert.equal(rawSelects(f).length, 0); assert.equal(f.calls.length, 0);
  assert.match(f.text(), /SYNTHETIC ABS.*필요 20 kg/);
});

test('409 review preserves a per-piece ratio only for the same BOM and explicitly advances the reviewed plan version', async () => {
  const f = fixture(); await f.edit(); await f.changeRatio('0.5'); await f.changeReason('Preserve reviewed ratio'); await f.confirmMaterial();
  f.saveMaterial(); await f.mutationError(409);
  const fresh = serviceWorkflowFixture(); fresh.rows[0].version = 2; await f.setData(fresh);
  assert.match(f.text(), /편집 기준 v1/); assert.match(f.text(), /최신 v2/); assert.equal(f.button('원료 확정').props.disabled, true);
  f.button('최신 계획 확인').props.onClick(); await f.flush();
  assert.match(f.text(), /계획 v2/); assert.equal(f.reason(), 'Preserve reviewed ratio');
  assert.ok(f.elements().some(node => node.type === 'input' && node.props.value === '0.5'));
  assert.equal(f.button('원료 확정').props.disabled, true); await f.confirmMaterial(); f.saveMaterial();
  assert.equal(f.mutations[1].version, 2); assert.equal((f.mutations[1].inputs as any[])[0].numerator, '0.5');
});

test('opening an editor reads scoped BOM; replacing the third raw row preserves both fixed hardware rows', async () => {
  const data = withSubstitute(), source = threeRowBom(), f = fixture(data, new Set(), true, true);
  await f.edit();
  assert.deepEqual(f.bomReads.map(read => read.params), [{ ...SERVICE_SCOPE, action: 'refresh_materials', plan_id: 1, uid: data.rows[0].uid, version: 1, force: false }]);
  assert.equal(rawSelects(f).length, 0); assert.equal(f.button('원료 확정').props.disabled, true);
  assert.match(f.text(), /원료 출처 조회 중/); f.saveMaterial(); assert.equal(f.mutations.length, 0, 'loading cannot submit an approval');
  f.bomReads[0].reply.resolve(source); await f.flush();
  assert.equal(f.button('원료 확정').props.disabled, true, 'confirmation before the BOM read is not accepted');
  assert.equal(rawSelects(f).length, 1); assert.equal(rawSelects(f)[0].props['aria-label'], 'SYN-ABS · SYNTHETIC ABS');
  assert.match(f.text(), /SYN-METAL-1/); assert.match(f.text(), /SYN-METAL-2/);
  assert.equal(f.elements().filter(node => node.type === 'button' && /추가|제거|삭제/.test(String(node.props.children))).length, 0);
  const ratios = f.elements().filter(node => node.type === 'input' && /배합|분자|분모/.test(String(node.props['aria-label'])));
  assert.equal(ratios.length, 1); assert.equal(ratios[0].props['aria-label'], '개당 원료 배합 SYN-ABS');
  await f.changeMaterial(0, 'SYN-ABS-B'); await f.changeReason('Keep fixed hardware'); await f.confirmMaterial();
  assert.equal(f.button('원료 확정').props.disabled, false); f.saveMaterial();
  assert.deepEqual(f.mutations[0], { action: 'approve', plan_id: 1, uid: data.rows[0].uid, version: 1,
    bom_hash: source.hash, bom_version: source.version, resource_code: data.rows[0].machine_name, mold_code: 'SYN-MOLD', reason: 'Keep fixed hardware', confirmed: true,
    inputs: [{ source_row_id: 'SYN-ROW-1-RAW', material_code: 'SYN-ABS-B' },
      { source_row_id: 'SYN-METAL-ROW-1', material_code: 'SYN-METAL-1' }, { source_row_id: 'SYN-METAL-ROW-2', material_code: 'SYN-METAL-2' }] });
  assert.equal(f.calls.length, 0);
});

test('BOM failure has no legacy fallback; only explicit retry restores an approvable form', async () => {
  const f = fixture(serviceWorkflowFixture(), new Set(), true, true); await f.edit();
  f.bomReads[0].reply.reject(Error('SYNTHETIC BOM read denied')); await f.flush();
  f.saveMaterial(); assert.equal(f.mutations.length, 0, 'BOM failure offers no fallback approval');
  assert.equal(f.mutations.length, 0); assert.equal(rawSelects(f).length, 0);
  assert.match(f.text(), /BOM 조회에 실패했습니다/); assert.equal(f.button('원료 확정').props.disabled, true);
  f.button('BOM 재조회').props.onClick(); await f.flush(); assert.equal(f.bomReads.length, 2);
  f.bomReads[1].reply.resolve(serviceBomFixture()); await f.flush();
  assert.equal(rawSelects(f).length, 1); await f.changeReason('After successful BOM read');
  assert.equal(f.button('원료 확정').props.disabled, true, 'a retry must clear confirmation');
  await f.confirmMaterial(); assert.equal(f.button('원료 확정').props.disabled, false);
  assert.equal(f.calls.length, 0); assert.equal(f.mutations.length, 0);
});

test('late BOM responses cannot replace a newer row draft or repopulate a changed scope', async () => {
  const f = fixture(withSubstitute(), new Set(), true, true); await f.edit(); await f.edit('SYN-PART-2');
  f.bomReads[1].reply.resolve(serviceBomFixture(2)); await f.flush();
  await f.changeMaterial(0, 'SYN-ABS-B'); await f.changeReason('Second row draft');
  f.bomReads[0].reply.resolve(threeRowBom()); await f.flush();
  assert.equal(f.reason(), 'Second row draft'); assert.equal(rawSelects(f)[0].props.value, 'SYN-ABS-B');
  assert.doesNotMatch(f.text(), /SYN-METAL-1/); await f.confirmMaterial(); f.saveMaterial();
  assert.equal(f.mutations[0].plan_id, 2); assert.equal(f.mutations[0].bom_hash, 'SYN-HASH-2-A');
  const g = fixture(serviceWorkflowFixture(), new Set(), true, true); await g.edit(); await g.scopeType('machining');
  g.bomReads[0].reply.resolve(threeRowBom()); await g.flush();
  assert.equal(rawSelects(g).length, 0); assert.equal(g.elements().some(node => node.props.id === 'plan-material-draft'), false);
  await g.edit(); assert.equal(g.bomReads[1].params.plan_type, 'machining');
});

test('legacy approvals never seed replacements; only an exact current BOM hash restores selected source rows', async () => {
  for (const match of ['legacy', 'changed', 'same']) {
    const data = withSubstitute(), source = serviceBomFixture();
    const snapshot = data.rows[0].approval!.snapshot;
    snapshot.inputs[0].material_code = 'SYN-ABS-B'; snapshot.inputs[0].source_row_id = 'SYN-ROW-1-RAW';
    if (match !== 'legacy') snapshot.bom_source = { ...source, hash: match === 'same' ? source.hash : 'OLD-HASH' };
    const f = fixture(data); await f.edit();
    assert.equal(rawSelects(f)[0].props.value, match === 'same' ? 'SYN-ABS-B' : 'SYN-ABS', match);
    assert.equal(f.button('원료 확정').props.disabled, true, 'restoration never auto confirms');
  }
});

test('409 preserves substitutions and reason until explicit latest BOM review, then requires confirmation again', async () => {
  const f = fixture(withSubstitute(), new Set(), true, true); await f.edit();
  f.bomReads[0].reply.resolve(threeRowBom()); await f.flush(); await f.changeMaterial(0, 'SYN-ABS-B');
  await f.changeReason('Replacement draft'); await f.confirmMaterial(); f.saveMaterial();
  await f.mutationError(409);
  assert.equal(f.reason(), 'Replacement draft'); assert.equal(rawSelects(f)[0].props.value, 'SYN-ABS-B');
  assert.equal(rawSelects(f)[0].props.disabled, true); assert.equal(f.button('원료 확정').props.disabled, true);
  assert.equal(f.bomReads.length, 1); f.saveMaterial(); assert.equal(f.mutations.length, 1);
  f.button('최신 계획 확인').props.onClick(); await f.flush(); assert.equal(f.bomReads.length, 2);
  const next = threeRowBom(); next.hash = 'SYN-UPDATED-HASH'; next.version = 'B'; next.setup.bom_version = 'B';
  next.inputs[0].numerator = '7';
  f.bomReads[1].reply.resolve(next); await f.flush();
  assert.equal(f.reason(), 'Replacement draft'); assert.equal(rawSelects(f)[0].props.value, 'SYN-ABS');
  assert.match(f.text(), /7\s+个\s+\/\s+1\s+个/); assert.equal(f.button('원료 확정').props.disabled, true);
  await f.confirmMaterial(); f.saveMaterial(); assert.equal(f.mutations[1].bom_hash, 'SYN-UPDATED-HASH');
  assert.equal(f.mutations[1].bom_version, 'B'); assert.equal(f.calls.length, 0);
});

test('same-hash explicit review keeps the draft, and trusted setup fields remain readonly', async () => {
  const f = fixture(withSubstitute()); await f.edit(); await f.changeMaterial(0, 'SYN-ABS-B');
  await f.changeReason('Keep selection'); await f.mutationError(409);
  f.button('최신 계획 확인').props.onClick(); await f.flush();
  assert.equal(rawSelects(f)[0].props.value, 'SYN-ABS-B'); assert.equal(f.reason(), 'Keep selection');
  const settings = f.elements().find(node => String(node.props.className).includes('plan-workflow__connection-line')); assert.ok(settings);
  const setupInputs = nodes(settings).filter(node => node.type === 'input');
  assert.equal(setupInputs.length, 1, 'machine is fixed to the plan; only optional mold is editable');
  assert.match(f.text(), /SYN-INJ/); assert.match(f.text(), /SYN-ROUTE/);
  assert.equal(setupInputs.filter(node => !node.props.readOnly).length, 1);
  assert.equal(f.button('원료 확정').props.disabled, true);
});

test('invalid required quantities and a mismatched product BOM cannot be approved', async () => {
  for (const failure of ['invalid-ratio', 'wrong-product']) {
    const f = fixture(serviceWorkflowFixture(), new Set(), true, true); await f.edit();
    const source = serviceBomFixture();
    if (failure === 'invalid-ratio') source.inputs[0].denominator = '0'; else source.part_no = 'UNRELATED-PART';
    f.bomReads[0].reply.resolve(source); await f.flush();
    if (failure === 'invalid-ratio') { await f.changeReason('Invalid source'); await f.confirmMaterial(); f.saveMaterial(); }
    assert.equal(f.button('원료 확정').props.disabled, true); assert.equal(f.mutations.length, 0);
    if (failure === 'wrong-product') assert.equal(rawSelects(f).length, 0);
  }
});


test('failed conflict reload hides approval controls and keeps the full draft for the explicit retry', async () => {
  const f = fixture(withSubstitute(), new Set(), true, true); await f.edit();
  f.bomReads[0].reply.resolve(threeRowBom()); await f.flush(); await f.changeMaterial(0, 'SYN-ABS-B');
  await f.changeReason('Keep draft through reload error'); await f.confirmMaterial(); await f.mutationError(409);
  f.button('최신 계획 확인').props.onClick(); await f.flush(); f.bomReads[1].reply.reject(Error('SYNTHETIC read failure')); await f.flush();
  f.saveMaterial(); assert.equal(f.mutations.length, 0);
  assert.equal(rawSelects(f).length, 0); assert.equal(f.button('원료 확정').props.disabled, true);
  f.button('BOM 재조회').props.onClick(); await f.flush(); f.bomReads[2].reply.resolve(threeRowBom()); await f.flush();
  assert.equal(f.reason(), 'Keep draft through reload error'); assert.equal(rawSelects(f)[0].props.value, 'SYN-ABS-B');
  assert.equal(f.button('원료 확정').props.disabled, true); await f.confirmMaterial(); assert.equal(f.button('원료 확정').props.disabled, false);
  assert.equal(f.mutations.length, 0); assert.equal(f.calls.length, 0);
});


test('cross-range campaign total never replaces the selected daily material basis in read and edit views', async () => {
  const data = serviceWorkflowFixture(['disabled']);
  data.preview[0].members.push(serviceUid(999)); data.preview[0].quantity = '2300';
  data.preview[0].planned_end = '2026-10-12T08:00:00+08:00';
  const f = fixture(data); await f.expand();
  assert.match(f.text(), /일별 필요량 · 10-10 · 1000개 기준/);
  assert.match(f.text(), /조회 밖 계획 1건 · 기간을 넓혀 확인/);
  await f.edit();
  assert.match(f.text(), /일별 필요량 · 10-10 · 1000개 기준/);
  assert.match(f.text(), /조회 밖 계획 1건 · 기간을 넓혀 확인/);
  assert.match(f.text(), /20 kg/); assert.doesNotMatch(f.text(), /46 kg/);
  assert.equal(f.elements().some(node => node.type === 'select' && node.props['aria-label'] === '확인 날짜 / 계획량'), false);
  await f.language('zh'); assert.match(f.text(), /当日需求量 · 10-10 · 按1000个计算/);
  assert.match(f.text(), /范围外计划 1 项 · 扩大期间查看/); assert.match(f.text(), /20 kg/);
  await f.language('ko'); await f.changeReason('Daily scope confirmed'); await f.confirmMaterial(); f.saveMaterial();
  assert.equal(f.mutations[0].plan_id, data.rows[0].id); assert.equal(f.mutations[0].uid, data.rows[0].uid);
  assert.equal(f.mutations[0].quantity, undefined); assert.equal(f.calls.length, 0);
});

test('multi-day picker updates the visible daily basis and requirements without using campaign quantity', async () => {
  const data = serviceWorkflowFixture();
  data.rows[1].part_no = data.rows[0].part_no; data.rows[1].machine_name = data.rows[0].machine_name;
  data.rows[1].plan_date = '2026-10-11'; data.rows[1].planned_quantity = '1300';
  data.preview = [{ ...data.preview[0], members: data.rows.map(row => row.uid), quantity: '2300', planned_end: '2026-10-12T08:00:00+08:00' }];
  const f = fixture(data, new Set(), true, true); await f.edit(); f.bomReads[0].reply.resolve(serviceBomFixture()); await f.flush();
  assert.match(f.text(), /일별 필요량 · 10-10 · 1000개 기준/);
  const picker = f.elements().find(node => node.type === 'select' && node.props['aria-label'] === '확인 날짜 / 계획량'); assert.ok(picker);
  picker.props.onChange({ target: { value: data.rows[1].uid } }); await f.flush();
  assert.equal(f.bomReads[1].params.plan_id, data.rows[1].id);
  f.bomReads[1].reply.resolve({ ...serviceBomFixture(2), part_no: data.rows[0].part_no }); await f.flush();
  assert.match(f.text(), /일별 필요량 · 10-11 · 1300개 기준/);
  assert.match(f.text(), /26 kg/); assert.doesNotMatch(f.text(), /46 kg/);
  await f.changeReason('Second daily scope'); await f.confirmMaterial(); f.saveMaterial();
  assert.equal(f.mutations[0].plan_id, data.rows[1].id); assert.equal(f.mutations[0].uid, data.rows[1].uid);
  assert.equal(f.calls.length, 0);
});


test('missing Part row has no material editor or create selection', async () => {
  const data = serviceWorkflowFixture(['disabled']); data.rows[0].part_no = ''; data.preview[0].part_no = '';
  data.preview[0].blockers = ['missing_part'];
  const f = fixture(data); assert.match(f.text(), /생성 안 함\(Part 없음\)/);
  assert.equal(f.checkbox().props.disabled, true);
  assert.ok(!f.elements().some(node => String(node.props['aria-label']).startsWith('원료 선택')));
  assert.equal(f.button('③ 工单 생성·下发 0').props.disabled, true);
  assert.equal(f.bomReads.length, 0);
});

test('daily scope retains source defaults, skips warning rows in batch approval and never reads MES on render', async () => {
  const data = serviceWorkflowFixture();
  data.rows.forEach((row, i) => { row.approval = null; row.material_proposal = {
    bom_source: serviceBomFixture(row.id), inputs: [], material_options: serviceBomFixture(row.id).inputs, resource_code: row.machine_name,
    source: { kind: 'wj_confirmation', date: '2026-10-09', actor_name: 'SYNTHETIC QA', same_machine: true },
    warnings: i ? ['material_source_conflict'] : [], can_batch_approve: !i, proposal_hash: `hash-${i}`, refreshed_at: null,
  }; });
  const f = fixture(data); assert.equal(f.bomReads.length, 0);
  assert.equal(f.elements().filter(node => node.type === 'input' && node.props.type === 'date').length, 0);
  assert.ok(f.elements().some(node => node.props['aria-label'] === '계획일'));
  f.button('원료 모두 확인 (1)').props.onClick();
  assert.deepEqual(f.mutations[0].rows, [{ plan_id: data.rows[0].id, uid: data.rows[0].uid, version: data.rows[0].version, proposal_hash: 'hash-0' }]);
  assert.equal(f.mutations[0].action, 'approve_batch'); assert.equal(f.calls.length, 0);
});

test('explicit date refresh reads each distinct Part once and fixes the selected date', async () => {
  const data = serviceWorkflowFixture(); data.rows[1].part_no = data.rows[0].part_no;
  const f = fixture(data); f.button('선택일 원료 불러오기').props.onClick(); await f.flush();
  assert.equal(f.bomReads.length, 1); assert.equal(f.bomReads[0].params.action, 'refresh_materials');
  assert.equal(f.bomReads[0].params.force, true); assert.equal(f.bomReads[0].params.start, f.bomReads[0].params.end);
  assert.equal(f.calls.length, 0);
});

test('creation and downstream dispatch are shown independently; pending dispatch only permits readback', async () => {
  const data = serviceWorkflowFixture(['created']); data.requests[0].dispatch_state = 'uncertain'; data.requests[0].can_recheck = true;
  const f = fixture(data); assert.match(f.text(), /생성 성공/); assert.match(f.text(), /下发 불확실/);
  assert.equal(f.checkbox().props.disabled, true); assert.equal(f.button('MES 재조회').props.disabled, false);
  await f.language('zh'); assert.match(f.text(), /下发不确定/);
});

test('creation and dispatch permission denials are distinct, bilingual and never automatically resent', async () => {
  const creation = serviceWorkflowFixture(['failed']);
  creation.requests[0].blockers = ['permission_required']; creation.requests[0].can_send = false;
  const create = fixture(creation);
  assert.match(create.text(), /생성 · MES 권한 필요/); assert.equal(create.checkbox().props.disabled, true);
  await create.language('zh'); assert.match(create.text(), /创建 · 需开通 MES 权限/);
  assert.equal(create.calls.length, 0);
  for (const state of ['blocked', 'rejected', 'uncertain'] as const) {
    const data = serviceWorkflowFixture(['created']);
    Object.assign(data.requests[0], { dispatch_state: state, dispatch_attempt: state === 'blocked' ? 0 : 1,
      dispatch_blockers: ['permission_required'], can_send: false, can_recheck: true });
    const f = fixture(data); assert.match(f.text(), /생성 성공/); assert.match(f.text(), /下发 · MES 권한 필요/);
    assert.equal(f.checkbox().props.disabled, true);
    await f.language('zh'); assert.match(f.text(), /下发 · 需开通 MES 权限/);
    assert.equal(f.calls.length, 0);
  }
});

test('compact rows show campaign total while detail and editing retain daily material quantity', async () => {
  const data = serviceWorkflowFixture(['disabled']); data.preview[0].quantity = '2300'; data.preview[0].members.push(serviceUid(999));
  const source = threeRowBom(); data.rows[0].approval!.snapshot.bom_source = source;
  data.rows[0].approval!.snapshot.inputs = source.inputs.map(input => ({ ...data.rows[0].approval!.snapshot.inputs[0], ...input }));
  const f = fixture(data); assert.match(f.text(), /2,300/); assert.doesNotMatch(f.text(), /SYN-METAL-1/);
  f.open(); assert.match(f.text(), /SYNTHETIC METAL 1.*2000/); assert.match(f.text(), /SYNTHETIC METAL 2.*3000/);
  assert.doesNotMatch(f.text(), /4600|6900/);
  await f.edit(); assert.match(f.text(), /일별 필요량.*1000개 기준/); assert.match(f.text(), /20 kg/);
  assert.equal(f.calls.length, 0);
});


test('a replacement account during explicit source refresh stops later Parts and never approves anything', async () => {
  const f = fixture(serviceWorkflowFixture(), new Set(), true, true);
  f.button('선택일 원료 불러오기').props.onClick(); await f.flush(); assert.equal(f.bomReads.length, 1);
  f.replaceSession(); f.bomReads[0].reply.resolve(serviceBomFixture(1)); await f.flush();
  assert.equal(f.bomReads.length, 1); assert.match(f.text(), /조회 후 중단/);
  assert.equal(f.calls.length, 0); assert.equal(f.mutations.length, 0);
});

test('a stale material source version requires explicit current-plan reconciliation', async () => {
  const f = fixture(serviceWorkflowFixture(), new Set(), true, true); await f.edit();
  f.bomReads[0].reply.reject({ response: { status: 409 } }); await f.flush();
  assert.ok(f.button('최신 계획 확인')); assert.equal(f.button('원료 확정').props.disabled, true);
});


test('a later readonly creation confirmation unlocks one explicit dispatch without repeating creation', async () => {
  const data = serviceWorkflowFixture(['uncertain']); data.requests[0].can_recheck = true;
  const attempts = new Set([data.requests[0].uid]), f = fixture(data, attempts);
  f.button('MES 재조회').props.onClick();
  f.calls[0].reply.resolve({ uid: data.requests[0].uid, code: data.requests[0].work_order_code,
    state: 'created', mes_id: '17000000000000001', blockers: [], dispatch_state: 'not_sent', dispatch_attempt: 0 });
  await f.flush(); assert.equal(f.calls.length, 1, 'readback cannot dispatch automatically');
  const confirmed = structuredClone(data); Object.assign(confirmed.requests[0], {
    state: 'created', attempt: 1, mes_id: '17000000000000001', can_send: true, dispatch_state: 'not_sent', dispatch_attempt: 0,
  }); confirmed.preview[0].mes_id = '17000000000000001';
  await f.setData(confirmed); assert.equal(f.checkbox().props.disabled, false);
  f.button('下发 진행').props.onClick(); f.button('下发 진행').props.onClick(); await f.flush();
  assert.equal(f.calls.length, 2); assert.equal(f.calls[1].action, 'send'); assert.deepEqual(f.calls[1].uids, [data.requests[0].uid]);
  f.calls[1].reply.reject(Error('Synthetic dispatch timeout')); await f.flush();
  assert.equal(f.checkbox().props.disabled, true); assert.match(f.text(), /下发 불확실/);
  assert.ok(!f.elements().some(node => node.type === 'button' && node.props.children === '下发 진행'));
  const uncertain = structuredClone(confirmed); uncertain.requests[0].can_send = false;
  uncertain.requests[0].dispatch_state = 'uncertain'; uncertain.requests[0].dispatch_attempt = 1;
  await f.setData(uncertain); assert.equal(f.checkbox().props.disabled, true);
  f.button('MES 재조회').props.onClick(); assert.equal(f.calls[2].action, 'recheck');
  assert.equal(f.calls.filter(call => call.action === 'send').length, 1);
});


test('initial day choice uses tomorrow only for pending undispatched plans and never writes', async () => {
  for (const pendingTomorrow of [false, true]) {
    const data = serviceWorkflowFixture(); data.current_business_date = SERVICE_SCOPE.start; data.tomorrow_pending = pendingTomorrow;
    const f = fixture(data); await f.flush();
    const expected = pendingTomorrow ? '내일 준비' : '오늘 진행';
    assert.ok(f.elements().some(node => node.type === 'button' && node.props['aria-pressed'] === true
      && Array.isArray(node.props.children) && node.props.children[0] === expected));
    assert.equal(f.calls.length, 0); assert.equal(f.mutations.length, 0); assert.equal(f.bomReads.length, 0);
  }
});

test('date tab changes preserve dirty drafts until discard; parent date changes require explicit reconciliation', async () => {
  const f = fixture(); await f.edit(); await f.changeReason('Keep this date draft'); await f.confirmMaterial();
  const tomorrow = f.elements().find(node => node.type === 'button' && Array.isArray(node.props.children) && node.props.children[0] === '내일 준비')!;
  tomorrow.props.onClick(); await f.flush();
  assert.equal(f.reason(), 'Keep this date draft'); assert.ok(f.button('계속 편집')); assert.equal(f.calls.length, 0);
  f.button('계속 편집').props.onClick(); await f.flush();
  await f.date('2026-10-12');
  assert.equal(f.button('원료 확정').props.disabled, true); f.saveMaterial(); assert.equal(f.mutations.length, 0);
  assert.equal(f.reason(), 'Keep this date draft');
  f.button('기존 범위에서 계속 편집').props.onClick(); await f.flush();
  assert.equal(f.button('원료 확정').props.disabled, true, 'continuing the old date requires a new explicit confirmation');
  await f.confirmMaterial(); f.saveMaterial();
  assert.equal(f.mutations[0].action, 'approve'); assert.equal(f.mutations[0].plan_id, 1);
  assert.equal(f.calls.length, 0);
});


test('evidence chips fill one reason; only direct entry displays a required textbox', async () => {
  const f = fixture(); await f.edit();
  assert.equal(f.reason(), undefined);
  assert.equal(f.button('선택됨').props.disabled, true);
  assert.equal(f.button('선택됨').props.type, 'button');
  f.button('BOM 지정 원료').props.onClick(); await f.flush();
  assert.equal(f.reason(), undefined);
  assert.equal(f.button('BOM 지정 원료').props['aria-pressed'], true);
  await f.confirmMaterial(); f.saveMaterial();
  assert.equal(f.mutations[0].reason, 'BOM 지정 원료'); assert.equal(f.mutations[0].confirmed, true);
  f.button('지난번과 동일').props.onClick(); await f.flush();
  assert.equal(f.button('BOM 지정 원료').props['aria-pressed'], false);
  assert.equal(f.button('원료 확정').props.disabled, true, 'changing evidence clears confirmation');
  f.button('직접 입력').props.onClick(); await f.flush();
  assert.equal(f.reason(), ''); await f.confirmMaterial(); f.saveMaterial();
  assert.equal(f.mutations.length, 1, 'empty manual reason cannot approve');
  await f.changeReason('실물 확인'); await f.confirmMaterial(); f.saveMaterial();
  assert.equal(f.mutations[1].reason, '실물 확인');
  await f.language('zh'); f.button('BOM指定原料').props.onClick(); await f.flush();
  assert.equal(f.elements().some(node => node.type === 'input' && node.props['aria-label'] === '确认理由／依据'), false);
  assert.equal(f.button('BOM指定原料').props['aria-pressed'], true);
});

test('advanced material controls and progress are together inside a closed Details fold', async () => {
  const f = fixture(withSubstitute(), new Set(), true, true); await f.edit();
  f.bomReads[0].reply.resolve(threeRowBom()); await f.flush();
  const more = f.elements().find(node => node.type === 'details' && node.props.className === 'plan-workflow__more');
  assert.ok(more); assert.ok(!more.props.open);
  for (const name of ['plan-flow__timeline', 'plan-material-options__fixed', 'plan-material-options__blend', 'plan-material-options__search', 'plan-workflow__connection-fold']) {
    assert.ok(nodes(more).some(node => node.props.className === name), name);
  }
  const baseNodes = f.elements().filter(node => !nodes(more).includes(node));
  assert.ok(baseNodes.some(node => node.props.className === 'plan-material-options__choices'));
  assert.ok(baseNodes.some(node => node.props.className === 'plan-workflow__confirm-actions'));
});

test('BOM conflict is shown next to confirmation and forces a fresh source before re-confirming', async () => {
  const f = fixture(withSubstitute()); await f.edit(); await f.changeReason('keep this reason'); await f.confirmMaterial();
  f.saveMaterial(); await f.mutationError(409, 'mes_bom_changed');
  const actions = f.elements().find(node => node.props.className === 'plan-workflow__confirm-actions');
  assert.ok(nodes(actions).some(node => node.props.role === 'alert' && /원료 불러오기를 다시/.test(node.props.children)));
  assert.equal(f.reason(), 'keep this reason'); assert.equal(f.button('원료 확정').props.disabled, true);
  f.button('최신 계획 확인').props.onClick(); await f.flush();
  assert.equal(f.bomReads[1].params.force, true);
  assert.equal(f.button('원료 확정').props.disabled, true);
  await f.confirmMaterial(); assert.equal(f.button('원료 확정').props.disabled, false);
  assert.equal(f.calls.length, 0);
});

test('approve refreshes both projections and same-Part sequence 0 then 1 use distinct row identities', async () => {
  const data = serviceWorkflowFixture(); const accepted = structuredClone(data.rows[0].approval);
  data.requests = []; data.daily_order_machines = ['850T-1'];
  data.rows.forEach((row, index) => { row.part_no = 'ACQ30776309'; row.machine_name = '850T-1'; row.sequence = index; row.approval = null; });
  data.preview.forEach((group, index) => { group.part_no = 'ACQ30776309'; group.machine_name = '850T-1'; group.sequence = index; group.blockers = ['material_confirmation']; });
  const f = fixture(data, new Set(), true, true);
  const editRow = async (position: number) => {
    const row = f.elements().find(node => node.props['data-group-key'] === `synthetic-${position + 1}`)!;
    nodes(row).find(node => node.type === 'button')!.props.onClick(); await f.flush();
    f.bomReads[position].reply.resolve({ ...serviceBomFixture(position + 1), part_no: 'ACQ30776309' }); await f.flush();
    f.button('BOM 지정 원료').props.onClick(); await f.flush(); await f.confirmMaterial(); f.saveMaterial();
  };
  await editRow(0);
  const next = structuredClone(data); next.rows[0].approval = accepted; next.preview[0].blockers = [];
  await f.mutationSuccess({}, next);
  assert.deepEqual(f.invalidationKeys, [['production', 'plan-workflow'], ['production', 'plan-lifecycle']]);
  assert.equal(f.elements().some(node => node.props.id === 'plan-material-draft'), false);
  await editRow(1);
  assert.deepEqual(f.mutations.map(row => [row.plan_id, row.uid, row.version, row.confirmed]),
    data.rows.map(row => [row.id, row.uid, row.version, true]));
  assert.equal(f.calls.length, 0, 'approvals never create or send an order');
});


test('manual refresh also refreshes lifecycle while preserving an in-progress material draft', async () => {
  const f = fixture(); await f.edit(); await f.changeReason('Keep this draft');
  await f.button('새로고침').props.onClick(); await f.flush();
  assert.deepEqual(f.invalidationKeys, [['production', 'plan-lifecycle']]);
  assert.equal(f.reason(), 'Keep this draft'); assert.equal(f.state().dirty, true);
  assert.equal(f.calls.length, 0); assert.equal(f.mutations.length, 0);
});
