import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import ts from 'typescript';
import * as history from '../src/domains/assembly/history-deviation.ts';
import * as historyView from '../src/components/history-deviation-view.ts';
import * as machineNames from '../src/domains/injection/machine-name.ts';
import * as format from '../src/domains/injection/overview-format.ts';
import type { InjectionOverviewRow, InjectionProductionOverview } from '../src/domains/injection/production-overview.ts';

type Element = { type: unknown; props: Record<string, any> };
const nodes = (value: any): Element[] => Array.isArray(value) ? value.flatMap(nodes) : value?.props ? [value, ...nodes(value.props.children)] : [];
const text = (value: any): string => Array.isArray(value) ? value.map(text).join(' ') : value?.props ? text(value.props.children) : typeof value === 'string' || typeof value === 'number' ? String(value) : '';
const compile = (name: string) => ts.transpileModule(readFileSync(new URL(`../src/domains/injection/${name}.tsx`, import.meta.url), 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX },
}).outputText;
const overviewCode = compile('InjectionProductionOverview');
const kpisCode = compile('InjectionProductionKpis');
const jsx = { jsx: (type: unknown, props: any) => ({ type, props }), jsxs: (type: unknown, props: any) => ({ type, props }) };
const row: InjectionOverviewRow = {
  plan_id: 1, sequence: 1, part_no: 'SYN-PART', model_name: 'SYNTHETIC', lot_no: '', cavity: 1,
  planned_qty: 100, observed_qty: 90, achievement: 90, expected_qty_by_time: 100, status: 'shortfall',
  standard_ct: 60, standard_sample_count: 20, standard_setup_id: null, standard_source: 'part_recent_20',
  actual_ct: 62, ct_delta_pct: 3.3, positive_interval_seconds: 620, accepted_shots: 10,
};
function data(): InjectionProductionOverview {
  const metric = { value: null, comparison: null, delta: null, unit: '%p', valid_day_count: 0 };
  return {
    schema_version: 'synthetic-hotfix', generated_at: '2026-12-05T11:00:00Z',
    scope: { date: '2026-12-04', is_closed: true, reference_time: '2026-12-05T00:00:00Z', time_progress_rate: 100,
      machine_no: null, comparison_dates: [], history_scope: 'recent_10_production_days_within_120_days_before_selected_date' },
    machine_options: [{ machine_no: 1, machine_name: '850T-1' }],
    page_kpis: { achievement: metric, observed_qty: metric, ct_slow_parts: metric, ct_efficiency: metric,
      utilization: metric, attention_parts: metric, planned_qty: 100, expected_qty_by_time: 100,
      gap_to_time_qty: -10, gap_to_time_rate_pp: -10, pace_status: 'behind', running_machines: 0,
      planned_machines: 1, mes_missing_machines: 0, idle_minutes: null, missing_minutes: null },
    trend: [], machines: [{ machine_no: 1, machine_name: '850T-1', state: 'stopped', planned_qty: 100,
      observed_qty: 90, achievement: 90, observed_minutes: null, active_minutes: null, missing_minutes: null,
      idle_minutes: null, utilization: null, top_reasons: [], rows: [{ ...row }] }],
    part_histories: { 'SYN-PART': [] }, history_pending: ['SYN-PART'],
  };
}
function fixture(payload = data(), lang = 'ko') {
  const states: any[] = [];
  let cursor = 0;
  const modules: Record<string, any> = {
    'react/jsx-runtime': jsx,
    react: { useState: (initial: any) => { const index = cursor++; if (!(index in states)) states[index] = typeof initial === 'function' ? initial() : initial;
      return [states[index], (value: any) => { states[index] = value; }]; },
      useEffect: () => {}, useMemo: (fn: () => unknown) => fn(), useRef: () => ({ current: null }) },
    'lucide-react': { BarChart3: 'icon', ClipboardList: 'icon', RefreshCw: 'icon', Search: 'icon', X: 'icon', ChevronRight: 'icon' },
    '@/i18n': { useLang: () => ({ lang }) }, '@/components/HistoryDeviationSparkline': { default: 'history-sparkline' },
    '@/components/history-deviation-view': historyView, '@/domains/assembly/history-deviation': history,
    '@/domains/production/downtime-reasons': { injectionDowntimeReasonLabels: {} }, './machine-name': machineNames,
    './overview-format': format, './InjectionProductionKpis': { default: 'kpis' }, './InjectionProductionTrend': { default: 'trend' },
  };
  const load = (code: string) => {
    const exports: Record<string, any> = {};
    new Function('require', 'exports', 'window', code)((name: string) => { assert.ok(name in modules, name); return modules[name]; }, exports,
      { matchMedia: () => ({ matches: false }) });
    return exports.default;
  };
  const Overview = load(overviewCode), Kpis = load(kpisCode);
  const render = () => { cursor = 0; return Overview({ data: payload, onDateChange: () => {}, onRefresh: () => {}, refreshing: false }); };
  return { render, kpis: () => Kpis({ data: payload, attentionOnly: false, onAttentionToggle: () => {} }) };
}

test('pending history remains distinct from an empty prepared history and can open analysis', () => {
  const payload = data(), f = fixture(payload);
  const pending = nodes(f.render()).find(node => node.type === 'button' && node.props['aria-label'] === 'SYN-PART · 이력 준비 중');
  assert.ok(pending); assert.equal(pending.props['aria-haspopup'], 'dialog');
  assert.equal(nodes(f.render()).filter(node => node.type === 'history-sparkline').length, 0);
  pending.props.onClick();
  const dialog = nodes(f.render()).find(node => node.type === 'dialog');
  assert.match(text(dialog), /이력 준비 중/);
  assert.doesNotMatch(text(dialog), /생산 이력이 없습니다|0 개 생산일/);
  payload.history_pending = [];
  const ready = f.render();
  assert.equal(nodes(ready).filter(node => node.type === 'history-sparkline').length, 1);
  assert.match(text(nodes(ready).find(node => node.type === 'dialog')), /생산 이력이 없습니다/);
  assert.doesNotMatch(text(ready), /이력 준비 중/);
});

