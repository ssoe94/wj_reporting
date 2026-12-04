import assert from 'node:assert/strict';
import test from 'node:test';
import { assemblyAchievementDomain, assemblyRecordedTrendDays, assemblyTrendValue } from '../src/domains/assembly/record-trend.ts';
import type { AssemblyDailyPoint } from '../src/domains/assembly/record-trend.ts';

const point = (date: string, count: number, rate: number | null): AssemblyDailyPoint => ({
  date, count, achievement_rate: rate, plan_qty: 100, actual_qty: 90,
  total_defect_qty: 1, shortfall: 10, defect_rate: 1.1, uph: 90,
});

test('record-only axis keeps real dates and recorded-day nulls without adding weekend or holiday values', () => {
  const rows = [point('2026-12-02', 1, null), point('2026-11-30', 0, null), point('2026-11-29', 1, 0)];
  assert.deepEqual(assemblyRecordedTrendDays(rows).map(row => [row.date, row.achievement_rate]), [
    ['2026-11-29', 0], ['2026-12-02', null],
  ]);
  assert.equal(rows[0].date, '2026-12-02');
});

test('achievement axis always includes the target and does not clip zero or above-target production', () => {
  assert.deepEqual(assemblyAchievementDomain([point('2026-12-01', 1, 95)]), [92, 103]);
  assert.deepEqual(assemblyAchievementDomain([point('2026-12-01', 1, 0), point('2026-12-02', 1, 180)]), [0, 183]);
  assert.deepEqual(assemblyAchievementDomain([point('2026-12-01', 1, null)]), [97, 103]);
});

test('unavailable metrics remain a dash while legitimate zero keeps its unit', () => {
  assert.equal(assemblyTrendValue(null, 1, '%'), '—');
  assert.equal(assemblyTrendValue(undefined), '—');
  assert.equal(assemblyTrendValue(NaN), '—');
  assert.equal(assemblyTrendValue(0, 1, '%'), '0.0%');
  assert.equal(assemblyTrendValue(1200.54, 1), '1,200.5');
});
