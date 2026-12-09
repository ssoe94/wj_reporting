import type { FieldOverviewStation } from './model';

/** PC-level heartbeat facts. App counts never stand in for a station count. */
export function stationSummaryFacts(station: FieldOverviewStation, statusAvailable = true) {
  const names = new Set([...station.apps, ...station.app_status.map(item => item.app)]);
  const observed = statusAvailable && Boolean(station.last_heartbeat_at);
  const apps = new Map(station.app_status.map(item => [item.app, item]));
  const states = [...names].map(app => apps.get(app)?.state ?? 'unknown');
  return {
    appCount: names.size,
    connection: statusAvailable ? station.connection : null,
    runningApps: observed ? states.filter(state => state === 'running').length : null,
    stoppedApps: observed ? states.filter(state => state === 'stopped').length : null,
    faultApps: observed ? states.filter(state => state === 'fault').length : null,
    unknownApps: observed ? states.filter(state => !['running', 'stopped', 'fault'].includes(state)).length : names.size,
    deviceIssues: observed && station.devices.length
      ? station.devices.filter(device => ['disconnected', 'fault'].includes(device.state)).length : null,
    pending: observed ? station.outbox?.pending_count ?? null : null,
    outboxState: observed ? station.outbox?.state ?? null : null,
    lastHeartbeatAt: statusAvailable ? station.last_heartbeat_at : null,
  };
}

export function stationDetailId(stationId: string) {
  return `field-station-detail-${encodeURIComponent(stationId)}`;
}

export function firstStationRowIndexes(rows: { station_id: string }[]) {
  const first = new Map<string, number>();
  rows.forEach((row, index) => {
    if (!first.has(row.station_id)) first.set(row.station_id, index);
  });
  return first;
}
