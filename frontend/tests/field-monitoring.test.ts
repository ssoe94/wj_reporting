import assert from 'node:assert/strict';
import test from 'node:test';
import { FIELD_MONITORING_PATH, canAccessFieldMonitoring, isFieldMonitoringRoute } from '../src/domains/auth/field-monitoring-access.ts';
import { fieldText } from '../src/domains/field-monitoring/labels.ts';
import { exceptionRecordFilters, fieldStationBinding, filterFieldOverviewStations, recordParams, summarizeFieldOverviewStations } from '../src/domains/field-monitoring/model.ts';
import type { FieldOverviewStation } from '../src/domains/field-monitoring/model.ts';

function overviewStation(overrides: Partial<FieldOverviewStation>): FieldOverviewStation {
  return {
    station_id: 'synthetic', display_name: 'Synthetic', apps: [], location: '', line_note: '', enabled: true,
    connection: 'never', last_heartbeat_at: null, app_status: [], devices: [], outbox: null,
    production_counts: { ok: 0, ng: 0, error: 0, info: 0 }, non_production_count: 0,
    app_counts: [], exception_count: 0, clock_offset_seconds: null, warnings: [], ...overrides,
  };
}

test('unified status totals follow the same station, process and line intersection as daily output', () => {
  const stations = [
    overviewStation({ station_id: 'imm11', production_process: 'injection', injection_machine_number: 11 }),
    overviewStation({ station_id: 'assembly-a', production_process: 'assembly', assembly_line: 'A' }),
    overviewStation({ station_id: 'assembly-b', production_process: 'assembly', assembly_line: 'B' }),
    overviewStation({ station_id: 'unbound', production_process: null, assembly_line: 'B' }),
  ];
  const ids = (scope: { station?: string; process?: string; line?: string }) =>
    filterFieldOverviewStations(stations, scope).map(station => station.station_id);
  assert.deepEqual(ids({}), ['imm11', 'assembly-a', 'assembly-b', 'unbound']);
  assert.deepEqual(ids({ process: 'injection' }), ['imm11']);
  assert.deepEqual(ids({ line: 'B' }), ['assembly-b']);
  assert.deepEqual(ids({ process: 'assembly', line: 'A' }), ['assembly-a']);
  assert.deepEqual(ids({ station: 'imm11', process: 'assembly' }), []);
  assert.deepEqual(ids({ process: 'injection', line: 'B' }), []);
  assert.deepEqual(ids({ station: 'assembly-b', line: 'B' }), ['assembly-b']);
});

test('unified overview counts PCs once even when a PC has several app rows', () => {
  const stations = [
    overviewStation({ station_id: 'multi-app', connection: 'online', apps: ['weigh_label', 'vision_backcover'], exception_count: 2 }),
    overviewStation({ station_id: 'delayed', connection: 'stale', exception_count: 3 }),
    overviewStation({ station_id: 'disabled', enabled: false, connection: 'offline' }),
    overviewStation({ station_id: 'never' }),
  ];
  assert.deepEqual(summarizeFieldOverviewStations(stations), {
    registered_pc_count: 4, online_pc_count: 1, disconnected_pc_count: 3, exception_count: 5,
  });
  assert.deepEqual(summarizeFieldOverviewStations(filterFieldOverviewStations(stations, { station: 'multi-app' })), {
    registered_pc_count: 1, online_pc_count: 1, disconnected_pc_count: 0, exception_count: 2,
  });
  assert.deepEqual(summarizeFieldOverviewStations([]), {
    registered_pc_count: 0, online_pc_count: 0, disconnected_pc_count: 0, exception_count: 0,
  });
});

test('field monitoring navigation requires the dedicated permission or superuser status', () => {
  assert.equal(canAccessFieldMonitoring({ is_superuser: true }), true);
  assert.equal(canAccessFieldMonitoring({ can_access_field_monitoring: true }), true);
  assert.equal(canAccessFieldMonitoring({ is_superuser: true, is_active: false }), false);
  assert.equal(canAccessFieldMonitoring({ can_access_field_monitoring: false }), false);
  assert.equal(canAccessFieldMonitoring(null), false);
  assert.equal(isFieldMonitoringRoute('/injection/field-monitoring/?tab=records'), true);
  assert.equal(isFieldMonitoringRoute('/injection/%66ield-monitoring'), true);
  assert.equal(FIELD_MONITORING_PATH, '/quality/field-monitoring');
  assert.equal(isFieldMonitoringRoute('/quality/field-monitoring/?tab=records#filters'), true);
  assert.equal(isFieldMonitoringRoute('/quality/%66ield-monitoring'), true);
  assert.equal(isFieldMonitoringRoute('/quality/field-monitoring-extra'), false);
  assert.equal(isFieldMonitoringRoute('/quality/%ZZ'), false);
  assert.equal(isFieldMonitoringRoute('/injection/dashboard'), false);
});

