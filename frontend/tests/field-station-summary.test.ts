import assert from 'node:assert/strict';
import test from 'node:test';
import { firstStationRowIndexes, stationDetailId, stationSummaryFacts } from '../src/domains/field-monitoring/station-summary.ts';
import type { FieldOverviewStation } from '../src/domains/field-monitoring/model.ts';

const station: FieldOverviewStation = {
  station_id: 'SYNTH-11', display_name: 'Synthetic 11', apps: ['barcode', 'weigh_label'], location: '', line_note: '', enabled: true,
  connection: 'online', last_heartbeat_at: '2026-12-09T08:00:00+08:00',
  app_status: [{ app: 'barcode', version: '1', mode: 'production', state: 'running', last_work_at: null }],
  devices: [{ app: 'barcode', device: 'A', state: 'connected', last_input_at: null },
    { app: 'weigh_label', device: 'SCALE', state: 'fault', last_input_at: null },
    { app: 'weigh_label', device: 'PRINTER', state: 'disconnected', last_input_at: null }],
  outbox: { pending_count: 5, oldest_occurred_at: null, state: 'backoff' },
  production_counts: { ok: 0, ng: 0, error: 0, info: 0 }, non_production_count: 0,
  app_counts: [], exception_count: 0, clock_offset_seconds: null, warnings: [],
};

test('PC card counts registered and reported apps once and does not infer unreported app state', () => {
  const result = stationSummaryFacts(station);
  assert.equal(result.appCount, 2);
  assert.equal(result.runningApps, 1);
  assert.equal(result.unknownApps, 1);
  assert.equal(result.deviceIssues, 2);
  assert.equal(result.pending, 5);
});

test('missing heartbeat or failed overview leaves operating, device and queue facts unknown', () => {
  for (const result of [stationSummaryFacts({ ...station, last_heartbeat_at: null }), stationSummaryFacts(station, false)]) {
    assert.equal(result.runningApps, null);
    assert.equal(result.deviceIssues, null);
    assert.equal(result.pending, null);
    assert.equal(result.appCount, 2);
  }
  assert.equal(stationSummaryFacts(station, false).connection, null);
  assert.equal(stationSummaryFacts({ ...station, devices: [] }).deviceIssues, null);
});

test('a station with multiple app rows gets one stable first-detail anchor', () => {
  const result = firstStationRowIndexes([{ station_id: 'SYNTH-A' }, { station_id: 'SYNTH-A' }, { station_id: 'SYNTH-B' }]);
  assert.equal(result.size, 2);
  assert.equal(result.get('SYNTH-A'), 0);
  assert.equal(result.get('SYNTH-B'), 2);
  assert.equal(stationDetailId('SYNTH-A'), 'field-station-detail-SYNTH-A');
});
