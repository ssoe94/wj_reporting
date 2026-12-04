export type Stock = '70/75' | '85';
export type Part = { part_no: string; model_group: string; side: '' | 'A' | 'B'; enabled: boolean };
export type Rule = { part_no: string; prefix: string; min_length: number; max_length: number };
export const portNames = ['scanner_a', 'scanner_b', 'scale', 'reader'] as const;
export type Settings = {
  model_groups: string[];
  ports: Partial<Record<(typeof portNames)[number], string>>;
  printer: string;
};
export type ElementField = { x: number; y: number; height: number; text: string } & (
  | { kind: 'text'; width: number }
  | { kind: 'barcode'; module: number }
);
type LabelScope = { schema: 'wj.label-revision.v1'; group: Stock; parts: string[] };
export type Label = LabelScope & ({ kind: 'fields'; body: ElementField[] } | { kind: 'zpl'; body: string });
export type ConfigDoc = { parts: Part[]; reading_rules: Rule[]; labels: Label[]; settings: Settings };
export type Evidence = { group: Stock; parts: string[]; test_print_ref: string; rescan_ref: string };
export type Proof = Evidence & { at: string; digest: string; version: number };
export type Summary = {
  version: number;
  state: 'draft' | 'approved';
  actor: string;
  reason: string;
  at: string;
  evidence?: Evidence[];
};
export type Revision = Summary & { document: ConfigDoc };
export type StationConfig = {
  station_id: string;
  version: number;
  approved: Revision | null;
  draft: Revision | null;
  history: Summary[];
  proofs: Proof[];
  required_proofs: Pick<Proof, 'group' | 'parts' | 'digest'>[];
  can_approve: boolean;
};
export type Preview = {
  width: number;
  height: number;
  elements: {
    kind: 'text' | 'barcode';
    x: number;
    y: number;
    width: number;
    height: number;
    text: string;
    bits?: string;
  }[];
};

export function emptyConfig(): ConfigDoc {
  return { parts: [], reading_rules: [], labels: [], settings: { model_groups: [], ports: {}, printer: '' } };
}
export function initialLabel(group: Stock): Label {
  return {
    schema: 'wj.label-revision.v1',
    group,
    parts: [],
    kind: 'fields',
    body: [
      { kind: 'text', x: 36, y: 28, height: 26, width: 24, text: group },
      { kind: 'barcode', x: 30, y: 85, height: 64, module: 2, text: '{barcode}' },
      { kind: 'text', x: 35, y: 179, height: 20, width: 16, text: '{part_no} {date_code} {serial}' },
    ],
  };
}
export function fieldZpl(fields: ElementField[]): string {
  const lines = fields.map((f) => {
    const font =
      f.kind === 'text' ? `^A0N,${f.height},${f.width}` : `^BY${f.module},2,${f.height}^BCN,${f.height},N,N,N`;
    return `^FO${f.x},${f.y}${font}^FD${f.text}^FS`;
  });
  return ['^XA', ...lines, '^XZ'].join('\n');
}
export function parseFieldZpl(body: string): ElementField[] | null {
  let raw = body.trim();
  if (raw.startsWith('^XA') && raw.endsWith('^XZ')) raw = raw.slice(3, -3).trim();
  const line =
    /^\^FO(\d{1,4}),(\d{1,4})\s*(?:\^A0N,(\d{1,3}),(\d{1,3})|\^BY([1-4]),[23](?:\.0+)?,(\d{1,3})\s*\^BCN,(\d{1,3}),N,N,N)\s*\^FD([^\^~\r\n]*)\^FS/;
  const fields: ElementField[] = [];
  while (raw && fields.length < 24) {
    const m = raw.match(line);
    if (!m || (m[5] && m[6] !== m[7])) return null;
    const pos = { x: Number(m[1]), y: Number(m[2]), text: m[8] };
    fields.push(
      m[3]
        ? { ...pos, kind: 'text', height: Number(m[3]), width: Number(m[4]) }
        : { ...pos, kind: 'barcode', height: Number(m[7]), module: Number(m[5]) },
    );
    raw = raw.slice(m[0].length).trimStart();
  }
  return !raw && fields.length ? fields : null;
}
function sameParts(a: string[], b: string[]) {
  return JSON.stringify([...a].sort()) === JSON.stringify([...b].sort());
}
export function requiredProofs(config: StationConfig) {
  const draft = config.draft;
  if (!draft) return [];
  return config.required_proofs.map((label) => ({
    label,
    proof: config.proofs.find(
      (p) =>
        p.version === draft.version &&
        p.digest === label.digest &&
        p.group === label.group &&
        p.test_print_ref &&
        p.rescan_ref &&
        sameParts(p.parts, label.parts),
    ),
  }));
}
export function approvalEvidence(config: StationConfig): Evidence[] | null {
  if (!config.can_approve || !config.draft) return null;
  const rows = requiredProofs(config);
  if (rows.some((r) => !r.proof)) return null;
  return rows.map(({ proof }) => {
    const { group, parts, test_print_ref, rescan_ref } = proof!;
    return { group, parts, test_print_ref, rescan_ref };
  });
}
