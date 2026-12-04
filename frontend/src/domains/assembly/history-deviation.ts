/** The scale is chosen once from all histories on the current page, never independently per row. */
export const HISTORY_SCALE_STEPS = [3, 5, 10, 15, 20] as const;
export const QUIET_DELTA_PERCENT = 3;
const STEP_TOLERANCE = 1e-9;
const roundedScale = (value: number) => HISTORY_SCALE_STEPS.find(step => value <= step + STEP_TOLERANCE) ?? 20;

const valid = (value: number | null): value is number => value !== null && Number.isFinite(value) && value >= 0;
const mean = (values: number[]) => values.length ? values.reduce((sum, value) => sum + value, 0) / values.length : null;

/** Display precision does not change the raw deviation used for semantic color. */
export function formatHistoryDelta(delta: number | null): string {
  if (delta === null || !Number.isFinite(delta)) return '—';
  if (Math.abs(delta) < .05) return '0.0%';
  return `${delta > 0 ? '+' : ''}${delta.toLocaleString('en-US', { minimumFractionDigits: 1, maximumFractionDigits: 1 })}%`;
}

/** Input is ordered oldest to latest. A missing last observation remains missing. */
export function buildHistoryDeviation(input: readonly (number | null)[], scale = 3) {
  const requestedScale = Number.isFinite(scale) ? scale : 3;
  const limit = roundedScale(requestedScale);
  const values = input.slice(-10).map(value => valid(value) ? value : null);
  const usable = values.filter(valid);
  const average = mean(usable);
  const latest = values.at(-1) ?? null;
  const delta = latest !== null && average !== null && average > 0
    ? (latest - average) / average * 100 : null;
  return {
    scale: limit,
    average,
    latest,
    delta,
    tone: delta === null || Math.abs(delta) < QUIET_DELTA_PERCENT ? 'neutral' : delta < 0 ? 'lower' : 'higher',
    minimum: usable.length ? Math.min(...usable) : null,
    maximum: usable.length ? Math.max(...usable) : null,
    validCount: usable.length,
    points: values.map(value => {
      const deviation = value !== null && average !== null && average > 0 ? (value - average) / average * 100 : null;
      return {
        value,
        deviation,
        clampedDeviation: deviation === null ? null : Math.max(-limit, Math.min(limit, deviation)),
        clipped: deviation !== null && Math.abs(deviation) > limit + STEP_TOLERANCE,
      };
    }),
  };
}

/**
 * Pool absolute, defined deviations from each history's own valid recent-ten mean.
 * P90 uses the nearest-rank definition: ascending[ceil(0.9 * n) - 1].
 * Round up to the shared display steps, with a minimum of 3% and cap of 20%.
 */
export function chooseHistoryScale(histories: readonly (readonly (number | null)[])[]): number {
  const magnitudes = histories.flatMap(history => buildHistoryDeviation(history).points
    .flatMap(point => point.deviation === null ? [] : [Math.abs(point.deviation)]))
    .sort((a, b) => a - b);
  if (!magnitudes.length) return HISTORY_SCALE_STEPS[0];
  const p90 = magnitudes[Math.ceil(.9 * magnitudes.length) - 1];
  return roundedScale(p90);
}
