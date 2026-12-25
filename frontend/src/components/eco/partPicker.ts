import { normalizePart, type PartOption } from './workflow.ts';

export type PartPage = { results: PartOption[]; count: number; has_next: boolean };

export function checkedPage(data: PartPage): PartPage {
  // A login page or an incomplete response is never evidence that a number is free.
  if (!Array.isArray(data?.results) || !Number.isSafeInteger(data.count)
    || data.count < data.results.length || (!!data.count && !data.results.length)
    || typeof data.has_next !== 'boolean'
    || data.results.some(p => !Number.isSafeInteger(p.id) || !p.id || !p.part_no?.trim())) {
    throw new Error('Invalid ECO part lookup');
  }
  return data;
}

export function readPartNumbers(text: string) {
  // An Excel range can also contain names, models or quantities. Read only the
  // labelled part column (default to the first), retaining duplicates for review.
  const lines = text.split(/\r\n?|\n/u).filter(line => line.trim());
  const columns = lines[0]?.split('\t') ?? [];
  const header = columns.findIndex(col => /^(part[ _-]?no\.?|품번|料号)$/i.test(col.trim()));
  const isRange = text.includes('\t');
  const values = header === -1 ? lines : lines.slice(1);
  return values.flatMap(line => isRange
    ? [line.split('\t')[Math.max(header, 0)] ?? '']
    : line.split(/[\s,，;；]+/u)
  ).map(normalizePart).filter(Boolean);
}

export function ambiguousNumbers(matches: PartOption[]) {
  const seen = new Set<string>();
  const ambiguous = new Set<string>();
  for (const match of matches) {
    const no = normalizePart(match.part_no);
    if (seen.has(no)) ambiguous.add(no);
    seen.add(no);
  }
  return ambiguous;
}

export function reviewPartNumbers(
  numbers: string[], matches: PartOption[], used: Set<string>, picked: Set<string>,
) {
  const ambiguous = ambiguousNumbers(matches);
  const byNumber = new Map(matches.map(p => [normalizePart(p.part_no), p]));
  const seen = new Set<string>();
  const ready: PartOption[] = [];
  const rows = numbers.map(no => {
    const part = byNumber.get(no);
    const state = seen.has(no) ? 'duplicate' : used.has(no) ? 'used'
      : picked.has(no) ? 'picked' : ambiguous.has(no) ? 'ambiguous' : !part ? 'unknown' : 'available';
    seen.add(no);
    if (part && state === 'available') ready.push(part);
    return { no, state } as const;
  });
  return { ready, rows };
}
