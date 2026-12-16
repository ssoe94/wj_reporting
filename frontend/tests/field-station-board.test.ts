import assert from 'node:assert/strict';
import test from 'node:test';
import type { FieldDailyRow } from '../src/domains/field-monitoring/daily-summary.ts';
import { hourlyPoints, stationFigures, trendPoints, uvQuantities } from '../src/domains/field-monitoring/station-board.ts';

const vision = {
  app: 'vision_stand', record_count: 105, processed: 100, ok: 96, ng: 3, average_uph: 50,
  unknown_quantity_count: 0, extras: {},
} as FieldDailyRow;
const scan = {
  ...vision, app: 'barcode', processed: 102, ok: 97, ng: 5, average_uph: 34,
  extras: { scan_count: 102, duplicate_count: 2 },
} as FieldDailyRow;

test('mixed stations compare successful scans with inspection volume without adding units', () => {
  const [data, ...others] = stationFigures([scan, vision]);
  assert.equal(others.length, 0);
  assert.deepEqual(data, {
    row: vision, count: 100, ok: 96, ng: 3, average: 50, scans: 97, duplicates: 2, reread: false,
  });
  assert.equal(stationFigures([scan])[0].count, 102);
  assert.equal(stationFigures([vision])[0].scans, null);
  assert.equal(stationFigures([vision, { ...vision, app: 'vision_uv' }, scan]).length, 2);
});

test('missing or unknown counts do not become zero and failed reads are real zeros', () => {
  const unknown = { ...vision, processed: 0, ok: 0, ng: 0, unknown_quantity_count: 3 };
  const [data] = stationFigures([unknown, { ...scan, ok: 0 }]);
  assert.equal(data.count, null);
  assert.equal(data.ok, null);
  assert.equal(data.scans, 0);
  assert.equal(stationFigures([{ ...vision, record_count: 0 }])[0].ng, null);
  assert.equal(stationFigures([{ ...vision, ng: 0 }])[0].ng, 0);
  assert.equal(stationFigures([{ ...scan, record_count: 0, extras: { ...scan.extras, scan_count: 0 } }])[0].scans, null);
});

test('UV counts use server trays, retain product verdicts and separate unknown trays from pending products', () => {
  const ko = (k: string) => k;
  const zh = (_: string, z: string) => z;
  const uv = { ...vision, app: 'vision_uv', record_count: 10, processed: 13, ok: 10, ng: 1,
    unknown_quantity_count: 1, extras: { ...vision.extras, tray_count: 3, pending_products: 2 } };
  const [figures] = stationFigures([uv, scan]);
  assert.deepEqual([figures.count, figures.ok, figures.ng, figures.scans], [13, 10, 1, 97]);
  assert.deepEqual(uvQuantities(uv, ko), { trays: 3, notes: ['수량 미확인 1트레이', '판정 대기 2개'] });
  assert.deepEqual(uvQuantities(uv, zh), { trays: 3, notes: ['1 盘数量未确认', '2 件待判定'] });
  assert.equal(uvQuantities(vision, ko), null);
});

test('UV tray evidence survives unknown products and older payloads never infer trays from record totals', () => {
  const ko = (k: string) => k;
  const old = { ...vision, app: 'vision_uv' };
  assert.equal(uvQuantities(old, ko)?.trays, null);
  assert.equal(stationFigures([old])[0].count, 100);
  const zero = { ...old, processed: 0, ok: 0, ng: 0, extras: { ...old.extras, tray_count: 0, pending_products: 0 } };
  assert.deepEqual(uvQuantities(zero, ko), { trays: 0, notes: [] });
  assert.equal(stationFigures([zero])[0].count, 0);
  const unknown = { ...zero, unknown_quantity_count: 4, extras: { ...zero.extras, tray_count: 4 } };
  assert.equal(uvQuantities(unknown, ko)?.trays, 4);
  assert.equal(stationFigures([unknown])[0].count, null);
});

test('weighing uses confirmed label rereads only when there is no separate scanner', () => {
  const weigh = { ...vision, app: 'weigh_label', extras: { ...scan.extras, reread_confirmed: 12 } };
  assert.equal(stationFigures([weigh])[0].scans, 12);
  assert.equal(stationFigures([weigh])[0].reread, true);
  assert.equal(stationFigures([weigh, scan])[0].scans, 97);
  assert.equal(stationFigures([weigh, scan])[0].reread, false);
});

test('line geometry preserves gaps, isolated points, measured zeros and unelapsed time', () => {
  const hours = [null, 4, 0, null, 2, null, 1].map((processed, index) => ({ processed, elapsed: index < 6 }));
  const values = hourlyPoints({ ...vision, hours } as FieldDailyRow);
  assert.deepEqual(values, [null, 4, 0, null, 2, null, null]);
  const { path, area, points } = trendPoints(values);
  assert.deepEqual(points.map(p => p.index), [1, 2, 4]);
  assert.equal(points[1].y, 92);
  assert.deepEqual(path.match(/[ML]/g), ['M', 'L', 'M']);
  assert.equal(area.match(/Z/g)?.length, 2);
  assert.deepEqual(trendPoints([null, null]), { path: '', area: '', points: [] });
  assert.equal(trendPoints([3]).points[0].x, 50);
});
