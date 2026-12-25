import assert from 'node:assert/strict';
import test from 'node:test';
import {
  ecoPreview, ecoText, ecoTranslationState, isEcoTextField, previewPollInterval, type EcoText,
} from '../src/components/eco/translation.ts';
import { blankHeader, savePayload, startDocument } from '../src/components/eco/workflow.ts';

const translation = {
  language: 'ko', text: 'AAN123 도면 변경', status: 'translated',
  translated_at: '2026-12-25T01:00:00Z', model_name: 'test', prompt_version: 'test',
} as const;
const pending = { ...translation, status: 'pending' } as const;
const failed = { ...translation, status: 'failed' } as const;
const record: EcoText = {
  change_reason: '客户要求', change_details: '变更AAN123图纸',
  translations: { change_reason: { ...translation, text: '고객 요청' }, change_details: translation },
};

test('Korean previews select the accepted translation of the displayed field only', () => {
  assert.equal(ecoPreview(record, 'ko').text, translation.text);
  assert.equal(ecoPreview(record, 'zh').text, record.change_details);
  assert.equal(ecoPreview({ ...record, change_details: '  ' }, 'ko').text, '고객 요청');
  assert.equal(ecoText({ translations: record.translations }, 'change_details', 'ko').text, '');
  assert.equal(ecoText({ ...record, translations: undefined }, 'change_details', 'ko').text, record.change_details);
  for (const field of ['eco_no', 'customer', 'eco_model', 'part_no', 'status', 'inventory_finished']) {
    assert.equal(isEcoTextField(field), false);
  }
});

test('list polling follows only visible pending Korean previews and keeps the source', () => {
  const waiting = { ...record, translations: { change_reason: pending, change_details: pending } };
  assert.equal(ecoPreview(waiting, 'ko').text, record.change_details);
  assert.equal(previewPollInterval([waiting], 'ko'), 15_000);
  assert.equal(previewPollInterval([waiting], 'zh'), false);
  assert.equal(previewPollInterval([{ ...record, translations: { change_reason: pending } }], 'ko'), false);
  assert.equal(previewPollInterval([{ ...waiting, change_details: '' }], 'ko'), 15_000);
  assert.equal(previewPollInterval([{ ...record, translations: { change_details: failed } }], 'ko'), false);
  assert.equal(previewPollInterval([record], 'ko'), false);
});

test('detail translation includes work order, stock handling, notes and part changes independently', () => {
  const partial = {
    storage_action: '库存全检', applicable_work_order: '根据工单', note: '确认图纸',
    translations: { storage_action: pending, applicable_work_order: failed, note: translation },
  };
  assert.equal(ecoText(partial, 'storage_action', 'ko').text, partial.storage_action);
  assert.equal(ecoText(partial, 'applicable_work_order', 'ko').text, partial.applicable_work_order);
  assert.equal(ecoText(partial, 'note', 'ko').text, translation.text);
  assert.deepEqual(ecoTranslationState(partial, [], 'ko'), { pending: true, translated: true, failed: true });
  assert.deepEqual(ecoTranslationState(partial, [record], 'zh'), { pending: false, translated: false, failed: false });
  const row = { change_details: '确认', translations: { change_details: pending } };
  assert.deepEqual(ecoTranslationState({}, [row], 'ko'), { pending: true, translated: false, failed: false });
  assert.equal(ecoTranslationState({}, [record], 'ko').translated, true);
});

test('reading translations never changes editor source text or writes it back as Korean', () => {
  const header = {
    ...blankHeader, id: 42, eco_no: 'ECO-42', status: 'OPEN',
    change_reason: '客户要求', change_details: '变更AAN123图纸', translations: record.translations,
  };
  const before = JSON.stringify(header);
  ecoPreview(header, 'ko');
  const payload = savePayload(42, startDocument({ header, details: [], version: 'initial' }));
  assert.equal(payload.header.change_details, record.change_details);
  assert.equal(payload.header.change_reason, record.change_reason);
  assert.equal(Object.hasOwn(payload.header, 'translations'), false);
  assert.equal(JSON.stringify(header), before);
});
