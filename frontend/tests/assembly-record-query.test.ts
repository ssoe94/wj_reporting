import assert from 'node:assert/strict';
import test from 'node:test';
import { assemblyRecordFilters, assemblyRecordScopeKey, assemblyTotalDefects } from '../src/domains/assembly/record-query.ts';
import type { AssemblyReport } from '../src/types/assembly.ts';

test('search spans all dates unless explicitly limited, while an empty search returns to the chosen day', () => {
  assert.deepEqual(assemblyRecordFilters('2026-12-02', '  ACQ300552  ', false), { search: 'ACQ300552' });
  assert.deepEqual(assemblyRecordFilters('2026-12-02', 'ACQ300552', true), { search: 'ACQ300552', date: '2026-12-02' });
  assert.deepEqual(assemblyRecordFilters('2026-12-02', '  ', false), { date: '2026-12-02' });
  assert.deepEqual(assemblyRecordFilters(null, 'LINE A', false), { search: 'LINE A' });
});

test('scope identity resets pages for changes that affect results and excludes pagination from exports', () => {
  const scope = assemblyRecordFilters('2026-12-02', 'MODEL', false);
  assert.equal('page' in scope, false);
  assert.notEqual(assemblyRecordScopeKey(scope), assemblyRecordScopeKey({ search: 'PART' }));
  assert.notEqual(assemblyRecordScopeKey(scope), assemblyRecordScopeKey({ ...scope, date: '2026-12-02' }));
  assert.equal(assemblyRecordScopeKey(scope), assemblyRecordScopeKey({ ...scope, page: 2 }));
});

test('server zero defects stay authoritative and derived incoming totals are not counted twice', () => {
  const report = { total_defect_qty: 0, injection_defect: 3, outsourcing_defect: 2, processing_defect: 1, incoming_defect_qty: 5 } as AssemblyReport;
  assert.equal(assemblyTotalDefects(report), 0);
  assert.equal(assemblyTotalDefects({ ...report, total_defect_qty: undefined }), 6);
});


test('shortfall scope stays on the KPI date and resets pagination independently of search', () => {
  const filters = assemblyRecordFilters('2026-12-02', 'MODEL', false, true);
  assert.deepEqual(filters, {date: '2026-12-02', search: 'MODEL', shortfall_only: true});
  assert.notEqual(assemblyRecordScopeKey(filters), assemblyRecordScopeKey({...filters, shortfall_only: false}));
  assert.deepEqual(assemblyRecordFilters(null, 'MODEL', false, true), {search: 'MODEL'});
});
