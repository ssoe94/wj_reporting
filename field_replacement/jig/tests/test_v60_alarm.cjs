'use strict';
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const {test} = require('node:test');
const {runInNewContext} = require('node:vm');

const createDialog = runInNewContext(
  readFileSync(join(__dirname, '../static_simple/alarm.js'), 'utf8') + '\ncreateAlarmDialog',
);

function fixture(acknowledge) {
  const dialog = {open: false, showModal() { this.open = true; }, close() { this.open = false; }};
  const button = {disabled: false, focused: 0, focus() { ++this.focused; }};
  const error = {textContent: ''};
  const update = createDialog(dialog, button, error, acknowledge);
  return {dialog, button, error, update};
}

test('only ALARM opens the dialog and only its opening moves focus', () => {
  const {dialog, button, update} = fixture(() => {});
  for (const state of ['EMPTY', 'SETUP', 'CAMERA_LOST', 'WAIT_WORK', 'OK']) {
    update('ALARM');
    assert.equal(dialog.open, true);
    const focused = button.focused;
    update('ALARM');
    assert.equal(button.focused, focused);
    update(state);
    assert.equal(dialog.open, false);
  }
  assert.equal(button.focused, 5);
});

test('rapid clicks submit once and failure allows a retry inside the dialog', async () => {
  let calls = 0, fail;
  const {dialog, button, error, update} = fixture(() => {
    ++calls;
    return calls === 1 ? new Promise((_, reject) => { fail = reject; }) : Promise.resolve();
  });
  update('ALARM');
  const first = button.onclick();
  await button.onclick();
  assert.equal(calls, 1);
  assert.equal(button.disabled, true);
  fail(new Error('request failed'));
  await first;
  assert.equal(error.textContent, 'request failed');
  assert.equal(button.disabled, false);
  await button.onclick();
  await button.onclick();
  assert.equal(calls, 2);
  assert.equal(button.disabled, true);
  assert.equal(dialog.open, true);
  update('EMPTY');
  assert.equal(dialog.open, false);
});
