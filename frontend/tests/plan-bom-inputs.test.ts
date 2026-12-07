import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { createElement } from 'react';
import * as react from 'react';
import * as jsxRuntime from 'react/jsx-runtime';
import { renderToStaticMarkup } from 'react-dom/server';
import ts from 'typescript';
import { materialRequirement } from '../src/domains/production/plan-workflow-form.ts';
import type { PlanBomInputSelection, PlanBomInputsProps, PlanBomSource, PlanMaterialOption } from '../src/domains/production/components/PlanBomInputs.tsx';

const compiled = ts.transpileModule(readFileSync(new URL('../src/domains/production/components/PlanBomInputs.tsx', import.meta.url), 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX },
}).outputText;
const dependencies: Record<string, unknown> = { react, 'react/jsx-runtime': jsxRuntime,
  '../plan-workflow-form': { materialRequirement }, './plan-material-options.css': {},
  '@/components/ui/button': { Button: ({ children, variant: _variant, size: _size, ...props }: any) => createElement('button', props, children) } };
const component: Record<string, any> = {};
new Function('require', 'exports', compiled)((name: string) => { assert.ok(name in dependencies, name); return dependencies[name]; }, component);
const { PlanBomInputs, initialPlanBomInputs, isPlanBomSelectionValid, planMaterialOptions,
  choosePlanMaterial, arePlanBomRequirementsValid } = component;
const source: PlanBomSource = {
  id: '19000000000000001', version: '1.0', material_id: '19000000000000002', part_no: 'SYNTHETIC-PART', hash: 'synthetic-bom-hash',
  setup: { bom_version: '1.0', process_code: 'ZS10', process_num: '1', route_code: 'SYNTHETIC',
    output_unit_id: '19000000000000003', output_unit_name: 'EA', output_version: '' },
  inputs: [
    { source_row_id: '19000000000000011', seq: '1', material_id: '19000000000000101', material_code: 'RESIN-A', material_name: '원본 수지',
      material_version: '', unit_id: '19000000000000201', unit_name: 'KG', numerator: '0.429', denominator: '1', category_code: 'CAT-011', category_name: '原料', replaceable: true },
    { source_row_id: '19000000000000012', seq: '2', material_id: '19000000000000102', material_code: 'INSERT-A', material_name: '철물 A',
      material_version: '', unit_id: '19000000000000202', unit_name: 'EA', numerator: '3', denominator: '1', category_code: 'RAW', category_name: '原料', replaceable: false },
    { source_row_id: '19000000000000013', seq: '3', material_id: '19000000000000103', material_code: 'INSERT-B', material_name: '철물 B',
      material_version: '', unit_id: '19000000000000202', unit_name: 'EA', numerator: '1', denominator: '1', category_code: '', category_name: '', replaceable: false },
  ],
};
const options: PlanMaterialOption[] = [
  { ...source.inputs[0], source: { kind: 'bom', bom_rank: 1 } },
  { ...source.inputs[0], material_id: '19000000000000104', material_code: 'RESIN-B', material_name: '지난 확정 수지',
    source: { kind: 'wj_confirmation', date: '2026-12-06', same_machine: true, actor_name: 'SYNTHETIC' }, recommended: true },
];
type Element = { type: unknown; props: Record<string, any> };
const nodes = (value: any): Element[] => Array.isArray(value) ? value.flatMap(nodes)
  : value?.props ? [value, ...nodes(value.props.children)] : [];
const props = (overrides: Partial<PlanBomInputsProps> = {}): PlanBomInputsProps => ({
  source, options, quantity: '1920', value: initialPlanBomInputs(source, options), onChange: () => {}, ko: true, ...overrides,
});
const html = (overrides: Partial<PlanBomInputsProps> = {}) => renderToStaticMarkup(createElement(PlanBomInputs, props(overrides)));

test('shows designated candidates with provenance, exact requirements and immutable fixed materials', () => {
  const markup = html();
  assert.equal((markup.match(/type="radio"/g) || []).length, 2);
  assert.ok(!markup.includes('<select'));
  assert.ok(markup.includes('823.68 KG'));
  assert.ok(markup.includes('필요량 5760 EA') && markup.includes('필요량 1920 EA'));
  assert.ok(markup.includes('BOM 1순위') && markup.includes('지난 확인 · 12/06 · SYNTHETIC · 같은 설비'));
  assert.ok(markup.includes('고정 자재 2종 · BOM 그대로'));
  assert.equal(isPlanBomSelectionValid(source, options, initialPlanBomInputs(source, options)), true);
  assert.equal(arePlanBomRequirementsValid(source, options, initialPlanBomInputs(source, options), '1920'), true);
});

