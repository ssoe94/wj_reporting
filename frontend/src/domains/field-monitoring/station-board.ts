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

export function hasQuantity(row?: FieldTrendRow): row is FieldTrendRow {
  return !!row && row.record_count > 0 && (row.processed > 0 || !row.unknown_quantity_count);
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
    const known = hasQuantity(row);
    const reread = !scanner && row.app === 'weigh_label' && row.record_count > 0;
    const scans = scanner?.extras.scan_count ? scanner.ok : reread ? row.extras.reread_confirmed : null;
    return {
      row, scans, reread,
      duplicates: scanner?.extras.duplicate_count ?? (reread ? row.extras.duplicate_count : 0),
      count: known ? row.processed : null,
      ok: known ? row.ok : null,
      ng: known ? row.ng : null,
      average: known ? row.average_uph : null,
    };
  });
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
