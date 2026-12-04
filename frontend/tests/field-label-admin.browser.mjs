// Run against a locally built/dev frontend with Playwright from the root dev dependencies.
// All API traffic uses synthetic fixtures; deny all external requests.
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { mkdtemp } from 'node:fs/promises';
const { chromium } = createRequire(import.meta.url)('playwright');
const origin = new URL(process.argv[2] || 'http://127.0.0.1:46254');
assert.ok(['localhost', '127.0.0.1'].includes(origin.hostname));
const evidenceDir = await mkdtemp(join(tmpdir(), 'wj-label-ui-'));
const browser = await chromium.launch({ executablePath: process.env.CHROME_EXECUTABLE || undefined, headless: true });
const token =
  'e30.' +
  Buffer.from(JSON.stringify({ exp: Math.ceil(Date.now() / 1000) + 3600 })).toString('base64url') +
  '.synthetic';
const doc = {
  parts: [{ part_no: 'TEST-054', model_group: '75', side: 'A', enabled: true }],
  reading_rules: [],
  settings: { model_groups: ['75'], ports: {}, printer: '' },
  labels: [
    {
      schema: 'wj.label-revision.v1',
      group: '70/75',
      parts: ['TEST-054'],
      kind: 'fields',
      body: [
        { kind: 'text', x: 36, y: 28, height: 26, width: 24, text: '70/75' },
        { kind: 'barcode', x: 30, y: 85, height: 64, module: 2, text: '{barcode}' },
        { kind: 'text', x: 35, y: 179, height: 20, width: 16, text: '{part_no} {date_code} {serial}' },
      ],
    },
  ],
};
try {
  for (const [lang, width, admin] of [
    ['ko', 1280, true],
    ['zh', 390, false],
  ]) {
    const page = await browser.newPage({ viewport: { width, height: 850 }, serviceWorkers: 'block' });
    page.setDefaultTimeout(12000);
    const ctx = page.context();
    const errs = [];
    page.on('pageerror', (e) => errs.push(e.message));
    let conflict = false,
      proven = false;
    const rev = { state: 'draft', reason: 'fixture', actor: 'fixture', version: 1, at: '2026-11-23', document: doc };
    let snapshot = {
      version: 1,
      approved: null,
      draft: rev,
      can_approve: admin,
      station_id: 'imm11',
      history: [rev],
      proofs: [],
      required_proofs: [{ group: '70/75', parts: ['TEST-054'], digest: 'fake-digest' }],
    };
    const proof = {
      group: '70/75',
      parts: ['TEST-054'],
      digest: 'fake-digest',
      at: '2026-11-23',
      version: 1,
      test_print_ref: 'P054-SYNTHETIC',
      rescan_ref: 'R054-SYNTHETIC',
    };
    await page.addInitScript(
      ({ token, lang }) => {
        for (const k of ['wj_next_access_token', 'access_token', 'wj_next_refresh_token', 'refresh_token'])
          localStorage.setItem(k, token);
        for (const k of ['lang', 'wj_next_language', 'wj_next_login_language']) localStorage.setItem(k, lang);
      },
      { token, lang },
    );
    await ctx.route('**/*', async (route) => {
      const req = route.request(),
        u = new URL(req.url()),
        p = u.pathname;
      if (u.origin !== origin.origin) return route.abort();
      if (!p.startsWith('/api/')) return route.continue();
      if (p === '/api/injection/user/me/')
        return route.fulfill({
          json: {
            id: 1,
            username: 'operator',
            is_staff: false,
            is_superuser: admin,
            is_active: true,
            can_access_field_monitoring: true,
            groups: admin ? [] : ['field-label-editors'],
            permissions: { can_view_injection: true },
          },
        });
      if (p.endsWith('/overview/'))
        return route.fulfill({
          json: {
            stations: [],
            summary: { registered_pc_count: 0, online_pc_count: 0, disconnected_pc_count: 0, exception_count: 0 },
          },
        });
      if (p.endsWith('/label-admin/stations/'))
        return route.fulfill({
          json: { can_approve: admin, stations: [{ station_id: 'imm11', display_name: 'TEST 11' }] },
        });
      if (p.endsWith('/label-config/approve/')) {
        assert.ok(admin);
        const body = req.postDataJSON();
        assert.equal(body.expected_version, snapshot.version);
        assert.deepEqual(body.evidence, [
          {
            group: proof.group,
            parts: proof.parts,
            test_print_ref: proof.test_print_ref,
            rescan_ref: proof.rescan_ref,
          },
        ]);
        const approved = { ...rev, state: 'approved', version: 2 };
        snapshot = {
          ...snapshot,
          version: 2,
          approved,
          draft: null,
          history: [approved, rev],
          proofs: [],
          required_proofs: [],
        };
        return route.fulfill({ json: snapshot });
      }
      if (p.endsWith('/label-config/preview/')) {
        assert.equal(req.postDataJSON().label.group, '70/75');
        return route.fulfill({
          json: {
            width: 709,
            height: 354,
            elements: [
              { kind: 'text', text: '70/75', x: 36, y: 28, width: 70, height: 26 },
              {
                kind: 'barcode',
                text: 'TEST:DO-NOT-USE',
                bits: '110101101'.repeat(32),
                x: 30,
                y: 85,
                width: 288,
                height: 64,
              },
              { kind: 'text', text: 'TEST-NO-PROD TST TEST', x: 35, y: 179, width: 250, height: 20 },
            ],
          },
        });
      }
      if (p.endsWith('/label-config/')) {
        if (req.method() === 'PUT') {
          if (conflict)
            return route.fulfill({ status: 409, json: { code: 'stale_version', version: snapshot.version + 1 } });
          const body = req.postDataJSON();
          assert.equal(body.expected_version, snapshot.version);
          assert.equal(body.document.settings.printer, 'SYNTHETIC');
          const next = { ...rev, version: snapshot.version + 1, document: body.document, reason: body.reason };
          snapshot = {
            ...snapshot,
            version: next.version,
            draft: next,
            history: [next, ...snapshot.history],
            proofs: [],
            required_proofs: [{ group: '70/75', parts: ['TEST-054'], digest: 'fake-digest' }],
          };
        }
        return route.fulfill({ json: { ...snapshot, proofs: proven && snapshot.draft ? [proof] : [] } });
      }
      return route.fulfill({ json: [] });
    });
    await page.goto(new URL('/injection/field-monitoring', origin).href, { waitUntil: 'domcontentloaded' });
    const tr = (ko, zh) => (lang === 'ko' ? ko : zh);
    const btn = (ko, zh) => page.getByRole('button', { name: tr(ko, zh), exact: true });
    await btn('품번·라벨 설정', '品号与标签配置').click();
    if (!admin) assert.equal(await btn('현장 PC 관리', '现场电脑管理').count(), 0);
    const pc = page.getByRole('combobox').filter({ has: page.locator('option[value=imm11]') });
    await pc.selectOption('imm11');
    await btn('라벨', '标签').click();
    await btn('시험값으로 미리보기', '用测试值预览').click();
    await page.getByRole('img', { name: tr('합성 시험 라벨', '模拟测试标签') }).waitFor();
    assert.equal(await page.evaluate(() => document.body.scrollWidth > window.innerWidth + 1), false);
    await page.evaluate(() => window.scrollTo({ top: 0, behavior: 'instant' }));
    await page.screenshot({ path: join(evidenceDir, lang + '.png'), fullPage: true });
    const reason = page.getByLabel(tr('변경·승인 사유', '修改或审批原因'));
    if (admin) {
      await reason.fill('synthetic review');
      assert.equal(await btn('저장된 초안 승인', '批准已保存的草稿').isDisabled(), true);
      await reason.fill('');
      proven = true;
      await btn('최신 버전 불러오기', '载入最新版本').click();
      await page.getByText(proof.test_print_ref + ' / ' + proof.rescan_ref, { exact: true }).waitFor();
      await reason.fill('verified synthetic');
      await btn('저장된 초안 승인', '批准已保存的草稿').click();
      await page.getByText('승인 v2', { exact: true }).waitFor();
    } else assert.equal(await btn('저장된 초안 승인', '批准已保存的草稿').count(), 0);
    await btn('장치·모델 그룹', '设备与型号组').click();
    await page.getByLabel(tr('프린터', '打印机'), { exact: true }).fill('SYNTHETIC');
    await reason.fill('only test fixture');
    await btn('초안 저장', '保存草稿').click();
    await page.getByText(tr('초안을 저장했습니다.', '草稿已保存。'), { exact: true }).waitFor();
    await page.getByLabel(tr('프린터', '打印机'), { exact: true }).fill('PRESERVE-ME');
    await reason.fill('conflict');
    conflict = true;
    await btn('초안 저장', '保存草稿').click();
    await page
      .getByRole('alert')
      .filter({ hasText: tr('다른 사용자', '其他用户') })
      .waitFor();
    assert.equal(await page.getByLabel(tr('프린터', '打印机'), { exact: true }).inputValue(), 'PRESERVE-ME');
    assert.equal(await btn('초안 저장', '保存草稿').isDisabled(), true);
    assert.deepEqual(errs, []);
    await ctx.close();
    console.log(lang, width, 'role, preview, approval guard and stale edit OK');
  }
  console.log('Temporary QA captures:', evidenceDir);
} finally {
  await browser.close();
}
