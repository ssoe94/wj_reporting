import assert from 'node:assert/strict';
import test from 'node:test';
import {
  assemblyAnalysisChartRecords, assemblyAnalysisRequest, fetchAssemblyAnalysis, readAssemblyAnalysis,
  type AssemblyAnalysisResponse, type AssemblyAnalysisSelection,
} from '../src/domains/assembly/part-analysis.ts';

const selection: AssemblyAnalysisSelection = { partNo: 'EAJ65748201', includeSimilar: false, limit: 100 };
function response(): AssemblyAnalysisResponse {
  return {
    part_no: selection.partNo, include_similar: false, limit: 100, count: 1,
    parts: [{ part_no: selection.partNo, count: 1 }],
    summary: { count: 1, uph: 75.8, workers: 3.2, achievement: 94.8, defect: 0.31 },
    results: [{
      id: 2, date: '2026-12-03', line_no: 'A01', model: 'TEST', part_no: selection.partNo,
      plan_qty: 100, actual_qty: 90, total_defect_qty: 1, operation_time: 60, workers: 3, note: '',
      // Deliberately different from browser-recomputed values: server metrics must be preserved.
      uph: 75.8, achievement_rate: 94.8, defect_rate: 0.31,
    }],
  };
}

test('query identity separates exact/similar mode, all limits, and every selected part', () => {
  const keys = new Set<string>();
  for (const partNo of ['EAJ65748201', 'EAJ65748202']) {
    for (const includeSimilar of [false, true]) {
      for (const limit of [20, 50, 100] as const) {
        keys.add(JSON.stringify(assemblyAnalysisRequest({ partNo, includeSimilar, limit }).queryKey));
      }
    }
  }
  assert.equal(keys.size, 12);
  assert.deepEqual(assemblyAnalysisRequest({ ...selection, partNo: ' eaj65748201 ' }).params, {
    part_no: 'EAJ65748201', include_similar: false, limit: 100,
  });
  assert.throws(() => assemblyAnalysisRequest({ ...selection, partNo: '' }));
});

test('contract rejects a prior selection response instead of showing it under new controls', () => {
  assert.throws(() => readAssemblyAnalysis(response(), { ...selection, includeSimilar: true }));
  assert.throws(() => readAssemblyAnalysis(response(), { ...selection, limit: 20 }));
  assert.throws(() => readAssemblyAnalysis(response(), { ...selection, partNo: 'EAJ65748202' }));
  const wrongPart = response();
  wrongPart.results[0].part_no = 'EAJ65748202';
  assert.throws(() => readAssemblyAnalysis(wrongPart, selection));
  wrongPart.include_similar = true;
  wrongPart.parts = [{ part_no: 'EAJ65748202', count: 1 }];
  assert.equal(readAssemblyAnalysis(wrongPart, { ...selection, includeSimilar: true }), wrongPart);
  wrongPart.results[0].part_no = 'EAJ65748301';
  assert.throws(() => readAssemblyAnalysis(wrongPart, { ...selection, includeSimilar: true }));
});

test('server summaries and chronological chart points preserve zero, null, and supplied precision', () => {
  const value = response();
  value.results.push({ ...value.results[0], id: 1, date: '2026-12-02', uph: null, achievement_rate: 0, defect_rate: null });
  value.count = 2;
  value.summary.count = 2;
  value.parts[0].count = 2;
  const accepted = readAssemblyAnalysis(value, selection);
  assert.equal(accepted.summary, value.summary);
  const chart = assemblyAnalysisChartRecords(accepted.results);
  assert.deepEqual(chart.map(row => row.id), [1, 2]);
  assert.equal(chart[0].uph, null);
  assert.equal(chart[0].achievement, 0);
  assert.equal(chart[0].defect, null);
  assert.equal(chart[1].uph, 75.8);
  assert.equal(chart[1].achievement, 94.8);
  assert.equal(chart[1].defect, 0.31);
  assert.deepEqual(value.results.map(row => row.id), [2, 1]);
});

test('empty is valid, while missing or non-finite server metrics fail visibly', () => {
  const empty = response();
  empty.results = [];
  empty.parts = [];
  empty.count = 0;
  empty.summary = { count: 0, uph: null, workers: null, achievement: null, defect: null };
  assert.equal(readAssemblyAnalysis(empty, selection), empty);
  const malformed = response();
  malformed.summary.uph = Number.NaN;
  assert.throws(() => readAssemblyAnalysis(malformed, selection));
  const missing = response();
  delete (missing.results[0] as Partial<typeof missing.results[0]>).defect_rate;
  assert.throws(() => readAssemblyAnalysis(missing, selection));
});

test('request forwards cancellation and query params through the existing API transport', async () => {
  const controller = new AbortController();
  const value = response();
  const result = await fetchAssemblyAnalysis(selection, controller.signal, async (url, options) => {
    assert.equal(url, '/assembly/reports/historical-performance/');
    assert.equal(options.signal, controller.signal);
    assert.deepEqual(options.params, { part_no: 'EAJ65748201', include_similar: false, limit: 100 });
    return { data: value };
  });
  assert.equal(result, value);
  const pending = fetchAssemblyAnalysis(selection, controller.signal, (_url, options) => new Promise((_resolve, reject) => {
    options.signal.addEventListener('abort', () => reject(new Error('aborted')), { once: true });
  }));
  controller.abort();
  await assert.rejects(pending, /aborted/);
});

test('anchored modal selection sends the row ID and isolates cached histories for every limit/mode', async () => {
  const anchored = { ...selection, anchorId: 2 };
  const value = { ...response(), anchor_id: 2 };
  assert.notDeepEqual(assemblyAnalysisRequest(selection).queryKey, assemblyAnalysisRequest(anchored).queryKey);
  assert.notDeepEqual(assemblyAnalysisRequest(anchored).queryKey, assemblyAnalysisRequest({ ...anchored, anchorId: 3 }).queryKey);
  for (const limit of [20, 50, 100] as const) for (const includeSimilar of [false, true]) {
    assert.equal(assemblyAnalysisRequest({ ...anchored, limit, includeSimilar }).params.anchor_id, 2);
  }
  await fetchAssemblyAnalysis(anchored, new AbortController().signal, async (_url, options) => {
    assert.equal(options.params.anchor_id, 2); return { data: value };
  });
  assert.equal(readAssemblyAnalysis(value, anchored), value);
  assert.throws(() => readAssemblyAnalysis(response(), anchored));
  assert.throws(() => readAssemblyAnalysis({ ...value, anchor_id: 3 }, anchored));
  assert.throws(() => assemblyAnalysisRequest({ ...selection, anchorId: 0 }));
  assert.throws(() => assemblyAnalysisRequest({ ...selection, anchorId: 1.5 }));
});
