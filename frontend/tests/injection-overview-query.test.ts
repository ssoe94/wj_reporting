import assert from 'node:assert/strict';
import test from 'node:test';
import { QueryClient, QueryObserver } from '@tanstack/query-core';
import { INJECTION_MACHINE_OPTIONS, parseMachineName } from '../src/domains/injection/machine-name.ts';
import { overviewQueryPolicy, overviewRefetchInterval } from '../src/domains/injection/overview-query-policy.ts';

test('inactive overview does not fetch initially or when cached ongoing data is invalidated', async () => {
  const client = new QueryClient();
  let calls = 0;
  const request = {
    queryKey: ['overview-tab-gating'],
    queryFn: async () => { calls += 1; return { scope: { is_closed: false } }; },
  };
  const observer = new QueryObserver(client, { ...request, ...overviewQueryPolicy(false) });
  const unsubscribe = observer.subscribe(() => {});
  try {
    await client.invalidateQueries({ queryKey: request.queryKey });
    assert.equal(calls, 0);
    await new Promise<void>(resolve => {
      const stop = observer.subscribe(result => { if (result.isSuccess) { stop(); resolve(); } });
      observer.setOptions({ ...request, ...overviewQueryPolicy(true) });
    });
    assert.equal(calls, 1);
    observer.setOptions({ ...request, ...overviewQueryPolicy(false) });
    await client.invalidateQueries({ queryKey: request.queryKey });
    assert.equal(calls, 1);
    assert.equal(observer.getCurrentResult().data?.scope.is_closed, false);
    assert.equal(overviewQueryPolicy(false).refetchInterval({ state: { data: observer.getCurrentResult().data } }), false);
  } finally {
    unsubscribe();
    client.clear();
  }
});

test('only the visible ongoing overview schedules two-minute polling', () => {
  assert.equal(overviewRefetchInterval(true, false), 120_000);
  assert.equal(overviewRefetchInterval(false, false), false);
  assert.equal(overviewRefetchInterval(true, true), false);
  assert.equal(overviewRefetchInterval(false, true), false);
  assert.equal(overviewRefetchInterval(true, undefined), false);
});

test('equipment filter is available without overview data in numeric equipment order', () => {
  assert.deepEqual(INJECTION_MACHINE_OPTIONS.map(option => option.machine_no), Array.from({ length: 17 }, (_, i) => i + 1));
  assert.equal(INJECTION_MACHINE_OPTIONS[2].machine_name, '1300T-3');
  assert.equal(INJECTION_MACHINE_OPTIONS[5].machine_name, '2500T-6');
  assert.equal(INJECTION_MACHINE_OPTIONS[16].machine_name, '1200T-17');
  for (const option of INJECTION_MACHINE_OPTIONS) {
    assert.equal(parseMachineName(option.machine_name).machineNo, option.machine_no);
  }
});
