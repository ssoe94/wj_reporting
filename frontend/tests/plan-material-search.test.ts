import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import ts from 'typescript';
const compiled = ts.transpileModule(readFileSync(new URL('../src/domains/production/plan-workflow-api.ts', import.meta.url), 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText;
const scope = { start: '2026-12-08', end: '2026-12-08', plan_type: 'injection' };
function fixture() {
  let owner = 'synthetic-owner', response: unknown = { material_options: [] };
  const calls: any[] = [];
  let beforeReturn: (() => void) | undefined;
  const dependencies: Record<string, any> = {
    '@/shared/api/http': { http: { get: async (path: string, options: any) => {
      calls.push({ path, options }); beforeReturn?.(); return { data: response };
    }, post: () => { throw Error('Writes forbidden in material search'); } } },
    '@/domains/auth/auth-storage': { getAuthSessionSnapshot: () => ({ id: owner }) },
    '@/domains/auth/auth-transition': { assertAuthSessionCurrent: (value: string) => {
      if (value !== owner) throw Error('owner changed');
    } },
  };
  const api: Record<string, any> = {};
  new Function('require', 'exports', compiled)((name: string) => { assert.ok(name in dependencies, name); return dependencies[name]; }, api);
  return { search: api.searchPlanMaterials, calls, response: (next: unknown) => { response = next; },
    changeOwnerDuringRead: () => { beforeReturn = () => { owner = 'other-owner'; }; } };
}
test('exception material search is scoped read-only GET with the current owner and no auth replay', async () => {
  const f = fixture();
  const candidates = [{ material_code: 'SYN-ABS', search_token: 'synthetic-token' }];
  f.response({ material_options: candidates });
  assert.deepEqual(await f.search(scope, { id: 7 }, ' SYN '), candidates);
  assert.deepEqual(f.calls, [{ path: '/production/plan-workflow/', options: {
    params: { ...scope, action: 'material_search', plan_id: 7, code: 'SYN' },
    authSessionId: 'synthetic-owner', skipAuthRefresh: true,
  } }]);
});
test('short and oversized codes never issue a request; unbounded or malformed result is rejected', async () => {
  const f = fixture();
  for (const code of ['', ' A ', 'x'.repeat(101)]) await assert.rejects(() => f.search(scope, { id: 7 }, code));
  assert.equal(f.calls.length, 0);
  for (const response of [{ material_options: Array(21).fill({}) }, { material_options: null }, {}]) {
    f.response(response); await assert.rejects(() => f.search(scope, { id: 7 }, 'SYN'));
  }
});
test('a changed login owner cannot receive stale material search results', async () => {
  const f = fixture(); f.changeOwnerDuringRead();
  await assert.rejects(() => f.search(scope, { id: 7 }, 'SYN'), /owner changed/);
  assert.equal(f.calls.length, 1);
});
