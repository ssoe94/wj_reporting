import assert from 'node:assert/strict';
import test from 'node:test';
import { buildHistoryDeviation, chooseHistoryScale } from '../src/domains/assembly/history-deviation.ts';
import { historyBarColor, historyDisplayTone, normalizeHistoryValue } from '../src/components/history-deviation-view.ts';

test('CT excludes zero and invalid samples while Assembly preserves zero output', () => {
  const source = [40, 0, null, -5, Number.NaN, Number.POSITIVE_INFINITY, '41', 42];
  const ct = source.map(value => normalizeHistoryValue(value, 'positive'));
  assert.deepEqual(ct, [40, null, null, null, null, null, null, 42]);
  assert.equal(buildHistoryDeviation(ct).average, 41);
  assert.equal(buildHistoryDeviation(ct).validCount, 2);
  assert.equal(chooseHistoryScale([ct]), 3);
  assert.equal(normalizeHistoryValue(0), 0);
  assert.equal(buildHistoryDeviation([40, normalizeHistoryValue(0)]).average, 20);
});

test('missing latest CT never falls back to a prior valid reading', () => {
  const history = [30, 32, 0].map(value => normalizeHistoryValue(value, 'positive'));
  const display = buildHistoryDeviation(history);
  assert.equal(display.latest, null);
  assert.equal(display.delta, null);
  assert.equal(display.points.at(-1)?.deviation, null);
  assert.equal(display.validCount, 2);
});

test('C/T slower is warning and faster is accent without changing UPH semantics', () => {
  const slower = buildHistoryDeviation([95, 105]);
  const faster = buildHistoryDeviation([105, 95]);
  assert.equal(historyDisplayTone(slower.tone, 'lower-is-better'), 'lower');
  assert.equal(historyDisplayTone(faster.tone, 'lower-is-better'), 'higher');
  assert.equal(historyBarColor(slower.delta!, 'lower-is-better'), 'var(--wj-warning)');
  assert.equal(historyBarColor(faster.delta!, 'lower-is-better'), 'var(--wj-accent-strong)');
  assert.equal(historyDisplayTone(slower.tone, 'higher-is-better'), 'higher');
  assert.equal(historyDisplayTone(faster.tone, 'higher-is-better'), 'lower');
  assert.equal(historyBarColor(slower.delta!, 'higher-is-better'), 'var(--wj-accent-strong)');
  assert.equal(historyBarColor(faster.delta!, 'higher-is-better'), 'var(--wj-warning)');
});

test('quiet delta remains neutral for both metric directions including rounded 3.0%', () => {
  const display = buildHistoryDeviation([97.04, 102.96]);
  assert.equal(historyDisplayTone(display.tone, 'lower-is-better'), 'neutral');
  assert.equal(historyDisplayTone(display.tone, 'higher-is-better'), 'neutral');
  assert.equal(historyDisplayTone(buildHistoryDeviation([100, null]).tone, 'lower-is-better'), 'neutral');
});
