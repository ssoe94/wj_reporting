import type { FieldFilters } from './model';

export type FieldDailyHour = {
  hour: number;
  label: string;
  processed: number | null;
  previous: number | null;
  disconnected: boolean;
  elapsed: boolean;
  observed?: number | null;
  previous_observed?: number | null;
};

/** Unknown-mode observations are independent of production, including UPH. */
export type FieldObservation = {
  processed: number;
  ok: number;
  ng: number;
  error_events: number;
  info_events: number;
  duplicate_count: number;
  part_mismatch_count: number;
  defect_rate: number | null;
  active_hours: number;
  average_uph: number;
  peak_uph: number;
};

export type FieldDailyRow = {
  observation?: FieldObservation;
  station_id: string;
  display_name: string;
  location: string;
  line_note: string;
  enabled: boolean;
  production_process: string | null;
  injection_machine_number: number | null;
  assembly_line: string | null;
  app: string;
  connection: 'online' | 'stale' | 'offline' | 'never';
  last_received_at: string | null;
  app_state: string | null;
  part_numbers: string[];
  record_count: number;
  processed: number;
  ok: number;
  ng: number;
  error_events: number;
  info_events: number;
  clock_suspect_count: number;
  non_production_count: number;
  unknown_quantity_count: number;
  conflicted_count: number;
  defect_rate: number | null;
  job_count: number | null;
  job_basis: 'part_segments' | 'job_id' | 'part_changes';
  active_hours: number;
  average_uph: number | null;
  peak_uph: number | null;
  hours: FieldDailyHour[];
  extras: {
    labels_issued: number;
    untracked_dispatches: number;
    reread_confirmed: number;
    reread_unconfirmed: number;
    scan_missing_estimate: number;
    reread_unmatched: number;
    weight_deviations: number;
    p95_ms: number | null;
    held_count: number;
    tray_count?: number;
    pending_products?: number;
    scan_count: number;
    duplicate_count: number;
    part_mismatch_count: number;
  };
};

export type FieldDailySummary = {
  business_date: string;
  comparison_date: string;
  timezone: 'Asia/Shanghai';
  starts_at: string;
  ends_at: string;
  generated_at: string;
  rows: FieldDailyRow[];
};

export type FieldTrendRow = Pick<FieldDailyRow,
  'app' | 'processed' | 'ok' | 'ng' | 'average_uph' | 'active_hours' | 'record_count' | 'unknown_quantity_count' | 'observation'
  | 'non_production_count' | 'clock_suspect_count' | 'conflicted_count'
> & { extras: Pick<FieldDailyRow['extras'], 'scan_count' | 'duplicate_count' | 'reread_confirmed'> };

export type FieldDailyTrend = {
  business_date: string;
  station_id: string;
  days: { day: string; rows: FieldTrendRow[] }[];
};

export type FieldDailyScope = {
  day: string;
  station?: string;
  process?: string;
  line?: string;
};

export type RecordScope = 'production' | 'observed' | 'all';
export type FieldDailySearch = (row: FieldDailyRow, scope?: RecordScope) => void;

export function dailySummaryRecordFilters(day: string, row: Pick<FieldDailyRow, 'station_id' | 'app'>,
  scope: RecordScope = 'production'): FieldFilters {
  const base = { from: day, to: day, station: row.station_id, app: row.app };
  if (scope === 'all') return base;
  if (scope === 'observed') return row.app === 'barcode'
    ? { ...base, mode: 'unknown', type: 'scan.recorded' }
    : { ...base, mode: 'unknown', type: 'vision.cycle', reason: 'slv_camera_result' };
  return { ...base, mode: 'production' };
}

/** Chart geometry only. Missing comparison observations stay separate SVG paths. */
export function dailyComparisonSegments(hours: FieldDailyHour[], scale: number): string[] {
  const paths: string[] = [];
  let current = '';
  hours.forEach((hour, index) => {
    if (hour.previous === null) {
      if (current) paths.push(current);
      current = '';
      return;
    }
    const x = 10 + index * 20;
    const y = 88 - (hour.previous / scale) * 70;
    current += `${current ? ' L' : 'M'}${x},${y}`;
  });
  if (current) paths.push(current);
  return paths;
}
