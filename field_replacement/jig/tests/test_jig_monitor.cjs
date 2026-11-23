const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const {test} = require('node:test');
const {runInNewContext} = require('node:vm');

const format = runInNewContext(readFileSync(join(__dirname, '..', 'static_simple', 'jig-monitor.js'), 'utf8') + '\nmonitorRows');
const stats = {
  running: true, camera: 'fault', camera_fault: 'timeout', signal: 'connected', camera_faults: 2,
  counts: {OK: 4, NG: 2, INCOMPLETE: 1}, cycle_samples: 6, cycle_p50_s: 5.3, cycle_p90_s: 8.2,
  exposure_adjustments: 3, observed_judgments: 6, adjustments_per_judgment: 0.5
};

test('monitor status labels and fault details use the selected language', () => {
  const ko = Object.fromEntries(format(stats, 'ko'));
  const zh = Object.fromEntries(format(stats, 'zh'));
  assert.equal(ko['카메라'], '장애 · 수신 시간 초과');
  assert.equal(zh['相机'], '故障 · 接收超时');
  assert.equal(ko['오늘 판정'], '7');
  assert.equal(zh['今日判定'], '7');
  assert.equal(ko['판정당 노출 조정'], '0.5 · 3/6');
  assert.equal(zh['周期'], 'p50 5.3 · p90 8.2 s (n=6)');
});
