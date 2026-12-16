import type { Tx } from './labels';
import type { FieldDailyRow, FieldTrendRow } from './daily-summary';

export const boardNumber = (value: number | null) => value === null ? '—'
  : value.toLocaleString('en-US', { maximumFractionDigits: 1 });

export function quantityLabel(app: string, tx: Tx) {
  if (app === 'barcode') return tx('전체 스캔', '扫描总数');
  if (app === 'weigh_label') return tx('계량 수량', '称重数量');
  if (app === 'vision_capture') return tx('촬영 수량', '拍摄数量');
  if (app === 'vision_uv') return tx('제품(개)', '产品(件)');
  return tx('검사 수량', '检验数量');
}

export function hasProductionRecords(row: FieldTrendRow) {
  return row.record_count > (row.non_production_count ?? 0) + (row.clock_suspect_count ?? 0) + (row.conflicted_count ?? 0);
}

export function observationLabel(app: string, tx: Tx) {
  return app === 'barcode' ? tx('참고 스캔', '参考扫码') : tx('카메라 판정', '相机判定');
}

export function observedHours(row: FieldDailyRow) {
  return row.hours.map(h => ({ ...h, processed: h.observed ?? null, previous: h.previous_observed ?? null }));
}

export function hasQuantity(row?: FieldTrendRow): row is FieldTrendRow {
  return !!row && hasProductionRecords(row) && (row.processed > 0 || !row.unknown_quantity_count);
}

/** Only the server knows which records represent inspected trays. */
export function uvQuantities(row: FieldDailyRow, tx: Tx) {
  if (row.app !== 'vision_uv') return null;
  const trays = row.extras.tray_count ?? null;
  const pending = row.extras.pending_products;
  const notes: string[] = [];
  if (row.unknown_quantity_count > 0) {
    const n = boardNumber(row.unknown_quantity_count);
    notes.push(tx(`수량 미확인 ${n}트레이`, `${n} 盘数量未确认`));
  }
  if (pending) {
    const n = boardNumber(pending);
    notes.push(tx(`판정 대기 ${n}개`, `${n} 件待判定`));
  }
  return { trays, notes };
}

/** Keep each inspection stream separate. A scanner is a comparison, never extra production. */
export function stationFigures(rows: FieldDailyRow[]) {
  const scanner = rows.find(row => row.app === 'barcode');
  const inspections = rows.filter(row => row.app !== 'barcode');
  return (inspections.length ? inspections : rows).map(row => {
    const observed = row.processed ? undefined : row.observation;
    const metrics = observed ?? row;
    const known = !!observed || hasQuantity(row);
    const reread = !scanner && row.app === 'weigh_label' && hasProductionRecords(row);
    const scanMetrics = scanner?.extras.scan_count ? scanner : scanner?.observation;
    const scans = scanMetrics?.ok ?? (reread ? row.extras.reread_confirmed : null);
    return {
      row, scans, reread, observed,
      comparison: scanner && scanner !== row ? scanner : undefined,
      duplicates: scanner?.extras.scan_count ? scanner.extras.duplicate_count
        : scanner?.observation?.duplicate_count ?? (reread ? row.extras.duplicate_count : 0),
      count: known ? metrics.processed : null,
      ok: known ? metrics.ok : null,
      ng: known ? metrics.ng : null,
      average: known ? metrics.average_uph : null,
    };
  });
}

/** Never connect production on one date to an unknown-mode count on another. */
export function trendSources(series: (FieldTrendRow | undefined)[]) {
  const production = { observed: false, values: series.map(row => hasQuantity(row) ? row : undefined) };
  const reference = { observed: true, values: series.map(row => row?.observation) };
  if (!reference.values.some(Boolean)) return [production];
  if (!production.values.some(Boolean)) return [reference];
  return reference.values.at(-1) && !production.values.at(-1)?.processed
    ? [reference, production] : [production, reference];
}

export function hourlyPoints(row: FieldDailyRow) {
  return row.hours.map(hour => hour.elapsed ? hour.processed : null);
}

/** Leave holes in time at their actual positions. Render isolated points even without a line. */
export function trendPoints(values: (number | null)[]) {
  const maximum = Math.max(1, ...values.map(v => v ?? 0));
  const points = values.flatMap((value, i) => value === null ? [] : [{
    value, index: i, x: values.length > 1 ? i * 100 / (values.length - 1) : 50,
    y: 92 - 82 * value / maximum,
  }]);
  const segments: (typeof points)[] = [];
  points.forEach((point, i) => {
    if (!i || points[i - 1].index !== point.index - 1) segments.push([]);
    segments[segments.length - 1].push(point);
  });
  const lines = segments.map(segment => 'M' + segment.map(p => p.x + ' ' + p.y).join(' L'));
  const area = lines.map((line, i) => line + ' V92 H' + segments[i][0].x + ' Z').join(' ');
  return { path: lines.join(' '), area, points };
}