test('default follows the recommended server candidate; catalog never supplies additional choices', () => {
  assert.equal(initialPlanBomInputs(source, options)[0].material_code, 'RESIN-B');
  assert.equal(initialPlanBomInputs(source)[0].material_code, 'RESIN-A');
  assert.equal(planMaterialOptions(source, options).length, 2);
  assert.ok(!html().includes('INVENTORY-NOT-A-CANDIDATE'));
  const original = initialPlanBomInputs(source, options);
  let next: PlanBomInputSelection[] | undefined;
  nodes(PlanBomInputs(props({ value: original, onChange: value => { next = value; } })))
    .find(node => node.type === 'input' && node.props.type === 'radio')!.props.onChange();
  assert.equal(next?.[0].material_code, 'RESIN-A');
  assert.deepEqual(next?.slice(1), original.slice(1));
  assert.equal(original[0].material_code, 'RESIN-B');
});

test('four raw BOM alternatives form one slot: choose one, or blend up to three; fixed rows never drop', () => {
  const multi: PlanBomSource = { ...source, inputs: [...Array.from({ length: 4 }, (_, index) => ({ ...source.inputs[0],
    source_row_id: `raw-${index}`, material_id: `material-${index}`, material_code: `SYNTHETIC-ABS-${index}`, numerator: '0.84' })), ...source.inputs.slice(1)] };
  const candidates = planMaterialOptions(multi);
  const initial = initialPlanBomInputs(multi);
  assert.equal(initial.length, 3);
  assert.equal(initial.filter((row: PlanBomInputSelection) => row.material_code.startsWith('SYNTHETIC-ABS')).length, 1);
  assert.ok(html({ source: multi, options: candidates, quantity: '800', value: initial }).includes('672 KG'));
  let value = choosePlanMaterial(multi, candidates, initial, 'SYNTHETIC-ABS-1', true);
  assert.equal(value.length, 4);
  assert.equal(isPlanBomSelectionValid(multi, candidates, value), true);
  value = choosePlanMaterial(multi, candidates, value, 'SYNTHETIC-ABS-2', true);
  assert.deepEqual(choosePlanMaterial(multi, candidates, value, 'SYNTHETIC-ABS-3', true), value);
  assert.equal(isPlanBomSelectionValid(multi, candidates, [...value, { source_row_id: 'raw-3', material_code: 'SYNTHETIC-ABS-3' }]), false);
  assert.equal(choosePlanMaterial(multi, candidates, value, 'SYNTHETIC-ABS-3', false).length, 3);
});

test('rejects missing, duplicate, extra, unknown or tampered fixed rows and unknown raw candidates', () => {
  const original = initialPlanBomInputs(source, options);
  for (const value of [original.slice(1), [original[0], original[0], ...original.slice(1)], original.slice(0, 2),
    original.map((row: PlanBomInputSelection, index: number) => index === 1 ? { ...row, material_code: 'RESIN-B' } : row),
    original.map((row: PlanBomInputSelection, index: number) => index === 1 ? { ...row, numerator: '3' } : row),
    [{ ...original[0], material_code: 'OUTSIDE' }, ...original.slice(1)]]) {
    assert.equal(isPlanBomSelectionValid(source, options, value), false);
    assert.ok(html({ value }).includes('role="alert"'));
  }
  assert.deepEqual(choosePlanMaterial(source, options, original, 'OUTSIDE', false), original);
  const stale = original.slice(0, 2);
  assert.deepEqual(choosePlanMaterial(source, options, stale, 'RESIN-A', false), stale);
});

test('signed exception search selection needs a separate reason and exact token before confirmation', () => {
  const external: PlanMaterialOption = { ...options[0], material_id: 'external', material_code: 'EXTERNAL-ABS',
    source: { kind: 'search' }, search_token: 'synthetic-signed-search-token' };
  const all = [...options, external];
  const selected = choosePlanMaterial(source, all, initialPlanBomInputs(source, options), external.material_code, false);
  assert.equal(selected[0].search_token, external.search_token);
  assert.equal(isPlanBomSelectionValid(source, all, selected), false);
  selected[0].external_reason = '현장 재고 확인';
  assert.equal(isPlanBomSelectionValid(source, all, selected), true);
  assert.equal(isPlanBomSelectionValid(source, all, [{ ...selected[0], search_token: 'different' }, ...selected.slice(1)]), false);
  assert.equal(isPlanBomSelectionValid(source, options, selected), false);
  assert.ok(html({ options: all, value: selected }).includes('BOM 외 원료 사유 (필수)'));
});

