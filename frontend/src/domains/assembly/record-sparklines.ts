export interface AssemblySparklineAnchor {
  id: number;
  part_no: string;
  date: string;
}

export interface AssemblySparklinePoint {
  id: number;
  date: string;
  line_no: string;
  workers: number | null;
  uph: number | null;
}

export interface AssemblyRecordSparkline {
  record_id: number;
  part_no: string;
  count: number;
  valid_count: number;
  points: AssemblySparklinePoint[];
}

export interface AssemblyRecordSparklinesResponse {
  limit: 10;
  results: AssemblyRecordSparkline[];
}

const object = (value: unknown): value is Record<string, unknown> => value !== null && typeof value === 'object' && !Array.isArray(value);
const id = (value: unknown): value is number => typeof value === 'number' && Number.isSafeInteger(value) && value > 0;
const metric = (value: unknown): value is number | null => value === null || (typeof value === 'number' && Number.isFinite(value) && value >= 0);
const count = (value: unknown): value is number => typeof value === 'number' && Number.isInteger(value) && value >= 0;
const date = (value: unknown): value is string => typeof value === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(value);

/** Stable, bounded request identity: one request for the visible page, never one per row. */
export function assemblySparklinesRequest(anchors: readonly AssemblySparklineAnchor[]) {
  const unique = new Map<number, AssemblySparklineAnchor>();
  for (const anchor of anchors) {
    if (!id(anchor.id) || !date(anchor.date) || typeof anchor.part_no !== 'string' || !anchor.part_no.trim()) {
      throw new Error('Invalid assembly sparkline anchor');
    }
    const previous = unique.get(anchor.id);
    if (previous && (previous.part_no !== anchor.part_no || previous.date !== anchor.date)) {
      throw new Error('Conflicting assembly sparkline anchors');
    }
    unique.set(anchor.id, anchor);
  }
  if (unique.size < 1 || unique.size > 100) throw new Error('Assembly sparklines require 1 to 100 records');
  const ordered = [...unique.values()].sort((a, b) => a.id - b.id);
  return {
    queryKey: ['assembly-record-sparklines', ordered] as const,
    params: { record_ids: ordered.map(anchor => anchor.id).join(',') },
    anchors: ordered,
  };
}

/** Validate bounded chronological histories and preserve every supplied null/zero. */
export function readAssemblySparklines(value: unknown, anchors: readonly AssemblySparklineAnchor[]): AssemblyRecordSparklinesResponse {
  const requested = new Map(assemblySparklinesRequest(anchors).anchors.map(anchor => [anchor.id, anchor]));
  if (!object(value) || value.limit !== 10 || !Array.isArray(value.results) || value.results.length !== requested.size) {
    throw new Error('Invalid assembly sparklines response');
  }
  const seen = new Set<number>();
  for (const result of value.results) {
    if (!object(result) || !id(result.record_id) || seen.has(result.record_id)) throw new Error('Invalid assembly sparkline result');
    const anchor = requested.get(result.record_id);
    if (!anchor || result.part_no !== anchor.part_no || !count(result.count) || result.count > 10
      || !count(result.valid_count) || !Array.isArray(result.points) || result.count !== result.points.length) {
      throw new Error('Invalid assembly sparkline result');
    }
    seen.add(result.record_id);
    let previous: AssemblySparklinePoint | undefined;
    let valid = 0;
    const pointIds = new Set<number>();
    for (const point of result.points) {
      if (!object(point) || !id(point.id) || pointIds.has(point.id) || !date(point.date)
        || typeof point.line_no !== 'string' || !metric(point.workers) || !metric(point.uph)
        || point.date > anchor.date || (point.date === anchor.date && point.id > anchor.id)
        || (previous && (point.date < previous.date || (point.date === previous.date && point.id <= previous.id)))) {
        throw new Error('Invalid assembly sparkline point');
      }
      pointIds.add(point.id);
      if (point.uph !== null) valid += 1;
      previous = point as unknown as AssemblySparklinePoint;
    }
    if (valid !== result.valid_count || (previous && (previous.id !== anchor.id || previous.date !== anchor.date))) {
      throw new Error('Invalid assembly sparkline coverage');
    }
  }
  return value as unknown as AssemblyRecordSparklinesResponse;
}

type SparklineGet = (url: string, options: {
  params: { record_ids: string };
  signal: AbortSignal;
}) => Promise<{ data: unknown }>;

export async function fetchAssemblySparklines(anchors: readonly AssemblySparklineAnchor[], signal: AbortSignal, get: SparklineGet) {
  const request = assemblySparklinesRequest(anchors);
  const { data } = await get('/assembly/reports/uph-sparklines/', { params: request.params, signal });
  return readAssemblySparklines(data, request.anchors);
}

/** The curve connects valid observations only; raw records remain available for coverage and dates. */
export function assemblySparklineDisplay(history: AssemblyRecordSparkline) {
  const points = history.points.filter((point): point is AssemblySparklinePoint & { uph: number } => point.uph !== null);
  const prior = history.points.slice(0, -1).flatMap(point => point.uph === null ? [] : [point.uph]);
  const average = prior.length ? prior.reduce((sum, value) => sum + value, 0) / prior.length : null;
  const latest = history.points.at(-1)?.uph ?? null;
  const delta = latest !== null && average !== null && average > 0 ? (latest / average - 1) * 100 : null;
  const values = points.map(point => point.uph);
  const min = values.length ? Math.min(...values) : 0;
  const max = values.length ? Math.max(...values) : 1;
  const padding = Math.max(1, (max - min) * .2, (average ?? latest ?? 0) * .035);
  return { points, average, delta, domain: [Math.max(0, min - padding), max + padding] as [number, number] };
}

/** Keep the existing server calculation, including its rounding, and distinguish missing inputs from true zero. */
export function assemblyTableProductivity(report: { operation_time?: number; workers?: number; uph?: number; upph?: number }) {
  const validTime = typeof report.operation_time === 'number' && Number.isFinite(report.operation_time) && report.operation_time > 0;
  const validWorkers = typeof report.workers === 'number' && Number.isFinite(report.workers) && report.workers > 0;
  const uph = validTime && typeof report.uph === 'number' && Number.isFinite(report.uph) && report.uph >= 0 ? report.uph : null;
  const upph = validTime && validWorkers && typeof report.upph === 'number' && Number.isFinite(report.upph) && report.upph >= 0 ? report.upph : null;
  return { uph, upph };
}
