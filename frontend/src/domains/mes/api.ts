import { http } from "@/shared/api/http";

export type MesDataSource = "injection" | "machining" | "inventory";

export type TimeSlot = {
  hour_offset: number;
  time: string;
  label: string;
  interval_minutes?: number;
};

export type InjectionMachineInfo = {
  machine_number: number;
  machine_name: string;
  tonnage: string;
  display_name: string;
};

export type InjectionCycleEstimate = {
  cycle_time_seconds: number | null;
  accepted_shots: number;
  excluded_shots: number;
  version: string;
  window_start: string;
  window_end: string;
  latest_evidence_at: string | null;
  timestamp_basis: string[];
  warnings: string[];
};

export type InjectionProductionMatrix = {
  timestamp: string;
  time_slots: TimeSlot[];
  rollup_time_slots?: TimeSlot[];
  hourly_rollup_time_slots?: TimeSlot[];
  rollup_bucket_minutes?: number;
  interval_type?: "1min" | "2min" | "10min" | "30min" | "1hour" | "1day";
  columns?: number;
  machines: InjectionMachineInfo[];
  cumulative_production_matrix: Record<string, number[]>;
  actual_production_matrix: Record<string, number[]>;
  rollup_production_matrix?: Record<string, number[]>;
  rollup_source?: boolean;
  hourly_production_matrix?: Record<string, number[]>;
  hourly_rollup_source?: boolean;
  oil_temperature_matrix: Record<string, number[]>;
  power_kwh_matrix?: Record<string, number[]>;
  power_usage_matrix?: Record<string, number[]>;
  mes_source?: boolean;
  counter_policy?: string;
  power_counter_policy?: string;
  source_window?: { start: string; end: string; timezone: string };
  source_latest_at?: string | null;
  generated_at?: string | null;
  machine_sources?: Record<string, {
    status: "ok" | "stale" | "missing";
    latest_capacity_at: string | null;
    sample_count: number;
    observed_slot_count: number;
    total_slot_count: number;
  }>;
  cycle_time_estimates?: Record<string, InjectionCycleEstimate>;
  capacity_observed_matrix?: Record<string, boolean[]>;
  stored_rollup_policy?: string;
  warnings?: string[];
};

function asArray<T>(value: T[] | null | undefined): T[] {
  return Array.isArray(value) ? value : [];
}

function asNumberArrayRecord(value: unknown): Record<string, number[]> {
  if (!value || typeof value !== "object" || Array.isArray(value)) return {};
  return Object.fromEntries(
    Object.entries(value as Record<string, unknown>).map(([key, row]) => [
      key,
      Array.isArray(row) ? row.map((item) => Number(item) || 0) : [],
    ]),
  );
}

function normalizeInjectionProductionMatrix(data: Partial<InjectionProductionMatrix> | null | undefined): InjectionProductionMatrix {
  return {
    timestamp: data?.timestamp ?? new Date().toISOString(),
    time_slots: asArray(data?.time_slots),
    rollup_time_slots: data?.rollup_time_slots ? asArray(data.rollup_time_slots) : undefined,
    hourly_rollup_time_slots: data?.hourly_rollup_time_slots ? asArray(data.hourly_rollup_time_slots) : undefined,
    rollup_bucket_minutes: data?.rollup_bucket_minutes,
    interval_type: data?.interval_type,
    columns: data?.columns,
    machines: asArray(data?.machines),
    cumulative_production_matrix: asNumberArrayRecord(data?.cumulative_production_matrix),
    actual_production_matrix: asNumberArrayRecord(data?.actual_production_matrix),
    rollup_production_matrix: data?.rollup_production_matrix
      ? asNumberArrayRecord(data.rollup_production_matrix)
      : undefined,
    rollup_source: data?.rollup_source,
    hourly_production_matrix: data?.hourly_production_matrix
      ? asNumberArrayRecord(data.hourly_production_matrix)
      : undefined,
    hourly_rollup_source: data?.hourly_rollup_source,
    oil_temperature_matrix: asNumberArrayRecord(data?.oil_temperature_matrix),
    power_kwh_matrix: data?.power_kwh_matrix ? asNumberArrayRecord(data.power_kwh_matrix) : undefined,
    power_usage_matrix: data?.power_usage_matrix ? asNumberArrayRecord(data.power_usage_matrix) : undefined,
    mes_source: data?.mes_source,
    counter_policy: data?.counter_policy,
    power_counter_policy: data?.power_counter_policy,
    source_window: data?.source_window,
    source_latest_at: data?.source_latest_at,
    generated_at: data?.generated_at,
    machine_sources: data?.machine_sources,
    capacity_observed_matrix: data?.capacity_observed_matrix,
    cycle_time_estimates: data?.cycle_time_estimates,
    stored_rollup_policy: data?.stored_rollup_policy,
    warnings: data?.warnings,
  };
}

export type SnapshotUpdateStatus = {
  status?: "idle" | "running" | "completed" | "failed" | "skipped";
  job_id?: string;
  percent?: number;
  completed_steps?: number;
  total_steps?: number;
  last_slot?: string | null;
  error?: string;
};

export type InjectionMonitoringDatesResponse = {
  dates: string[];
  latest_timestamp: string | null;
  earliest_timestamp: string | null;
};

const MES_API_BASE_URL =
  import.meta.env.VITE_MES_API_BASE_URL ||
  (import.meta.env.DEV ? "https://wj-reporting.onrender.com/api" : "");

