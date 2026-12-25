import {
  getActionResultDisplay, type ActionResultTranslation,
} from '../../domains/quality/action-result-translation.ts';

const fields = ['change_reason', 'change_details', 'applicable_work_order', 'storage_action', 'note'] as const;
type TextField = typeof fields[number];
type Language = 'ko' | 'zh';

export type EcoText = Partial<Record<TextField, string | null>> & {
  translations?: Partial<Record<TextField, ActionResultTranslation>>;
};

export function isEcoTextField(key: string): key is TextField {
  return fields.some(field => field === key);
}

// Display a translation only alongside the source from the same server response.
export function ecoText(record: EcoText, field: TextField, lang: Language) {
  return getActionResultDisplay(record[field], record.translations?.[field], lang);
}

export function ecoPreview(record: EcoText, lang: Language) {
  return ecoText(record, record.change_details?.trim() ? 'change_details' : 'change_reason', lang);
}

export function ecoTranslationState(header: EcoText, details: EcoText[], lang: Language) {
  const displayed = [
    ...fields.map(field => ecoText(header, field, lang)),
    ...details.map(row => ecoText(row, 'change_details', lang)),
  ];
  return {
    translated: displayed.some(value => value.translated),
    pending: displayed.some(value => value.status === 'pending'),
    failed: displayed.some(value => value.status === 'failed'),
  };
}

export function previewPollInterval(rows: EcoText[], lang: Language) {
  return lang === 'ko' && rows.some(row => ecoPreview(row, lang).status === 'pending') ? 15_000 : false;
}
