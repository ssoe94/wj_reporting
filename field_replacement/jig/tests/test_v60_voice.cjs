'use strict';
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const {test} = require('node:test');
const {runInNewContext} = require('node:vm');

const transition = runInNewContext(
  readFileSync(join(__dirname, '../static_simple/voice.js'), 'utf8') + '\nvoiceTransition',
);
const empty = {state: 'EMPTY'};
const waiting = {state: 'WAIT_WORK', needs_reopen: false};
const reopen = {...waiting, needs_reopen: true};
const ok = {state: 'OK'};
const alarm = {state: 'ALARM'};
const lost = {state: 'CAMERA_LOST'};

test('each inspection transition requests its tone before Mandarin speech', () => {
  const cases = [
    [empty, waiting, ['ready_tone', 'ready_zh']],
    [waiting, reopen, ['ready_tone', 'reopen_zh']],
    [empty, reopen, ['ready_tone', 'reopen_zh']],
    [waiting, ok, ['ok_tone', 'ok_zh']],
    [waiting, alarm, ['warning_tone', 'ng_zh']],
    [alarm, empty, ['product_tone', 'product_zh']],
    [waiting, lost, ['warning_tone', 'warning_tone']],
  ];
  for (const [before, after, clips] of cases) {
    assert.deepEqual(Array.from(transition(before, after)), clips);
  }
});

test('polling the same state does not repeat an announcement', () => {
  for (const state of [empty, waiting, reopen, ok, alarm, lost]) {
    assert.equal(transition(state, {...state}), null);
  }
  assert.equal(transition(undefined, empty), null);
  assert.equal(transition(ok, empty), null);
  assert.equal(transition(reopen, waiting), null);
});
