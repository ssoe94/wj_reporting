import assert from 'node:assert/strict';
import test from 'node:test';
import {
  assemblySparklinesRequest, readAssemblySparklines, fetchAssemblySparklines, assemblySparklineDisplay, assemblyTableProductivity,
  type AssemblySparklineAnchor, type AssemblyRecordSparklinesResponse,
} from '../src/domains/assembly/record-sparklines.ts';

const anchor: AssemblySparklineAnchor = { id: 9, part_no: 'ABJ30117206', date: '2026-12-02' };
function response(): AssemblyRecordSparklinesResponse {
  return { limit: 10, results: [{ record_id: anchor.id, part_no: anchor.part_no, count: 3, valid_count: 2, points: [
    { id: 7, date: '2026-11-30', line_no: 'A', workers: 3, uph: 0 },
    { id: 8, date: '2026-12-01', line_no: 'B', workers: null, uph: null },
    { id: 9, date: '2026-12-02', line_no: 'B', workers: 3, uph: 185.4 },
  ] }] };
}

test('visible-page request sorts and deduplicates IDs with stable bounded identity', () => {
  const second = { ...anchor, id: 6 };
  const first = assemblySparklinesRequest([anchor, second, anchor]);
  const reversed = assemblySparklinesRequest([second, anchor]);
  assert.deepEqual(first.queryKey, reversed.queryKey);
  assert.deepEqual(first.params, { record_ids: '6,9' });
  assert.throws(() => assemblySparklinesRequest([]));
  assert.throws(() => assemblySparklinesRequest([{ ...anchor, id: 0 }]));
  assert.throws(() => assemblySparklinesRequest([anchor, { ...anchor, part_no: 'different' }]));
  assert.throws(() => assemblySparklinesRequest(Array.from({ length: 101 }, (_, i) => ({ ...anchor, id: i + 1 }))));
  assert.notDeepEqual(first.queryKey, assemblySparklinesRequest([second, { ...anchor, date: '2026-12-01' }]).queryKey);
});

test('bounded chronological response preserves server precision, null time and legitimate zero output', () => {
  const value = response();
  assert.equal(readAssemblySparklines(value, [anchor]), value);
  const history = value.results[0];
  const display = assemblySparklineDisplay(history);
  assert.deepEqual(display.points.map(point => point.id), [7, 9]);
  assert.equal(display.points[0].uph, 0);
  assert.equal(display.points[1].uph, 185.4);
  assert.equal(display.average, 0);
  assert.equal(display.delta, null);
  assert.equal(history.points.length, 3);
  assert.equal(history.points[1].uph, null);
});

test('validator rejects wrong parts, duplicate/missing anchors, future records and inconsistent coverage', () => {
  const mutations: Array<(value: AssemblyRecordSparklinesResponse) => void> = [
    value => { value.results[0].part_no = 'OTHER'; },
    value => { value.results = []; },
    value => { value.results.push(value.results[0]); },
    value => { value.results[0].record_id = 99; },
    value => { value.results[0].points[1].date = '2026-12-03'; },
    value => { value.results[0].points[1].id = 10; value.results[0].points[1].date = anchor.date; },
    value => { value.results[0].points.reverse(); },
    value => { value.results[0].points[1].id = 7; },
    value => { value.results[0].points[2].id = 8; },
    value => { value.results[0].count = 4; },
    value => { value.results[0].valid_count = 3; },
    value => { value.results[0].points[0].uph = Number.NaN; },
    value => { value.results[0].points[0].workers = -1; },
  ];
  for (const mutate of mutations) { const value = response(); mutate(value); assert.throws(() => readAssemblySparklines(value, [anchor])); }
});

test('empty/all-null and single-point histories have explicit states without manufactured zeroes', () => {
  const empty = response(); empty.results[0] = { record_id: anchor.id, part_no: anchor.part_no, count: 0, valid_count: 0, points: [] };
  assert.equal(readAssemblySparklines(empty, [anchor]), empty);
  assert.deepEqual(assemblySparklineDisplay(empty.results[0]).points, []);
  const one = response(); one.results[0].points = [one.results[0].points[2]]; one.results[0].count = 1; one.results[0].valid_count = 1;
  assert.equal(readAssemblySparklines(one, [anchor]), one);
  assert.equal(assemblySparklineDisplay(one.results[0]).points.length, 1);
  assert.equal(assemblySparklineDisplay(one.results[0]).average, null);
  one.results[0].points[0].uph = null; one.results[0].valid_count = 0;
  assert.deepEqual(assemblySparklineDisplay(readAssemblySparklines(one, [anchor]).results[0]).points, []);
});

test('latest missing UPH does not falsely compare the preceding valid value as current', () => {
  const history = response().results[0]; history.points[0].uph = 120; history.points[2].uph = null;
  const display = assemblySparklineDisplay(history);
  assert.deepEqual(display.points.map(point => point.id), [7]);
  assert.equal(display.average, 120);
  assert.equal(display.delta, null);
});

test('fetch issues one batch request and forwards abort through the existing transport', async () => {
  const controller = new AbortController(); const value = response(); let calls = 0;
  const result = await fetchAssemblySparklines([anchor], controller.signal, async (url, options) => {
    calls += 1; assert.equal(url, '/assembly/reports/uph-sparklines/');
    assert.deepEqual(options.params, { record_ids: '9' }); assert.equal(options.signal, controller.signal);
    return { data: value };
  });
  assert.equal(calls, 1); assert.equal(result, value);
  const pending = fetchAssemblySparklines([anchor], controller.signal, (_url, options) => new Promise((_resolve, reject) => {
    options.signal.addEventListener('abort', () => reject(new Error('aborted')), { once: true });
  }));
  controller.abort(); await assert.rejects(pending, /aborted/);
});

test('table UPH/UPPH preserve server results, valid zero, and missing-time/staffing distinction', () => {
  assert.deepEqual(assemblyTableProductivity({ operation_time: 60, workers: 3, uph: 185.4, upph: 61.7 }), { uph: 185.4, upph: 61.7 });
  assert.deepEqual(assemblyTableProductivity({ operation_time: 60, workers: 3, uph: 0, upph: 0 }), { uph: 0, upph: 0 });
  assert.deepEqual(assemblyTableProductivity({ operation_time: 0, workers: 3, uph: 0, upph: 0 }), { uph: null, upph: null });
  assert.deepEqual(assemblyTableProductivity({ operation_time: 60, workers: 0, uph: 20, upph: 0 }), { uph: 20, upph: null });
  assert.deepEqual(assemblyTableProductivity({ operation_time: 60, workers: -1, uph: 20, upph: 0 }), { uph: 20, upph: null });
  assert.deepEqual(assemblyTableProductivity({ operation_time: 60, workers: 3, uph: Number.NaN }), { uph: null, upph: null });
});
