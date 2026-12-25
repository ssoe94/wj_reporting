import { expect, test } from '@playwright/test';
import { installDevSession, installOperationalApiMocks } from '../helpers/operational';

test.use({ serviceWorkers: 'block' });

test('adds existing and new ECO parts without losing edits or submitting the ECO early', async ({ page, baseURL, isMobile }) => {
  const labels = isMobile
    ? { create: '新增 ECO', plus: '添加料号' }
    : { create: '새 ECO', plus: '품번 추가' };
  const local = new URL(baseURL!);
  expect(['127.0.0.1', 'localhost']).toContain(local.hostname);
  const blocked: string[] = [];
  await page.route('**/*', route => {
    const url = new URL(route.request().url());
    if (url.origin === local.origin && !url.pathname.startsWith('/api/')) return route.continue();
    blocked.push(url.href);
    return route.abort('blockedbyclient');
  });
  await page.route('https://fonts.googleapis.com/**', route => route.fulfill({ contentType: 'text/css', body: '' }));
  await installOperationalApiMocks(page);
  await installDevSession(page, isMobile ? 'zh' : 'ko');


  const existing = { id: 12, part_no: 'AAN00843723', description: 'BASE', model_code: '65UM',
    stock_qty: 0, stock_state: 'ok', stock_at: '2026-12-24T16:00:00Z', part_spec_id: 71, valid_from: '2026-01-01' };
  const fresh = { part_no: 'AAN00843724', description: 'COVER' };
  const saves: unknown[] = [];
  await page.route('**/api/ecos/**', route => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.pathname === '/api/ecos/unified-search/') return route.fulfill({ json: { results: [], count: 0, next: null } });
    if (url.pathname === '/api/ecos/part-options/' && request.method() === 'GET') {
      const query = url.searchParams.get('q') ?? '';
      const results = existing.part_no.includes(query.toUpperCase()) ? [existing] : [];
      return route.fulfill({ json: { results, count: results.length, has_next: false } });
    }
    if (url.pathname !== '/api/ecos/save/' || request.method() !== 'POST') return route.fallback();
    saves.push(request.postDataJSON());
    if (saves.length === 1) return route.fulfill({ status: 503, json: { detail: 'Retry' } });
    return route.fulfill({ json: { id: 42, status: 'WIP' } });
  });

  await page.goto('/eco2');
  await page.getByRole('button', { name: labels.create, exact: true }).click();
  const dialog = page.getByRole('dialog');
  const picker = dialog.locator('.eco-picker');
  const plus = dialog.getByRole('columnheader', { name: /Part No/ }).getByRole('button', { name: labels.plus });
  const rows = dialog.locator('.ee-table tbody tr');
  await dialog.locator('#eco_no').fill('ECO-TEST');
  await plus.click();
  await picker.getByRole('textbox').fill('aan');
  await picker.getByRole('checkbox', { name: existing.part_no }).check();
  await picker.getByRole('button', { name: /선택한 1개 추가|添加已选的 1 个料号/ }).click();
  if (!isMobile) await page.keyboard.press('Escape');
  await expect(picker).toBeHidden();
  await expect(rows).toHaveCount(1);
  await expect(rows.first()).toContainText('BASE');
  await rows.first().getByRole('textbox').fill('Rev B');
  await rows.first().getByRole('combobox').selectOption('CLOSED');
  await plus.click();
  await picker.getByRole('textbox').fill('8437');
  await expect(picker.getByRole('checkbox', { name: existing.part_no })).toBeDisabled();
  await picker.getByRole('button', { name: /^(신규 등록|新增料号)$/ }).click();
  await picker.getByLabel('Part No.', { exact: true }).fill(' aan00843724 ');
  await picker.getByLabel(/^(품명|品名)$/).fill(fresh.description);
  await picker.getByRole('button', { name: /신규 품번 담기|加入新增料号/ }).click();
  if (!isMobile) await page.keyboard.press('Escape');
  await expect(rows).toHaveCount(2);
  await expect(rows.last()).toContainText(fresh.part_no);
  await expect(rows.first().getByRole('textbox')).toHaveValue('Rev B');
  await expect(rows.first().getByRole('combobox')).toHaveValue('CLOSED');
  await dialog.locator('#change_details').fill('Common');
  await dialog.getByRole('button', { name: /빈 행에 공통 내용 적용|空白行套用共通内容/ }).click();
  await expect(rows.last().getByRole('textbox')).toHaveValue('Common');
  await expect(rows.first().getByRole('textbox')).toHaveValue('Rev B');
  await dialog.getByRole('button', { name: /저장 검토|保存前核对/ }).click();
  await expect(dialog.locator('.ee-review')).toContainText(fresh.part_no);
  expect(saves).toEqual([]);
  const confirm = dialog.getByRole('button', { name: /ECO 저장 확정|确认保存 ECO/ });
  await confirm.click();
  await expect(dialog.getByRole('alert')).toBeVisible();
  await confirm.click();
  await expect(dialog).toBeHidden();
  expect(saves).toHaveLength(2);
  expect(saves[1]).toEqual(saves[0]);
  expect(saves[1]).toMatchObject({
    id: null, version: null, header: { eco_no: 'ECO-TEST' }, removed_ids: [],
    details: [
      { id: null, part_id: 12, part_no: existing.part_no, change_details: 'Rev B', status: 'CLOSED' },
      { id: null, part_id: null, ...fresh, change_details: 'Common', status: 'OPEN' },
    ],
  });
  expect(blocked).toEqual([]);
});
