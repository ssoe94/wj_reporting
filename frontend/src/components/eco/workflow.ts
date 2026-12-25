export interface PartOption {
  id: number | null;
  part_no: string;
  description: string;
  model_code: string;
  stock_qty: number | null;
  stock_at: string | null;
  stock_state: 'ok' | 'missing' | 'unlinked' | 'pending';
  part_spec_id: number | null;
  valid_from: string | null;
}

export function normalizePart(value: string) {
  return value.trim().toUpperCase();
}

export const blankHeader = {
  eco_no: '', customer: '', eco_model: '', received_date: '', applicable_date: '', applicable_work_order: '',
  prepared_date: '', issued_date: '', due_date: '', change_reason: '', change_details: '',
  inventory_finished: '', inventory_material: '', storage_action: '',
};
export type Field = keyof typeof blankHeader;
export type Detail = { id: number | null; part: PartOption; status: 'OPEN' | 'CLOSED'; change_details: string };
export type Document = { version: string | null; header: typeof blankHeader; details: Detail[]; excluded: Detail[] };
export type Snapshot = {
  header: Record<Field, string | number | null> & { id: number; status: string };
  version: string;
  details: Detail[];
};

export function todayInShanghai(date = new Date()) {
  return date.toLocaleDateString('sv-SE', { timeZone: 'Asia/Shanghai' });
}

export function startDocument(snapshot?: Snapshot): Document {
  const header = { ...blankHeader, received_date: todayInShanghai() };
  if (snapshot) {
    for (const key of Object.keys(header) as Field[]) header[key] = String(snapshot.header[key] ?? '');
  }
  return { header, version: snapshot?.version ?? null, details: snapshot?.details ?? [], excluded: [] };
}

export function completion(rows: Detail[]) {
  const closed = rows.filter(d => d.status === 'CLOSED').length;
  return { closed, status: !closed ? 'OPEN' : closed === rows.length ? 'CLOSED' : 'WIP' };
}

export function addParts(doc: Document, parts: PartOption[]): Document {
  const used = new Set(doc.details.map(d => normalizePart(d.part.part_no)));
  const details = [...doc.details];
  const removed = new Map(doc.excluded.map(d => [normalizePart(d.part.part_no), d]));
  for (const part of parts) {
    const key = normalizePart(part.part_no);
    if (used.has(key)) continue;
    used.add(key);
    // Re-adding an excluded saved row restores its identity, edits and status.
    const prior = removed.get(key);
    details.push(prior && prior.part.id === part.id
      ? { ...prior, part } : { id: null, part, change_details: '', status: 'OPEN' });
    removed.delete(key);
  }
  return { ...doc, details, excluded: [...removed.values()] };
}

export function fillBlanks(doc: Document): Document {
  return { ...doc, details: doc.details.map(d => d.change_details.trim()
    ? d : { ...d, change_details: doc.header.change_details }) };
}

export function validStock(value: string) {
  return value === '' || (/^\d+$/.test(value) && Number(value) <= 2147483647);
}

export function savePayload(ecoId: number | null, doc: Document) {
  const h = doc.header;
  const number = (value: string) => value === '' ? null : Number(value);
  return {
    id: ecoId, version: doc.version,
    header: {
      ...h, eco_no: h.eco_no.trim(), received_date: h.received_date || null,
      applicable_date: h.applicable_date || null, prepared_date: h.prepared_date || null,
      issued_date: h.issued_date || null, due_date: h.due_date || null,
      inventory_finished: number(h.inventory_finished), inventory_material: number(h.inventory_material),
    },
    details: doc.details.map(({ id, part, change_details, status }) => ({
      id, part_id: part.id, part_no: part.part_no, change_details, status,
      ...(part.id === null ? { description: part.description, model_code: part.model_code } : {}),
    })),
    removed_ids: doc.excluded.flatMap(d => d.id === null ? [] : [d.id]),
  };
}

export function draftKey(account: number, ecoId: number | null) {
  return `eco-editor:v1:${account}:${ecoId ?? 'new'}`;
}

export function readDraft(key: string): Document | null {
  try {
    const doc: Document | null = JSON.parse(sessionStorage.getItem(key) || 'null');
    if (!doc || !Array.isArray(doc.details) || !Array.isArray(doc.excluded) ||
      !Object.keys(blankHeader).every(k => typeof doc.header[k as Field] === 'string') ||
      ![...doc.details, ...doc.excluded].every(d => typeof d.part.part_no === 'string' &&
        typeof d.change_details === 'string' && ['OPEN', 'CLOSED'].includes(d.status))) return null;
    return doc;
  } catch { return null; }
}
