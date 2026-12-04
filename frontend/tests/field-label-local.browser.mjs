// Integration test for a disposable loopback server and an empty synthetic station.
// Usage: node tests/field-label-local.browser.mjs <fixture.json> <loopback-frontend>
// Fixture keys: api_base, access, station_id, optional device_token. Never use field credentials.
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { readFile, mkdtemp } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
const { chromium } = createRequire(import.meta.url)('playwright');
const f = JSON.parse(await readFile(process.argv[2], 'utf8'));
const ui = new URL(process.argv[3] || 'http://127.0.0.1:46254');
const api = new URL(f.api_base);
for (const u of [ui, api]) assert.ok(u.protocol === 'http:' && ['localhost', '127.0.0.1'].includes(u.hostname));
assert.ok(f.access && f.station_id && /^[A-Za-z0-9_-]+$/.test(f.station_id));
const configs = '/api/field/v1/stations/' + f.station_id + '/label-config/';
const dir = await mkdtemp(join(tmpdir(), 'wj-label-django-ui-'));
const browser = await chromium.launch({ executablePath: process.env.CHROME_EXECUTABLE || undefined });
const data = async (method, path, body, auth = 'Bearer ' + f.access) => {
  const r = await fetch(new URL(path, api.origin), {
    method,
    headers: { authorization: auth, 'content-type': 'application/json' },
    redirect: 'error',
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  return { status: r.status, data: await r.json() };
};
const ok = async (...args) => {
  const r = await data(...args);
  assert.equal(r.status, 200, JSON.stringify(r.data));
  return r.data;
};
try {
  const initial = await ok('GET', configs);
  assert.deepEqual(
    [initial.version, initial.station_id, initial.can_approve],
    [0, f.station_id, true],
    'Requires a fresh synthetic station and local approver',
  );
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 }, serviceWorkers: 'block' });
  page.setDefaultTimeout(10000);
  const issues = [],
    hits = [];
  page.on('pageerror', (e) => issues.push(e.message));
  await page.addInitScript((token) => {
    for (const k of ['wj_next_access_token', 'access_token', 'wj_next_refresh_token', 'refresh_token'])
      localStorage.setItem(k, token);
    for (const k of ['lang', 'wj_next_language', 'wj_next_login_language']) localStorage.setItem(k, 'ko');
  }, f.access);
  await page.context().route('**/*', async (route) => {
    const req = route.request(),
      u = new URL(req.url());
    if (u.origin !== ui.origin) return route.abort();
    if (!u.pathname.startsWith('/api/')) return route.continue();
    if (u.pathname === '/api/field/v1/label-admin/stations/' || u.pathname.startsWith(configs)) {
      const upstream = new URL(u.pathname + u.search, api.origin);
      const reply = await route.fetch({ url: upstream.href, maxRedirects: 0 });
      hits.push([req.method(), u.pathname, reply.status()]);
      return route.fulfill({ response: reply });
    }
    if (u.pathname === '/api/injection/user/me/')
      return route.fulfill({
        json: {
          id: 1,
          username: 'fixture',
          is_superuser: true,
          can_access_field_monitoring: true,
          groups: [],
          permissions: { can_view_injection: true },
        },
      });
    if (u.pathname.endsWith('/overview/'))
      return route.fulfill({
        json: {
          stations: [],
          summary: { registered_pc_count: 0, online_pc_count: 0, disconnected_pc_count: 0, exception_count: 0 },
        },
      });
    return route.fulfill({ json: [] });
  });
  const btn = (name) => page.getByRole('button', { name, exact: true });
  const input = (name) => page.getByLabel(name, { exact: true });
  const reason = input('변경·승인 사유');
  await page.goto(new URL('/injection/field-monitoring', ui).href);
  await btn('품번·라벨 설정').click();
  await page
    .getByRole('combobox')
    .filter({ has: page.locator('option[value="' + f.station_id + '"]') })
    .selectOption(f.station_id);
  await page.getByText('승인본 없음', { exact: true }).waitFor();
  await btn('라벨').click();
  assert.equal(await btn('시험값으로 미리보기').count(), 0);
  await btn('장치·모델 그룹').click();
  await btn('그룹 추가').click();
  await input('모델 그룹 1').fill('85');
  await input('프린터').fill('SYNTHETIC-PRINTER');
  await input('재리딩 스캐너').fill('COM7');
  await reason.fill('synthetic settings');
  await btn('초안 저장').click();
  await page.getByText('초안 v1', { exact: true }).waitFor();
  await reason.fill('fixture only');
  await btn('저장된 초안 승인').click();
  await page.getByText('승인 v2', { exact: true }).waitFor();
  if (f.device_token) {
    const result = await ok('GET', '/api/field/v1/station-config/', undefined, 'WJField ' + f.device_token);
    assert.equal(result.label_config.version, 2);
    assert.equal(result.label_config.document.settings.printer, 'SYNTHETIC-PRINTER');
  }
  await btn('품번').click();
  await btn('품번 추가').click();
  await page.getByRole('textbox', { name: '품번', exact: true }).fill('TEST05485');
  await page
    .getByRole('combobox')
    .filter({ has: page.getByRole('option', { name: 'B', exact: true }) })
    .selectOption('B');
  await btn('리딩 규칙').click();
  await btn('리딩 규칙 추가').click();
  await input('바코드 접두어').fill('TEST');
  await input('최소 길이').fill('7');
  await input('최대 길이').fill('24');
  await btn('라벨').click();
  await btn('85 라벨 추가').click();
  await input('TEST05485').check();
  await page
    .getByRole('combobox')
    .filter({ has: page.locator('option[value=zpl]') })
    .selectOption('zpl');
  const zpl = page.getByRole('textbox', { name: 'ZPL 본문', exact: true });
  const raw = (await zpl.inputValue()).replace('^FD85^FS', '^FDTEST 85^FS');
  await zpl.fill(raw);
  await btn('시험값으로 미리보기').click();
  await page.getByRole('img', { name: '합성 시험 라벨' }).waitFor();
  assert.ok(await page.getByText('TEST 85', { exact: true }).isVisible());
  await reason.fill('new synthetic model and label');
  await btn('초안 저장').click();
  await page.getByText('초안 v3', { exact: true }).waitFor();
  await page.getByText('현장 기록 대기', { exact: true }).waitFor();
  await reason.fill('approval blocked without field proof');
  assert.ok(await btn('저장된 초안 승인').isDisabled());
  const current = await ok('GET', configs);
  assert.deepEqual(current.draft.document.parts, [
    { part_no: 'TEST05485', model_group: '85', side: 'B', enabled: true },
  ]);
  assert.deepEqual(current.draft.document.reading_rules, [
    { part_no: 'TEST05485', prefix: 'TEST', min_length: 7, max_length: 24 },
  ]);
  assert.equal(current.draft.document.labels[0].body, raw);
  const rejected = await data('POST', configs + 'approve/', {
    expected_version: 3,
    reason: 'synthetic missing proof',
    evidence: [],
  });
  assert.equal(rejected.status, 400);
  assert.equal(rejected.data.code, 'physical_proof_required');
  await btn('시험값으로 미리보기').click();
  await page.getByRole('img', { name: '합성 시험 라벨' }).waitFor();
  await page.evaluate(() => window.scrollTo({ top: 0, behavior: 'instant' }));
  await page.screenshot({ path: join(dir, 'actual-api.png'), fullPage: true });
  const updated = structuredClone(current.draft.document);
  updated.settings.printer = 'FIXTURE-CONCURRENT';
  await ok('PUT', configs, { expected_version: 3, document: updated, reason: 'synthetic concurrent edit' });
  await btn('장치·모델 그룹').click();
  await input('프린터').fill('PRESERVE-ON-409');
  await reason.fill('stale document');
  await btn('초안 저장').click();
  await page.getByRole('alert').filter({ hasText: '다른 사용자' }).waitFor();
  assert.equal(await input('프린터').inputValue(), 'PRESERVE-ON-409');
  page.once('dialog', (dialog) => dialog.accept());
  await btn('최신 버전 불러오기').click();
  await page.getByText('초안 v4', { exact: true }).waitFor();
  assert.equal(await input('프린터').inputValue(), 'FIXTURE-CONCURRENT');
  assert.equal((await ok('GET', configs)).approved.version, 2);
  if (f.device_token) {
    const active = await ok('GET', '/api/field/v1/station-config/', undefined, 'WJField ' + f.device_token);
    assert.equal(active.label_config.version, 2);
  }
  assert.ok(hits.some(([m, p, st]) => m === 'PUT' && p === configs && st === 409));
  assert.ok(hits.some(([m, p, st]) => m === 'POST' && p === configs + 'preview/' && st === 200));
  assert.deepEqual(issues, []);
  console.log(
    'Real loopback Django: empty -> save/approve settings -> create exact part, rule, ZPL and preview -> missing proof blocks -> 409 preserves edits -> explicit reload. Approved pull:',
    !!f.device_token,
    'Screenshot:',
    dir,
  );
} finally {
  await browser.close();
}
