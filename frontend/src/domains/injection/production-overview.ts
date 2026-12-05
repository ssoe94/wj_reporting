export interface InjectionOverviewMetric {
  value: number | null;
  comparison: number | null;
  delta: number | null;
  unit: string;
  valid_day_count: number;
}
export interface InjectionOverviewMachineOption { machine_no: number; machine_name: string }
export interface InjectionOverviewTrendPoint {
  date: string;
  is_closed: boolean;
  planned_qty: number;
  observed_qty: number | null;
  achievement: number | null;
  utilization: number | null;
}
export type InjectionOverviewRowStatus = 'complete' | 'running' | 'waiting' | 'delayed' | 'shortfall' | 'unavailable';
export interface InjectionOverviewRow {
  plan_id: number;
  sequence: number;
  part_no: string;
  model_name: string | null;
  lot_no: string | null;
  cavity: number | null;
  planned_qty: number;
  observed_qty: number | null;
  achievement: number | null;
  expected_qty_by_time: number | null;
  status: InjectionOverviewRowStatus;
  standard_ct: number | null;
  standard_sample_count: number;
  standard_setup_id: number | null;
  standard_source: 'part_recent_20' | 'machine_part_approved' | 'part_fallback_approved' | 'machine_part_registered' | 'machine_part' | 'part_fallback' | null;
  actual_ct: number | null;
  ct_delta_pct: number | null;
  // Shared business-date/machine/Part evidence, repeated across matching plan rows.
  // Never sum these row fields to calculate machine or page totals.
  positive_interval_seconds: number | null;
  accepted_shots: number | null;
}
export interface InjectionOverviewMachine extends InjectionOverviewMachineOption {
  state: 'running' | 'stopped' | 'no_plan';
  planned_qty: number;
  observed_qty: number | null;
  achievement: number | null;
  observed_minutes: number | null;
  active_minutes: number | null;
  idle_minutes: number | null;
  missing_minutes: number | null;
  utilization: number | null;
  top_reasons: Array<{ code: string; minutes: number }>;
  rows: InjectionOverviewRow[];
}
export interface InjectionOverviewHistoryPoint { date: string; ct: number | null }
export interface InjectionProductionOverview {
  schema_version: string;
  generated_at: string;
  scope: {
    date: string;
    is_closed: boolean;
    reference_time: string;
    time_progress_rate: number | null;
    machine_no: number | null;
    comparison_dates: string[];
    history_scope: 'recent_10_production_days_within_120_days_before_selected_date';
  };
  machine_options: InjectionOverviewMachineOption[];
  page_kpis: {
    achievement: InjectionOverviewMetric;
    observed_qty: InjectionOverviewMetric;
    ct_slow_parts: InjectionOverviewMetric;
    ct_efficiency: InjectionOverviewMetric;
    utilization: InjectionOverviewMetric;
    attention_parts: InjectionOverviewMetric;
    planned_qty: number;
    expected_qty_by_time: number | null;
    gap_to_time_qty: number | null;
    gap_to_time_rate_pp: number | null;
    pace_status: 'ahead' | 'behind' | 'on_track' | 'no_plan';
    running_machines: number;
    planned_machines: number;
    mes_missing_machines: number;
    idle_minutes: number | null;
    missing_minutes: number | null;
  };
  trend: InjectionOverviewTrendPoint[];
  machines: InjectionOverviewMachine[];
  part_histories: Record<string, InjectionOverviewHistoryPoint[]>;
  history_pending: string[];
}
