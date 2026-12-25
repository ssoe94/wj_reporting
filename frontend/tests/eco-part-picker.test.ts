import assert from 'node:assert/strict';
import test from 'node:test';
import { checkedPage, readPartNumbers, reviewPartNumbers, type PartPage } from '../src/components/eco/partPicker.ts';
import type { PartOption } from '../src/components/eco/workflow.ts';

const part = (id: number, part_no: string): PartOption => ({
  id, part_no, description: 'BASE', model_code: '', stock_qty: 0, stock_state: 'ok',
  stock_at: '2026-12-25T00:15:00Z', part_spec_id: 5, valid_from: '2026-12-01',
});

test('Excel paste isolates the part column, also accepts delimited lists, and keeps repeats visible', () => {
  const column = ['A11', 'A12', 'A11'];
  for (const header of ['Part No.', '품번', '料号']) {
    assert.deepEqual(readPartNumbers('Name\t' + header + '\tQty\r\nBASE\ta11\t0\nBASE\t A12 \t5\nBASE\tA11\t1'), column);
  }
  assert.deepEqual(readPartNumbers('a11\tBASE\nA12\tCOVER\nA11\tPLATE'), column);
  assert.deepEqual(readPartNumbers(' a11，a12 ; A11 '), column);
});

test('bulk review only stages confirmed unique parts in paste order and keeps active search picks separate', () => {
  const matches = [part(1,'A1'), part(2,'A2'), part(3,'A3'), part(4,'A4'), part(5,' A4 '), part(6,'A6')];
  const batch = reviewPartNumbers(
    readPartNumbers('a6, A1 a2 a2 a3 A4 A5'), matches, new Set(['A1']), new Set(['A3']),
  );
  assert.deepEqual(batch.rows.map(row => row.state), ['available', 'used', 'available', 'duplicate', 'picked', 'ambiguous', 'unknown']);
  assert.deepEqual(batch.ready.map(row => row.id), [6, 2]);
  assert.equal(batch.ready[0].stock_qty, 0);
});

test('registration lookup distinguishes invalid/incomplete responses from a confirmed empty result', () => {
  const empty = { results: [], count: 0, has_next: false };
  assert.deepEqual(checkedPage(empty), empty);
  for (const bad of ['<html>', {}, { ...empty, count: 1 }, { ...empty, count: 1, results: [part(0, 'A')] }]) {
    assert.throws(() => checkedPage(bad as PartPage));
  }
});
