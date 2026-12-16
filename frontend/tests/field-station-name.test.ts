import assert from 'node:assert/strict';
import test from 'node:test';
import { fieldStationName } from '../src/domains/field-monitoring/labels.ts';

function localized(name: string) {
  return [fieldStationName(name, ko => ko), fieldStationName(name, (_, zh) => zh)];
}

test('station labels show a single language while retaining machine numbers and shared product identifiers', () => {
  for (const [source, ko, zh] of [
    ['55인치 2 POLE STAND · 55英寸支架组装', '55인치 2 POLE STAND', '55英寸支架组装'],
    ['55인치 비전 동반 모니터 · 55英寸视觉伴随监测', '55인치 비전 동반 모니터', '55英寸视觉伴随监测'],
    ['G7/C7 지그 검사 · G7/C7 支架检测', 'G7/C7 지그 검사', 'G7/C7 支架检测'],
    ['10호기 비전·바코드', '10호기 비전·바코드', '10号机视觉与条码'],
    ['11호기 계량·라벨', '11호기 계량·라벨', '11号机称重与标签'],
    ['11호기 비전 동반 모니터 · 11号机视觉伴随监测', '11호기 비전 동반 모니터', '11号机视觉伴随监测'],
    ['지그 조립 검사 · 工装组装检测', '지그 조립 검사', '工装组装检测'],
    ['UV Vision CF33 · 스틸 트레이 검사 · 钢托盘检测', 'UV Vision CF33 · 스틸 트레이 검사', 'UV Vision CF33 · 钢托盘检测'],
  ]) {
    assert.deepEqual(localized(source), [ko, zh], source);
  }
});

test('other paired names can reverse language order without splitting model numbers or compound terms', () => {
  assert.deepEqual(localized('CF34 · 称重与标签 · 계량·라벨'), ['CF34 · 계량·라벨', 'CF34 · 称重与标签']);
  assert.deepEqual(localized('공정 A·工序 A'), ['공정 A', '工序 A']);
  assert.deepEqual(localized('A/B 조립 / A/B 组装'), ['A/B 조립', 'A/B 组装']);
});

test('unrecognized custom names stay intact instead of dropping or inventing a translation', () => {
  for (const custom of ['G7/C7 · TEST 02', '현장 1 · A라인', '客户定制工位', '10호기 비전·바코드 임시', 'A팀上海']) {
    assert.deepEqual(localized(custom), [custom, custom]);
  }
});
