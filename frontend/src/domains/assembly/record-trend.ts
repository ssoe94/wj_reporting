/** Server-computed, date-bucketed production metrics. No source records are recalculated here. */
export interface AssemblyDailyMetrics {
  count: number;
  plan_qty: number;
  actual_qty: number;
  total_defect_qty: number;
  shortfall: number;
  achievement_rate: number | null;
  defect_rate: number | null;
  uph: number | null;
}

export interface AssemblyDailyPoint extends AssemblyDailyMetrics {
  date: string;
}

export interface AssemblyDailyPerformance {
  start_date: string;
  end_date: string;
  days: 14 | 30;
  summary: AssemblyDailyMetrics;
  results: AssemblyDailyPoint[];
}

export type AssemblyTrendMetric = 'achievement_rate' | 'volume' | 'uph' | 'defect_rate';

/** No-record calendar days are compressed; a null metric on a recorded day stays null. */
export function assemblyRecordedTrendDays(points: AssemblyDailyPoint[]): AssemblyDailyPoint[] {
  return points.filter(point => point.count > 0).sort((a, b) => a.date.localeCompare(b.date));
}

export function assemblyAchievementDomain(points: AssemblyDailyPoint[]): [number, number] {
  const values = points.flatMap(point => point.achievement_rate !== null && Number.isFinite(point.achievement_rate)
    ? [point.achievement_rate] : []);
  return [Math.max(0, Math.floor(Math.min(100, ...values) - 3)), Math.ceil(Math.max(100, ...values) + 3)];
}

export function assemblyTrendValue(value: number | null | undefined, digits = 0, suffix = ''): string {
  return value == null || !Number.isFinite(value) ? '—' : `${value.toLocaleString('en-US', {
    minimumFractionDigits: digits, maximumFractionDigits: digits,
  })}${suffix}`;
}
