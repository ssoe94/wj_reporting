import { strict as assert } from 'node:assert';
import test from 'node:test';
import {
  addParts, completion, draftKey, fillBlanks, savePayload, startDocument, todayInShanghai, validStock,
  type PartOption, type Snapshot,
} from '../src/components/eco/workflow.ts';

const base: PartOption = {
  id: 8, part_no: 'AAN00843723', description: 'BASE', model_code: '65UM',
  stock_qty: 12, stock_at: '2026-12-24T10:00:00Z', stock_state: 'ok', part_spec_id: 999, valid_from: '2026-10-01',
};
const fresh: PartOption = {
  ...base, id: null, part_no: 'AAN00843724', stock_qty: null, stock_at: null, stock_state: 'pending',
  part_spec_id: null, valid_from: null,
};

test('Shanghai receipt date, independent nullable document dates and per-tab account keys', () => {
  assert.equal(todayInShanghai(new Date('2026-12-24T16:00:00Z')), '2026-12-25');
  const { header } = savePayload(null, startDocument());
  assert.equal(header.prepared_date, null);
  assert.equal(header.issued_date, null);
  assert.notEqual(draftKey(7, null), draftKey(8, null));
  assert.notEqual(draftKey(7, 1), draftKey(7, 2));
});

test('preserve existing edits, fill only blanks, keep stock and master metadata out of writes', () => {
  const snapshot: Snapshot = {
    header: { ...startDocument().header, id: 9, status: 'CLOSED', change_details: 'Common', inventory_finished: 0, inventory_material: null },
    version: 'original',
    details: [{ id: 42, part: base, change_details: 'Rev B', status: 'CLOSED' }],
  };
  const doc = startDocument(snapshot);
  assert.equal(completion(doc.details).status, 'CLOSED');
  const combined = fillBlanks(addParts(doc, [{ ...base, part_no: ' aan00843723 ' }, fresh, fresh]));
  assert.equal(completion(combined.details).status, 'WIP');
  const payload = savePayload(9, combined);
  assert.equal(payload.header.inventory_finished, 0);
  assert.equal(payload.header.inventory_material, null);
  assert.equal(payload.version, 'original');
  assert.deepEqual(payload.details, [
    { id: 42, part_id: 8, part_no: base.part_no, status: 'CLOSED', change_details: 'Rev B' },
    { id: null, part_id: null, part_no: fresh.part_no, status: 'OPEN', change_details: 'Common',
      description: fresh.description, model_code: fresh.model_code },
  ]);
  const excluded = { ...combined, details: [combined.details[1]], excluded: [combined.details[0]] };
  assert.equal(completion(excluded.details).status, 'OPEN');
  assert.deepEqual(savePayload(9, excluded).removed_ids, [42]);
  const restored = addParts(excluded, [base]);
  assert.deepEqual(restored.details[1], snapshot.details[0]);
  assert.deepEqual(savePayload(9, restored).removed_ids, []);
});

test('unconfirmed stock stays blank and only valid stored counts pass review', () => {
  for (const value of ['', '0', '11', '2147483647']) assert.equal(validStock(value), true);
  for (const value of ['-1', '1.5', '5e4', '2147483648', ' ']) assert.equal(validStock(value), false);
});
