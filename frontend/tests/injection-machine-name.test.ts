import assert from 'node:assert/strict';
import test from 'node:test';
import { compareMachineNames, parseMachineName } from '../src/domains/injection/machine-name.ts';
import { segmentInjectionTrend } from '../src/domains/injection/trend-segments.ts';

test('plan names use machine number first in both supported languages', () => {
  assert.deepEqual(parseMachineName('850T-1'), { machineNo: 1, tonnage: 850, label: '1호기 - 850T' });
  assert.equal(parseMachineName(' 1400 t - 04 ', 'zh').label, '4号机 - 1400T');
});

test('unknown or invalid machine names retain the original source', () => {
  for (const raw of ['설비 A', '', '850T-0', '0T-1', '-850T-1', '850T-1x', '850T-9007199254740992']) {
    assert.deepEqual(parseMachineName(raw), { machineNo: null, tonnage: null, label: raw });
  }
});

test('machine numbers sort numerically and unknown names remain last', () => {
  assert.deepEqual(['custom', '2500T-17', '1300T-3', '850T-2', '850T-1'].sort(compareMachineNames),
    ['850T-1', '850T-2', '1300T-3', '2500T-17', 'custom']);
});

test('ongoing trend starts at the last closed point and leaves gaps missing', () => {
  const points = segmentInjectionTrend([
    { is_closed: true, achievement: null, utilization: null },
    { is_closed: true, achievement: 99, utilization: 83 },
    { is_closed: false, achievement: 33, utilization: 72 },
  ]);
  assert.equal(points[0].closedAchievement, null);
  assert.equal(points[0].ongoingAchievement, null);
  assert.equal(points[1].ongoingAchievement, 99);
  assert.equal(points[2].closedAchievement, null);
  assert.equal(points[2].ongoingAchievement, 33);
  assert.equal(points[2].ongoingUtilization, 72);
});
