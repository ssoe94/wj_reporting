import test from 'node:test';
import assert from 'node:assert/strict';
import { canEditFieldLabels } from '../src/domains/auth/field-monitoring-access.ts';
import {
  approvalEvidence,
  emptyConfig,
  initialLabel,
  fieldZpl,
  parseFieldZpl,
  requiredProofs,
} from '../src/domains/field-monitoring/label-config.ts';
import type { Label, StationConfig, Stock } from '../src/domains/field-monitoring/label-config.ts';

const label = (group: Stock, parts: string[]): Label => ({ ...initialLabel(group), parts });
const a = label('70/75', ['PART3', 'PART1']),
  b = label('85', ['PART2']);
function revision(labels: Label[], version = 4, state: 'draft' | 'approved' = 'draft') {
  return { state, version, document: { ...emptyConfig(), labels }, reason: 'change', at: 'now', actor: 'fixture' };
}
const proof = {
  version: 4,
  group: a.group,
  parts: [...a.parts].reverse(),
  at: 'now',
  digest: 'digest',
  test_print_ref: 'typed-by-field',
  rescan_ref: 'scanned-by-field',
};
const config: StationConfig = {
  station_id: 'imm11',
  can_approve: true,
  approved: null,
  draft: revision([a, b]),
  proofs: [proof],
  required_proofs: [
    { group: a.group, parts: a.parts, digest: 'digest' },
    { group: b.group, parts: b.parts, digest: 'b' },
  ],
  version: 4,
  history: [],
};

test('editor entry requires the station-monitoring grant and explicit role', () => {
  assert.ok(canEditFieldLabels({ is_superuser: true }));
  assert.ok(canEditFieldLabels({ can_access_field_monitoring: true, groups: ['field-label-editors'] }));
  for (const u of [
    null,
    { can_access_field_monitoring: true },
    { groups: ['field-label-editors'] },
    { is_superuser: true, is_active: false },
  ])
    assert.equal(canEditFieldLabels(u), false);
});
test('approval requires proof for each new/changed stock and part scope of this exact draft', () => {
  assert.equal(requiredProofs(config).filter((r) => r.proof).length, 1);
  assert.equal(approvalEvidence(config), null);
  const previous = revision([b], 3, 'approved');
  const proven = { ...config, approved: previous, required_proofs: config.required_proofs.slice(0, 1) };
  assert.deepEqual(approvalEvidence(proven), [
    { group: a.group, parts: proof.parts, test_print_ref: proof.test_print_ref, rescan_ref: proof.rescan_ref },
  ]);
  for (const diff of [
    { version: 3 },
    { parts: ['PART3'] },
    { rescan_ref: '' },
    { digest: 'old-digest' },
    { group: '85' as Stock },
  ])
    assert.equal(approvalEvidence({ ...proven, proofs: [{ ...proof, ...diff }] }), null);
  assert.equal(approvalEvidence({ ...proven, can_approve: false }), null);
});
test('server specifies the proof set even when identical label bytes require a print on a new printer', () => {
  const old = { ...a, parts: [...a.parts].reverse() };
  assert.deepEqual(
    approvalEvidence({ ...config, approved: revision([old, b], 3, 'approved'), proofs: [], required_proofs: [] }),
    [],
  );
  assert.equal(approvalEvidence({ ...config, approved: revision([old, b], 3, 'approved'), proofs: [] }), null);
});
test('field editor preserves native values, geometry and reserved barcode in restricted ZPL conversion', () => {
  assert.equal(a.kind, 'fields');
  if (a.kind !== 'fields') return;
  assert.deepEqual(parseFieldZpl(fieldZpl(a.body)), a.body);
  for (const raw of ['^XA^JUS^XZ', fieldZpl(a.body) + '~JA', fieldZpl(a.body).replace('^BCN,64', '^BCN,45')])
    assert.equal(parseFieldZpl(raw), null);
});
