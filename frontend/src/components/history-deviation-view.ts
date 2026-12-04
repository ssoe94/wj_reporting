export type HistoryValuePolicy = 'nonnegative' | 'positive';
export type HistoryColorDirection = 'higher-is-better' | 'lower-is-better';
type Tone = 'higher' | 'lower' | 'neutral';

/** UPH may legitimately be zero; a zero-second C/T is missing, never a fast cycle. */
export function normalizeHistoryValue(value: unknown, policy: HistoryValuePolicy = 'nonnegative'): number | null {
  if (typeof value !== 'number' || !Number.isFinite(value)) return null;
  return (policy === 'positive' ? value > 0 : value >= 0) ? value : null;
}

/** Existing chip classes encode good/bad semantics rather than the chart's vertical direction. */
export function historyDisplayTone(tone: string, direction: HistoryColorDirection): Tone {
  if (tone !== 'higher' && tone !== 'lower') return 'neutral';
  if (direction === 'higher-is-better') return tone;
  return tone === 'higher' ? 'lower' : 'higher';
}

export function historyBarColor(deviation: number, direction: HistoryColorDirection): string {
  const worse = direction === 'higher-is-better' ? deviation < 0 : deviation > 0;
  return worse ? 'var(--wj-warning)' : 'var(--wj-accent-strong)';
}
