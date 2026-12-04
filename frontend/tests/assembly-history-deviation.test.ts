import assert from 'node:assert/strict';
import test from 'node:test';
import { buildHistoryDeviation, chooseHistoryScale, formatHistoryDelta } from '../src/domains/assembly/history-deviation.ts';

const near = (actual: number | null, expected: number) => assert.ok(actual !== null && Math.abs(actual - expected) < 1e-9, `${actual} != ${expected}`);
const symmetric = (deviation: number) => [100 - deviation, 100 + deviation];

test('delta chips use one decimal and normalize tiny positive and negative changes to unsigned zero', () => {
  const cases: [number | null, string][] = [
    [2.96, '+3.0%'], [3.8, '+3.8%'], [-2.96, '-3.0%'], [-3.8, '-3.8%'],
    [0, '0.0%'], [-0, '0.0%'], [.049, '0.0%'], [-.049, '0.0%'],
    [.05, '+0.1%'], [-.05, '-0.1%'], [null, '—'], [Number.NaN, '—'],
  ];
  for (const [value, expected] of cases) assert.equal(formatHistoryDelta(value), expected);
});

test('rounding a chip to three percent does not change its raw neutral tone', () => {
  const result = buildHistoryDeviation(symmetric(2.96));
  assert.equal(formatHistoryDelta(result.delta), '+3.0%');
  assert.equal(result.tone, 'neutral');
});

test('bar deviations and latest delta both use the whole recent mean including the latest observation', () => {
  const result = buildHistoryDeviation([80, 100, 120], 15);
  assert.equal(result.average, 100);
  near(result.delta, 20);
  assert.equal(result.delta, result.points.at(-1)?.deviation);
  assert.deepEqual(result.points.map(point => point.deviation), [-20, 0, 20]);
  assert.deepEqual(result.points.map(point => point.clampedDeviation), [-15, 0, 15]);
  assert.deepEqual(result.points.map(point => point.clipped), [true, false, true]);
});

test('the page-wide scale uses nearest-rank P90 rather than maximum or interpolated percentile', () => {
  // 20 deviations: eighteen at 2%, two at 50%. Rank ceil(.9*20)=18 is 2%.
  const histories = [...Array.from({ length: 9 }, () => symmetric(2)), symmetric(50)];
  assert.equal(chooseHistoryScale(histories), 3);
  const outlier = buildHistoryDeviation(histories.at(-1)!, chooseHistoryScale(histories));
  assert.deepEqual(outlier.points.map(point => point.clampedDeviation), [-3, 3]);
  assert.ok(outlier.points.every(point => point.clipped));
});

test('P90 rounds upward through shared steps and caps the display at 20%', () => {
  for (const [deviation, expected] of [[0, 3], [3, 3], [3.01, 5], [5, 5], [5.01, 10], [10, 10], [10.01, 15], [15, 15], [15.01, 20], [90, 20]]) {
    assert.equal(chooseHistoryScale([symmetric(deviation)]), expected, `deviation ${deviation}`);
  }
  assert.equal(chooseHistoryScale([symmetric(3.0000000000000004)]), 3);
  assert.ok(buildHistoryDeviation(symmetric(3.0000000000000004), 3).points.every(point => !point.clipped));
  const capped = buildHistoryDeviation(symmetric(90), chooseHistoryScale([symmetric(90)]));
  assert.deepEqual(capped.points.map(point => point.clampedDeviation), [-20, 20]);
});

test('undefined deviations, missing observations and zero-mean histories are excluded from P90', () => {
  const histories = [symmetric(6), [null, Number.NaN, -5], [0, 0], ...Array.from({ length: 30 }, () => [null])];
  assert.equal(chooseHistoryScale(histories), 10);
  assert.equal(chooseHistoryScale([]), 3);
  assert.equal(chooseHistoryScale([[null], [0, 0]]), 3);
  // Real zero deviation in a positive-mean history is included.
  assert.equal(chooseHistoryScale([...Array.from({ length: 9 }, () => [100, 100]), symmetric(50)]), 3);
});

test('a common scale preserves equal relative changes at different UPH magnitudes', () => {
  const histories = [[98, 100, 102], [980, 1000, 1020], symmetric(8)];
  const scale = chooseHistoryScale(histories);
  assert.equal(scale, 10);
  const results = histories.map(history => buildHistoryDeviation(history, scale));
  assert.ok(results.every(result => result.scale === 10));
  assert.deepEqual(results[0].points.map(point => point.clampedDeviation), [-2, 0, 2]);
  assert.deepEqual(results[1].points.map(point => point.clampedDeviation), [-2, 0, 2]);
  assert.ok(results.every(result => result.points.every(point => !point.clipped)));
});

test('missing last values stay missing and invalid observations never enter means', () => {
  const result = buildHistoryDeviation([100, null, Number.NaN, -10, 120, null], 10);
  assert.equal(result.average, 110);
  assert.equal(result.latest, null);
  assert.equal(result.delta, null);
  assert.equal(result.validCount, 2);
  assert.equal(result.points.at(-1)?.deviation, null);
});

test('zero means stay undefined while a single positive record equals its whole mean', () => {
  assert.equal(buildHistoryDeviation([]).average, null);
  assert.equal(buildHistoryDeviation([0, 0]).delta, null);
  assert.ok(buildHistoryDeviation([0, 0]).points.every(point => point.deviation === null));
  const one = buildHistoryDeviation([20]);
  assert.equal(one.points[0].deviation, 0);
  assert.equal(one.delta, 0);
  assert.equal(one.tone, 'neutral');
  const zeroOutput = buildHistoryDeviation([100, 0], 20);
  assert.equal(zeroOutput.latest, 0);
  assert.equal(zeroOutput.delta, -100);
  assert.equal(zeroOutput.points[1].clampedDeviation, -20);
});

test('delta color threshold uses real magnitude, including exactly three percent', () => {
  assert.equal(buildHistoryDeviation([97.1, 102.9]).tone, 'neutral');
  assert.equal(buildHistoryDeviation([102.9, 97.1]).tone, 'neutral');
  assert.equal(buildHistoryDeviation([97, 103]).tone, 'higher');
  assert.equal(buildHistoryDeviation([103, 97]).tone, 'lower');
  assert.equal(buildHistoryDeviation([100, null]).tone, 'neutral');
});

test('only latest ten observations contribute to scales and metrics without mutating input', () => {
  const input = [9999, ...Array.from({ length: 10 }, (_, index) => 100 + index)];
  const original = [...input];
  const result = buildHistoryDeviation(input, chooseHistoryScale([input]));
  assert.equal(result.average, 104.5);
  assert.equal(result.validCount, 10);
  near(result.delta, (109 - 104.5) / 104.5 * 100);
  assert.equal(result.latest, 109);
  assert.equal(chooseHistoryScale([input]), chooseHistoryScale([input.slice(-10)]));
  assert.deepEqual(input, original);
});

test('missing observations are excluded from the whole mean for both the latest bar and chip', () => {
  const result = buildHistoryDeviation([80, null, Number.NaN, -1, 100, 120], 20);
  assert.equal(result.average, 100);
  assert.equal(result.validCount, 3);
  assert.equal(result.delta, 20);
  assert.equal(result.delta, result.points.at(-1)?.deviation);
});
