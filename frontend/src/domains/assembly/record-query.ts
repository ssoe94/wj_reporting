import type { AssemblyReport, AssemblyReportFilters } from '../../types/assembly';

/** An empty search stays on the chosen date; a search spans all dates by default. */
export function assemblyRecordFilters(selectedDate: string | null, search: string, selectedOnly: boolean, shortfallOnly = false): AssemblyReportFilters {
  const normalized = search.trim();
  return {
    ...(normalized ? { search: normalized } : {}),
    ...(shortfallOnly && selectedDate ? { shortfall_only: true } : {}),
    ...((!normalized || selectedOnly || shortfallOnly) && selectedDate ? { date: selectedDate } : {}),
  };
}

export function assemblyRecordScopeKey(filters: AssemblyReportFilters): string {
  return JSON.stringify([filters.date ?? null, filters.search ?? '', filters.shortfall_only ?? false]);
}

const nonnegative = (value: unknown): number | null => {
  if (value === null || value === undefined || value === '') return null;
  const parsed = typeof value === 'number' ? value : Number(value);
  return Number.isFinite(parsed) && parsed >= 0 ? parsed : null;
};

/** incoming_defect_qty is injection + outsourcing, not an additional category. */
export function assemblyTotalDefects(report: AssemblyReport): number {
  const total = nonnegative(report.total_defect_qty);
  if (total !== null) return total;
  const processing = nonnegative(report.processing_defect) ??
    (report.processing_defects_dynamic ?? []).reduce((sum, item) => sum + (nonnegative(item.quantity) ?? 0), 0);
  const outsourcing = nonnegative(report.outsourcing_defect) ??
    (report.outsourcing_defects_dynamic ?? []).reduce((sum, item) => sum + (nonnegative(item.quantity) ?? 0), 0);
  return (nonnegative(report.injection_defect) ?? 0) + outsourcing + processing;
}
