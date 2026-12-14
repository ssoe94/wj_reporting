import type { FieldDailyRow } from '@/domains/field-monitoring/daily-summary';
import type { FieldOverviewStation } from '@/domains/field-monitoring/model';

type StationLabel = Pick<FieldOverviewStation, 'station_id' | 'display_name' | 'enabled'>;

export type StationTile = {
  label: StationLabel;
  heartbeat?: FieldOverviewStation;
  rows: FieldDailyRow[];
};

/** Per-sender inventory comes from overview. A day's rows can recover labels, never live status. */
export function stationTiles(stations: FieldOverviewStation[], rows: FieldDailyRow[], statusAvailable: boolean) {
  const tiles = new Map<string, StationTile>();
  for (const station of stations) {
    tiles.set(station.station_id, { label: station, heartbeat: statusAvailable ? station : undefined, rows: [] });
  }
  for (const row of rows) {
    const tile = tiles.get(row.station_id);
    if (tile) tile.rows.push(row);
    else if (!statusAvailable) tiles.set(row.station_id, { label: row, rows: [row] });
  }
  return [...tiles.values()];
}

export function receptionCounts(stations: FieldOverviewStation[]) {
  const counts = { online: 0, stale: 0, offline: 0, never: 0 };
  for (const station of stations) counts[station.connection]++;
  return counts;
}
