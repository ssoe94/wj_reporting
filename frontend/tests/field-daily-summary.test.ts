import assert from 'node:assert/strict';
import test from 'node:test';
import { dailyComparisonSegments, dailySummaryRecordFilters } from '../src/domains/field-monitoring/daily-summary.ts';
import type { FieldDailyHour } from '../src/domains/field-monitoring/daily-summary.ts';

test('daily summary drilldown preserves the selected business date, exact station and app, and production mode', () => {
  assert.deepEqual(dailySummaryRecordFilters('2026-12-08', { station_id: 'imm11-vision', app: 'vision_stand' }), {
    from: '2026-12-08', to: '2026-12-08', station: 'imm11-vision', app: 'vision_stand', mode: 'production',
  });
});

test('comparison lines leave missing hours blank instead of connecting or zero-filling them', () => {
  const hours: FieldDailyHour[] = [10, 0, null, 20, null].map((previous, index) => ({
    hour: index + 8, label: `${index + 8}:00`, processed: null, previous, disconnected: false, elapsed: true,
  }));
  assert.deepEqual(dailyComparisonSegments(hours, 20), ['M10,53 L30,88', 'M70,18']);
  assert.deepEqual(dailyComparisonSegments(hours.map(hour => ({ ...hour, previous: null })), 1), []);
});

test('observations open the corresponding unknown-mode source rather than an empty production query', () => {
  const day = '2026-12-16';
  const base = { from: day, to: day, station: 'assembly55-barcode', app: 'barcode' };
  const scan = { station_id: base.station, app: base.app };
  assert.deepEqual(dailySummaryRecordFilters(day, scan, 'observed'),
    { ...base, mode: 'unknown', type: 'scan.recorded' });
  assert.deepEqual(dailySummaryRecordFilters(day, scan, 'all'), base);
  assert.deepEqual(dailySummaryRecordFilters(day, { ...scan, app: 'vision_backcover' }, 'observed'),
    { ...base, app: 'vision_backcover', mode: 'unknown', type: 'vision.cycle', reason: 'slv_camera_result' });
});