test('prepared points replace pending state without losing chronological history or CT direction', () => {
  const payload = data(), f = fixture(payload);
  nodes(f.render()).find(node => node.type === 'button' && node.props['aria-label'] === 'SYN-PART · 이력 준비 중')!.props.onClick();
  payload.history_pending = [];
  payload.part_histories['SYN-PART'] = [{ date: '2026-12-02', ct: 60 }, { date: '2026-12-03', ct: 63 }];
  const ready = f.render(), spark = nodes(ready).find(node => node.type === 'history-sparkline');
  assert.deepEqual(spark?.props.points.map((point: any) => [point.date, point.value]), [['2026-12-02', 60], ['2026-12-03', 63]]);
  assert.equal(spark?.props.colorDirection, 'lower-is-better');
  const dialog = text(nodes(ready).find(node => node.type === 'dialog'));
  assert.match(dialog, /2026-12-02.*60.*2026-12-03.*63/);
  assert.doesNotMatch(dialog, /이력 준비 중|이력이 없습니다/);
});

test('standard cells display the saved baseline and actual production-day count, not a frontend history average', () => {
  for (const count of [5, 9, 20]) {
    const payload = data();
    Object.assign(payload.machines[0].rows[0], { standard_sample_count: count, standard_ct: 62.7 });
    payload.part_histories['SYN-PART'] = [{ date: '2026-12-02', ct: 10 }, { date: '2026-12-03', ct: 20 }];
    const cell = nodes(fixture(payload).render()).find(node => node.type === 'td' && node.props['data-label'] === '기준 C/T');
    assert.equal(cell?.props.title, `최근 ${count}회 평균`);
    assert.match(text(cell), /62\.7\s*s/);
  }
});

test('insufficient baseline is unknown and historical registry values are not relabelled as recent averages', () => {
  const payload = data();
  Object.assign(payload.machines[0].rows[0], { standard_sample_count: 4, standard_ct: null, ct_delta_pct: null });
  let cell = nodes(fixture(payload).render()).find(node => node.type === 'td' && node.props['data-label'] === '기준 C/T');
  assert.equal(cell?.props.title, '이력 부족');
  assert.equal(text(cell).trim(), '—');
  const historical: InjectionOverviewRow['standard_source'][] = ['machine_part_registered', 'machine_part_approved', 'machine_part', 'part_fallback_approved', 'part_fallback'];
  for (const source of historical) {
    Object.assign(payload.machines[0].rows[0], { standard_ct: 60, standard_sample_count: 0, standard_source: source });
    cell = nodes(fixture(payload).render()).find(node => node.type === 'td' && node.props['data-label'] === '기준 C/T');
    assert.equal(cell?.props.title, '이전 기준값');
  }
});

test('same-Part rows display shared measured CT without recalculating server KPI totals', () => {
  const payload = data();
  payload.machines[0].rows.push({ ...payload.machines[0].rows[0], plan_id: 2, sequence: 2, lot_no: 'ANOTHER-LOT' });
  payload.page_kpis.ct_efficiency.value = 77.7;
  const f = fixture(payload);
  const cells = nodes(f.render()).filter(node => node.type === 'td' && node.props['data-label'] === '실측 C/T');
  assert.equal(cells.length, 2);
  assert.ok(cells.every(cell => cell.props.title === '같은 업무일 · 설비 · Part의 실측 평균 (LOT·순번 공통)'));
  assert.ok(cells.every(cell => /62/.test(text(cell))));
  assert.match(text(f.kpis()), /C\/T 효율\s+77\.7/);
  assert.match(text(f.kpis()), /기준=최근 20회 평균/);
});

test('Chinese pending, baseline sample count and insufficient history use the same contract', () => {
  const payload = data(); payload.machines[0].rows[0].standard_sample_count = 7;
  const f = fixture(payload, 'zh');
  const pending = nodes(f.render()).find(node => node.type === 'button' && node.props['aria-label'] === 'SYN-PART · 历史记录准备中');
  assert.ok(pending); pending.props.onClick();
  assert.match(text(nodes(f.render()).find(node => node.type === 'dialog')), /历史记录准备中/);
  let cell = nodes(f.render()).find(node => node.type === 'td' && node.props['data-label'] === '基准C/T');
  assert.equal(cell?.props.title, '最近7次平均');
  assert.match(text(f.kpis()), /基准=最近20次平均/);
  payload.machines[0].rows[0].standard_ct = null;
  cell = nodes(f.render()).find(node => node.type === 'td' && node.props['data-label'] === '基准C/T');
  assert.equal(cell?.props.title, '历史不足');
});

test('expired raw coverage stays unknown in machine and KPI utilization', () => {
  const f = fixture();
  const runtime = nodes(f.render()).find(node => node.props.className === 'ipo-runtime');
  assert.match(text(runtime), /가동률\s+—\s+·\s+비가동\s+—/);
  assert.doesNotMatch(text(runtime), /0%|0h|NaN/);
  const utilization = nodes(f.kpis()).filter(node => node.type === 'div').find(node => text(node).startsWith('설비 가동률'));
  assert.match(text(utilization), /설비 가동률\s+—.*비가동 합\s+—/);
  assert.doesNotMatch(text(utilization), /NaN|0%|0h/);
});