test('station production binding retains older injection selections and clears unrelated targets', () => {
  const blank = { production_process: null, injection_machine_number: null, assembly_line: null };
  assert.deepEqual(fieldStationBinding({}), blank);
  assert.deepEqual(fieldStationBinding({ production_process: null, injection_machine_number: 10 }), blank);
  assert.deepEqual(fieldStationBinding({ injection_machine_number: 10 }), {
    ...blank, production_process: 'injection', injection_machine_number: 10,
  });
  assert.deepEqual(fieldStationBinding({ production_process: 'injection', assembly_line: 'B' }), {
    ...blank, production_process: 'injection',
  });
  assert.deepEqual(fieldStationBinding({ production_process: 'assembly', assembly_line: 'C', injection_machine_number: 11 }), {
    ...blank, production_process: 'assembly', assembly_line: 'C',
  });
});

test('exception navigation pins the selected PC and preserves cross-day evidence without copying cursor controls', () => {
  const filters = exceptionRecordFilters('2026-11-16', 'SYNTH-WS', {
    reason: 'print_submitted',
    job_id: 'CASE-0042',
    cycle_id: 'SYNTH-CYCLE',
    station: 'OTHER',
    from: '2026-11-15',
    to: '2026-11-17',
    page_size: '500',
    cursor: 'old-page',
  });
  assert.deepEqual(recordParams(filters), {
    from: '2026-11-15',
    to: '2026-11-17',
    station: 'SYNTH-WS',
    reason: 'print_submitted',
    job_id: 'CASE-0042',
    cycle_id: 'SYNTH-CYCLE',
  });
  assert.deepEqual(exceptionRecordFilters('2026-11-16', 'SYNTH-WS', {}), {
    from: '2026-11-16', to: '2026-11-16', station: 'SYNTH-WS',
  });
});

test('Stand correction evidence and unresolved records keep their selected scope for search and CSV', () => {
  assert.equal(fieldText('stand_late_ng', ko => ko), '늦은 불량 정정');
  assert.equal(fieldText('stand_late_ng', (_ko, zh) => zh), '延迟不良更正');
  const base = { from: '2026-11-28', to: '2026-11-29', station: 'SYNTH', app: 'vision_stand' };
  for (const fields of [{ cycle_id: '21', database_id: '22222222-2222-4222-8222-222222222222' },
    { reason: 'vision_incomplete', stand_unresolved: 'true' }]) {
    const scope = { ...base, ...fields };
    assert.deepEqual(recordParams(exceptionRecordFilters(base.from, base.station, scope)), scope);
  }
});

test('record and export filters preserve exact values and omit empty controls', () => {
  assert.deepEqual(recordParams({
    from: '2026-11-15', to: '2026-11-16', station: '', barcode: '00001234', mode: 'test',
  }), {
    from: '2026-11-15', to: '2026-11-16', mode: 'test', barcode: '00001234',
  });
});

test('record and export queries include historical archive only when selected', () => {
  const range = { from: '2025-09-01', to: '2025-09-30', station: 'SYNTH-WS' };
  assert.deepEqual(recordParams({ ...range, archive: '' }), range);
  assert.deepEqual(recordParams({ ...range, archive: 'true' }), { ...range, archive: 'true' });
});

test('record and export queries keep the selected scanner lane in the live and archive search', () => {
  const range = { from: '2025-09-01', to: '2025-09-30', station: 'SYNTH-WS' };
  assert.deepEqual(recordParams({ ...range, lane: '' }), range);
  assert.deepEqual(recordParams({ ...range, lane: 'B' }), { ...range, lane: 'B' });
  assert.deepEqual(
    recordParams({ ...range, lane: 'W', archive: 'true' }),
    { ...range, lane: 'W', archive: 'true' },
  );
});

test('explicit cross-PC issuance evidence keeps both stations in the records and CSV query', () => {
  const reserved = exceptionRecordFilters('2026-11-17', 'SYNTH-WS', {
    station: '', part_no: 'SYNTH-PART', type: 'label.reserved', issuer_namespace: 'TST',
    label_print_date: '2026-11-17', from: '2026-11-16', to: '2026-11-17',
  });
  assert.deepEqual(recordParams(reserved), {
    from: '2026-11-16', to: '2026-11-17', part_no: 'SYNTH-PART', type: 'label.reserved',
    issuer_namespace: 'TST', label_print_date: '2026-11-17',
  });
  const reads = exceptionRecordFilters('2026-11-17', 'SYNTH-WS', {
    station: '', barcode: '0000123400', issuance_scan: 'true',
  });
  assert.deepEqual(recordParams(reads), {
    from: '2026-11-17', to: '2026-11-17', barcode: '0000123400', issuance_scan: 'true',
  });
});