function mesEndpoint(path: string) {
  const baseUrl = MES_API_BASE_URL.trim().replace(/\/$/, "");
  if (!baseUrl || baseUrl === "/api") {
    return path;
  }
  return `${baseUrl}${path}`;
}

async function fetchInjectionProductionMatrix(
  date?: string,
  machineNumber?: number,
  profile?: "injection-board",
) {
  if (date) {
    try {
      const historicalParams = new URLSearchParams({
        interval: "10min",
        columns: "145",
        date,
      });
      if (machineNumber) historicalParams.set("machine_number", String(machineNumber));
      if (profile) historicalParams.set("profile", profile);
      const historicalResponse = await http.get<InjectionProductionMatrix>(
        mesEndpoint(`/injection/production-matrix/?${historicalParams.toString()}`),
        { skipAuth: true },
      );
      return normalizeInjectionProductionMatrix(historicalResponse.data);
    } catch {
      const historicalFallbackParams = new URLSearchParams({
        interval: "30min",
        columns: "49",
        date,
      });
      if (machineNumber) historicalFallbackParams.set("machine_number", String(machineNumber));
      if (profile) historicalFallbackParams.set("profile", profile);
      const historicalFallbackResponse = await http.get<InjectionProductionMatrix>(
        mesEndpoint(`/injection/production-matrix/?${historicalFallbackParams.toString()}`),
        { skipAuth: true },
      );
      return normalizeInjectionProductionMatrix(historicalFallbackResponse.data);
    }
  }

  try {
    const twoMinuteParams = new URLSearchParams({
      interval: "2min",
      columns: "721",
    });
    if (machineNumber) twoMinuteParams.set("machine_number", String(machineNumber));
    if (profile) twoMinuteParams.set("profile", profile);
    const twoMinuteResponse = await http.get<InjectionProductionMatrix>(
      mesEndpoint(`/injection/production-matrix/?${twoMinuteParams.toString()}`),
      { skipAuth: true },
    );
    return normalizeInjectionProductionMatrix(twoMinuteResponse.data);
  } catch {
    const fallbackParams = new URLSearchParams({
      interval: "10min",
      columns: "144",
    });
    if (machineNumber) fallbackParams.set("machine_number", String(machineNumber));
    if (profile) fallbackParams.set("profile", profile);
    const fallbackResponse = await http.get<InjectionProductionMatrix>(
      mesEndpoint(`/injection/production-matrix/?${fallbackParams.toString()}`),
      { skipAuth: true },
    );
    return normalizeInjectionProductionMatrix(fallbackResponse.data);
  }
}

/** Same production/coverage evidence, without unused oil and power telemetry. */
export async function getInjectionBoardMatrix(date?: string) {
  return fetchInjectionProductionMatrix(date, undefined, "injection-board");
}

export async function getInjectionProductionMatrix(machineNumber?: number) {
  return fetchInjectionProductionMatrix(undefined, machineNumber);
}

/** Small read-only window for per-machine coverage on the mould board. */
export async function getInjectionActivityCoverage() {
  const response = await http.get<InjectionProductionMatrix>(
    mesEndpoint("/injection/production-matrix/?interval=10min&columns=2"),
    { skipAuth: true },
  );
  return normalizeInjectionProductionMatrix(response.data);
}

export async function getInjectionProductionMatrixForDate(date: string) {
  return fetchInjectionProductionMatrix(date);
}

export async function getInjectionMonitoringDates() {
  const response = await http.get<InjectionMonitoringDatesResponse>(
    mesEndpoint("/injection/monitoring-dates/"),
    { skipAuth: true },
  );
  return {
    dates: asArray(response.data?.dates),
    latest_timestamp: response.data?.latest_timestamp ?? null,
    earliest_timestamp: response.data?.earliest_timestamp ?? null,
  };
}

export async function getInjectionUtilizationMatrix(columns = 336, endDate?: string) {
  const params = new URLSearchParams({
    interval: "1hour",
    columns: String(columns),
  });
  if (endDate) params.set("date", endDate);
  const response = await http.get<InjectionProductionMatrix>(
    mesEndpoint(`/injection/production-matrix/?${params.toString()}`),
    { skipAuth: true },
  );
  return normalizeInjectionProductionMatrix(response.data);
}

export async function getInjectionEnergyMatrix(columns = 193) {
  const params = new URLSearchParams({
    interval: "1hour",
    columns: String(columns),
  });
  const response = await http.get<InjectionProductionMatrix>(
    mesEndpoint(`/injection/production-matrix/?${params.toString()}`),
    { skipAuth: true },
  );
  return normalizeInjectionProductionMatrix(response.data);
}

export async function requestInjectionSnapshotUpdate() {
  const response = await http.post<SnapshotUpdateStatus>(
    mesEndpoint("/injection/update-recent-snapshots/"),
    { hours: 24, step_minutes: 2 },
    { skipAuth: true },
  );
  return response.data;
}

export async function getInjectionSnapshotUpdateStatus(jobId?: string) {
  const params = jobId ? `?job_id=${encodeURIComponent(jobId)}` : "";
  const response = await http.get<SnapshotUpdateStatus>(
    mesEndpoint(`/injection/update-recent-snapshots/status/${params}`),
    { skipAuth: true },
  );
  return response.data;
}