test('disabled or structurally stale edits cannot mutate values; ratios only raw denominator one', () => {
  let changes = 0;
  for (const overrides of [{ disabled: true }, { value: initialPlanBomInputs(source, options).slice(0, 2) }]) {
    const tree = PlanBomInputs(props({ ...overrides, onChange: () => { changes += 1; } }));
    const radio = nodes(tree).find(node => node.type === 'input' && node.props.type === 'radio')!;
    assert.equal(radio.props.disabled, true); radio.props.onChange();
  }
  assert.equal(changes, 0);
  const original = initialPlanBomInputs(source, options);
  let changed: PlanBomInputSelection[] | undefined;
  const editor = nodes(PlanBomInputs(props({ onChange: value => { changed = value; } })))
    .find(node => node.type === 'input' && node.props.inputMode === 'decimal')!;
  editor.props.onChange({ target: { value: '0.4312500001' } });
  assert.equal(changed?.[0].numerator, '0.4312500001');
  assert.equal(isPlanBomSelectionValid(source, options, changed), true);
  assert.ok(html({ value: changed }).includes('828.000000192 KG'));
  for (const numerator of ['', '0', '-1', '1e-3', '0.12345678901', '0.42900000000']) {
    assert.equal(isPlanBomSelectionValid(source, options, [{ ...original[0], numerator }, ...original.slice(1)]), false, numerator);
  }
  const perTwo = { ...source, inputs: [{ ...source.inputs[0], denominator: '2' }] };
  assert.equal(isPlanBomSelectionValid(perTwo, [], [{ ...initialPlanBomInputs(perTwo)[0], numerator: '0.5' }]), false);
});

test('missing sources and imprecise requirements cannot confirm; fixed-only source stays immutable', () => {
  const absent = html({ source: null });
  assert.ok(absent.includes('role="alert"') && !absent.includes('<select') && !absent.includes('<input'));
  assert.equal(isPlanBomSelectionValid(null, options, []), false);
  assert.equal(arePlanBomRequirementsValid(source, options, initialPlanBomInputs(source, options), '0'), false);
  const repeating = { ...source, inputs: [{ ...source.inputs[0], numerator: '1', denominator: '3' }] };
  assert.equal(arePlanBomRequirementsValid(repeating, [], initialPlanBomInputs(repeating), '1'), false);
  assert.ok(!html({ source: repeating, options: [], value: initialPlanBomInputs(repeating), quantity: '1', ko: false }).includes('0.333'));
  const fixed = { ...source, inputs: source.inputs.slice(1) };
  const selection = initialPlanBomInputs(fixed);
  assert.equal(isPlanBomSelectionValid(fixed, [], selection), true);
  assert.ok(!html({ source: fixed, options: [], value: selection }).includes('<input'));
});

test('candidate deduplication is by material identity, not inventory entries, and unit/category must fit the slot', () => {
  const candidates = [...options, { ...options[0], material_code: 'SAME-ID' },
    { ...options[0], material_id: 'WRONG-UNIT', unit_id: 'OTHER' },
    { ...options[0], material_id: 'NON-RAW', category_code: 'CAT-099' }];
  assert.equal(planMaterialOptions(source, candidates).length, 2);
  const unknownCategory = { ...source, inputs: source.inputs.map(row => ({ ...row, category_code: 'ANY' })) };
  assert.equal(planMaterialOptions(unknownCategory, options).length, 0);
});

test('confirmation provenance formats dates in Korean and Chinese without losing actor evidence', () => {
  for (const date of ['2026-12-03', '2026-12-03T02:00:00+00:00']) {
    assert.equal(component.materialSourceLabel({ kind: 'wj_confirmation', date, actor_name: 'SYNTHETIC' }, true), '지난 확인 · 12/03 · SYNTHETIC');
    assert.equal(component.materialSourceLabel({ kind: 'wj_confirmation', date, actor_name: 'SYNTHETIC' }, false), '上次确认 · 12/03 · SYNTHETIC');
  }
});
