interface TrendRates {
  is_closed: boolean;
  achievement: number | null;
  utilization: number | null;
}

/** Only split drawing segments. Keep partial-day values and missing values intact. */
export function segmentInjectionTrend<T extends TrendRates>(points: readonly T[]) {
  return points.map((point, index) => {
    const ongoingBridge = !point.is_closed || points[index + 1]?.is_closed === false;
    return {
      ...point,
      closedAchievement: point.is_closed ? point.achievement : null,
      closedUtilization: point.is_closed ? point.utilization : null,
      ongoingAchievement: ongoingBridge ? point.achievement : null,
      ongoingUtilization: ongoingBridge ? point.utilization : null,
    };
  });
}
