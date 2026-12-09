export const FIELD_APPS = ['barcode', 'weigh_label', 'vision_backcover', 'vision_capture', 'vision_uv', 'vision_stand'] as const;
export const FIELD_RESULTS = ['ok', 'ng', 'error', 'info'] as const;
export const FIELD_MODES = ['production', 'test', 'demo', 'preview', 'manual', 'unknown'] as const;
export const FIELD_LANES = ['A', 'B', 'W'] as const;
export const FIELD_TYPES = [
  'scan.recorded', 'weigh.result', 'label.reserved', 'label.dispatched', 'label.reread',
  'queue.partial_flush', 'vision.cycle', 'vision.batch', 'capture.pair', 'capture.single',
  'app.started', 'app.stopped', 'device.state', 'mode.changed', 'config.applied',
  'operator.action', 'backup.completed', 'backup.failed',
] as const;

export type FieldResult = typeof FIELD_RESULTS[number];
export type FieldFilterKey = typeof FIELD_FILTER_KEYS[number];
export type FieldFilters = Partial<Record<FieldFilterKey, string>> & { from: string; to: string };

const FIELD_FILTER_KEYS = [
  'from', 'to', 'station', 'app', 'type', 'result', 'reason', 'mode', 'lane', 'barcode', 'serial', 'part_no', 'job_id', 'cycle_id', 'database_id', 'stand_unresolved', 'seen_before_reset',
  'issuer_namespace', 'label_print_date', 'issuance_scan', 'archive',
] as const;

export function recordParams(filters: FieldFilters) {
  return Object.fromEntries(FIELD_FILTER_KEYS.flatMap((key) => filters[key] ? [[key, filters[key]]] : []));
}

export function exceptionRecordFilters(day: string, station: string, filters: Record<string, string>): FieldFilters {
  const from = filters.from || day;
  const to = filters.to || day;
  return { ...recordParams({ ...filters, from, to }), from, to, station: filters.station === '' ? '' : station };
}


export type WorkstationModule = 'barcode' | 'vision' | 'weigh' | 'companion' | 'vision_stand';
export type WorkstationPreset = 'barcode' | 'vision' | 'vision_barcode' | 'weigh' | 'vision_weigh' | 'stand_inspection' | 'custom';
export type WorkstationConfig = {
  preset: WorkstationPreset;
  modules: WorkstationModule[];
  language: 'ko' | 'zh';
};

export const FIELD_ASSEMBLY_LINES = ['A', 'B', 'C', 'D'] as const;

export type FieldProductionProcess = 'injection' | 'assembly';
export type FieldAssemblyLine = typeof FIELD_ASSEMBLY_LINES[number];
type FieldStationBinding = {
  production_process?: FieldProductionProcess | null;
  injection_machine_number?: number | null;
  assembly_line?: FieldAssemblyLine | null;
};

export function fieldStationBinding(station: FieldStationBinding): Required<FieldStationBinding> {
  const process = station.production_process === undefined && station.injection_machine_number != null
    ? 'injection'
    : station.production_process ?? null;
  return {
    production_process: process,
    injection_machine_number: process === 'injection' ? station.injection_machine_number ?? null : null,
    assembly_line: process === 'assembly' ? station.assembly_line ?? null : null,
  };
}

export type FieldStationDraft = FieldStationBinding & {
  station_id: string;
  display_name: string;
  apps: string[];
  location: string;
  line_note: string;
  workstation?: WorkstationConfig | null;
  enabled: boolean;
};

export type FieldStation = FieldStationDraft & {
  created_at: string;
  updated_at: string;
  credential_active: boolean;
};

export type FieldIssuerDraft = {
  namespace: string;
  part_no: string;
  station_id: string | null;
  program: string;
  pc_note: string;
  reason: string;
};

export type FieldSerialCeiling = { print_date: string; serial_floor: number };

export type FieldIssuerAssignment = FieldIssuerDraft & {
  id: number;
  assigned_at: string;
  stopped_at: string | null;
  released_at: string | null;
  stop_reason: string;
  release_reason: string;
  ceilings: FieldSerialCeiling[];
};

export type FieldOverviewStation = FieldStationDraft & {
  connection: 'online' | 'stale' | 'offline' | 'never';
  last_heartbeat_at: string | null;
  app_status: { app: string; version: string | null; mode: string; state: string; last_work_at: string | null }[];
  devices: { app: string; device: string; state: string; last_input_at: string | null }[];
  outbox: {
    pending_count: number | null;
    oldest_occurred_at: string | null;
    last_ack_at?: string | null;
    state: string;
  } | null;
  production_counts: Record<FieldResult, number>;
  non_production_count: number;
  app_counts: {
    app: string;
    production_counts: Record<FieldResult, number>;
    non_production_count: number;
  }[];
  exception_count: number;
  clock_offset_seconds: number | null;
  warnings: string[];
};

export type FieldOverviewSummary = {
  registered_pc_count: number;
  online_pc_count: number;
  disconnected_pc_count: number;
  exception_count: number;
};

export type FieldOverview = {
  business_date: string;
  stations: FieldOverviewStation[];
  summary: FieldOverviewSummary;
};

/** Match the daily read API's scope without treating each app as another PC. */
export function filterFieldOverviewStations(stations: FieldOverviewStation[], scope: {
  station?: string; process?: string; line?: string;
}): FieldOverviewStation[] {
  return stations.filter(station => {
    const binding = fieldStationBinding(station);
    return (!scope.station || station.station_id === scope.station)
      && (!scope.process || binding.production_process === scope.process)
      && (!scope.line || (binding.production_process === 'assembly' && binding.assembly_line === scope.line));
  });
}

export function summarizeFieldOverviewStations(stations: FieldOverviewStation[]): FieldOverviewSummary {
  return {
    registered_pc_count: stations.length,
    online_pc_count: stations.filter(station => station.connection === 'online').length,
    disconnected_pc_count: stations.filter(station => station.connection !== 'online').length,
    exception_count: stations.reduce((count, station) => count + station.exception_count, 0),
  };
}

export type FieldException = {
  station_id: string;
  display_name: string;
  reason: string;
  count: number;
  filters: Record<string, string>;
};

export type FieldEvent = {
  id: number;
  station_id: string;
  app: string;
  type: string;
  result: FieldResult;
  reason: string;
  mode: string;
  lane: typeof FIELD_LANES[number] | null;
  occurred_at: string;
  received_at: string;
  business_date: string;
  barcode: string | null;
  serial: string | null;
  part_no: string | null;
  status_raw: string | null;
  clock_suspect: boolean;
  clock_offset_seconds: number | null;
  ref: Record<string, unknown>;
  detail: Record<string, unknown>;
};

export type IssuedToken = { station_id: string; token: string };
