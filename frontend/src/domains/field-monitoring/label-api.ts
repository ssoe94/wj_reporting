import api from '@/lib/api';
import type { ConfigDoc, Evidence, Label, Preview, StationConfig } from './label-config';

type Opt = { authSessionId: string | null; signal: AbortSignal };
const base = '/field/v1';
const url = (station: string) => base + '/stations/' + encodeURIComponent(station) + '/label-config/';
export async function labelStations(opt: Opt) {
  return (
    await api.get<{ stations: { station_id: string; display_name: string }[]; can_approve: boolean }>(
      base + '/label-admin/stations/',
      opt,
    )
  ).data;
}
export async function getLabelConfig(station: string, opt: Opt) {
  return (await api.get<StationConfig>(url(station), opt)).data;
}
export async function saveLabelDraft(
  station: string,
  expected_version: number,
  document: ConfigDoc,
  reason: string,
  opt: Opt,
) {
  return (await api.put<StationConfig>(url(station), { expected_version, document, reason }, opt)).data;
}
export async function approveLabelDraft(
  station: string,
  expected_version: number,
  reason: string,
  evidence: Evidence[],
  opt: Opt,
) {
  return (await api.post<StationConfig>(url(station) + 'approve/', { expected_version, reason, evidence }, opt)).data;
}
export async function previewLabel(station: string, label: Label, opt: Opt) {
  return (await api.post<Preview>(url(station) + 'preview/', { label }, opt)).data;
}
