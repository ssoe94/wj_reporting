import assert from 'node:assert/strict';
import test from 'node:test';
import { planBomErrorMessage, planApprovalErrorMessage } from '../src/domains/production/plan-bom-errors.ts';

test('BOM validation arrays and transport detail objects retain distinct reasons', () => {
  assert.match(planBomErrorMessage({ response: { status: 400, data: ['mes_bom_complex_control'] } }, false), /투입 관리/);
  assert.match(planBomErrorMessage({ response: { status: 502, data: { detail: 'permission_required' } } }, false), /권한/);
  assert.match(planBomErrorMessage({ response: { status: 400, data: ['mes_bom_not_found'] } }, true), /没有MES BOM/);
});

test('untrusted provider text is never displayed, even for unexpected shapes', () => {
  for (const data of [['access_token=SECRET'], { detail: 'SECRET' }, { detail: ['SECRET'] }, 'SECRET', null, ['mes_bom_not_found', 'SECRET'], { detail: '__proto__' }]) {
    assert.doesNotMatch(planBomErrorMessage({ response: { status: 400, data } }, false), /SECRET|access_token|__proto__/);
  }
});

test('login, denied access and temporary failures give actionable fallback text', () => {
  assert.match(planBomErrorMessage({ response: { status: 401 } }, false), /로그인/);
  assert.match(planBomErrorMessage({ response: { status: 403 } }, true), /权限/);
  for (const error of [null, undefined, new Error('SECRET'), { response: { status: 503 } }]) {
    assert.match(planBomErrorMessage(error, false), /초안.*보존/);
  }
});


test('material exception and immutable-row failures give a specific recovery action', () => {
  assert.match(planBomErrorMessage({ response: { status: 400, data: ['mes_bom_external_reason_required'] } }, false), /사유/);
  assert.match(planBomErrorMessage({ response: { status: 400, data: ['mes_bom_search_required'] } }, true), /重新搜索/);
  assert.match(planBomErrorMessage({ response: { status: 400, data: ['mes_bom_fixed_input_changed'] } }, false), /고정 자재/);
});


test('approval conflicts name the recovery action and never echo untrusted error text', () => {
  for (const data of [{ detail: 'mes_bom_changed' }, ['mes_bom_changed']]) {
    assert.match(planApprovalErrorMessage({ response: { status: 409, data } }, false), /BOM.*원료 불러오기/);
    assert.match(planApprovalErrorMessage({ response: { status: 409, data } }, true), /BOM.*重新读取原料/);
  }
  assert.match(planApprovalErrorMessage({ response: { status: 409 } }, false), /초안.*최신 계획/);
  for (const status of [400, 401, 403, 409, 500]) {
    assert.doesNotMatch(planApprovalErrorMessage({ response: { status, data: { detail: 'token=SECRET' } } }, false), /token|SECRET/);
  }
});
