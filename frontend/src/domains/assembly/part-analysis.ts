export type AssemblyAnalysisLimit = 20 | 50 | 100;

export interface AssemblyAnalysisSelection {
  partNo: string;
  includeSimilar: boolean;
  limit: AssemblyAnalysisLimit;
  anchorId?: number;
}

export interface AssemblyAnalysisRecord {
  id: number;
  date: string;
  line_no: string;
  model: string;
  part_no: string;
  plan_qty: number;
  actual_qty: number;
  total_defect_qty: number;
  operation_time: number;
  workers: number;
  note: string;
  uph: number | null;
  achievement_rate: number | null;
  defect_rate: number | null;
}

export interface AssemblyAnalysisResponse {
  anchor_id?: number;
  part_no: string;
  include_similar: boolean;
  limit: AssemblyAnalysisLimit;
  count: number;
  parts: Array<{ part_no: string; count: number }>;
  summary: {
    count: number;
    uph: number | null;
    workers: number | null;
    achievement: number | null;
    defect: number | null;
  };
  results: AssemblyAnalysisRecord[];
}

export function assemblyAnalysisRequest(selection: AssemblyAnalysisSelection) {
  const partNo = selection.partNo.trim().toUpperCase();
  if (!partNo || partNo.length > 100 || ![20, 50, 100].includes(selection.limit)
    || (selection.anchorId !== undefined && (!Number.isSafeInteger(selection.anchorId) || selection.anchorId < 1))) {
    throw new Error('Invalid assembly analysis selection');
  }
  return {
    queryKey: ['assembly-reports', 'part-analysis', partNo, selection.includeSimilar, selection.limit, selection.anchorId ?? null] as const,
    params: { part_no: partNo, include_similar: selection.includeSimilar, limit: selection.limit, ...(selection.anchorId !== undefined ? { anchor_id: selection.anchorId } : {}) },
  };
}

type AnalysisGet = (url: string, options: {
  params: ReturnType<typeof assemblyAnalysisRequest>['params'];
  signal: AbortSignal;
}) => Promise<{ data: unknown }>;

export async function fetchAssemblyAnalysis(selection: AssemblyAnalysisSelection, signal: AbortSignal, get: AnalysisGet) {
  const request = assemblyAnalysisRequest(selection);
  const { data } = await get('/assembly/reports/historical-performance/', { params: request.params, signal });
  return readAssemblyAnalysis(data, selection);
}

const object = (value: unknown): value is Record<string, unknown> => value !== null && typeof value === 'object' && !Array.isArray(value);
const count = (value: unknown): value is number => typeof value === 'number' && Number.isInteger(value) && value >= 0;
const metric = (value: unknown): value is number | null => value === null || (typeof value === 'number' && Number.isFinite(value) && value >= 0);
const quantity = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value) && value >= 0;

/** Validate the server contract; all displayed measures remain server supplied. */
export function readAssemblyAnalysis(value: unknown, selection: AssemblyAnalysisSelection): AssemblyAnalysisResponse {
  const { params } = assemblyAnalysisRequest(selection);
  if (!object(value)
    || (selection.anchorId !== undefined && value.anchor_id !== selection.anchorId)
    || value.part_no !== params.part_no
    || value.include_similar !== params.include_similar
    || value.limit !== params.limit
    || !count(value.count)
    || !Array.isArray(value.results)
    || value.count !== value.results.length
    || value.count > params.limit
    || !Array.isArray(value.parts)
    || !object(value.summary)
    || value.summary.count !== value.count
    || !['uph', 'workers', 'achievement', 'defect'].every(key => metric((value.summary as Record<string, unknown>)[key]))) {
    throw new Error('Invalid assembly analysis response');
  }

  const matchingPart = (part: unknown): part is string => typeof part === 'string' && (
    params.include_similar ? part.startsWith(params.part_no.slice(0, 9)) : part === params.part_no
  );
  const ids = new Set<number>();
  for (const row of value.results) {
    if (!object(row) || !count(row.id) || row.id < 1 || ids.has(row.id)
      || !matchingPart(row.part_no)
      || typeof row.date !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(row.date)
      || !['line_no', 'model', 'note'].every(key => typeof row[key] === 'string')
      || !['plan_qty', 'actual_qty', 'total_defect_qty', 'operation_time', 'workers'].every(key => quantity(row[key]))
      || !['uph', 'achievement_rate', 'defect_rate'].every(key => metric(row[key]))) {
      throw new Error('Invalid assembly analysis record');
    }
    ids.add(row.id);
  }
  for (const part of value.parts) {
    if (!object(part) || !matchingPart(part.part_no) || !count(part.count) || part.count < 1) {
      throw new Error('Invalid assembly analysis parts');
    }
  }
  return value as unknown as AssemblyAnalysisResponse;
}

/** The API returns newest first; reverse only, preserving every server metric. */
export function assemblyAnalysisChartRecords(records: AssemblyAnalysisRecord[]) {
  return [...records].reverse().map((record, index) => ({
    ...record,
    sequence: index + 1,
    achievement: record.achievement_rate,
    defect: record.defect_rate,
  }));
}
