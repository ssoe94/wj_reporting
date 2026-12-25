import { expect, test } from '@playwright/test';
import { installDevSession, installOperationalApiMocks } from '../helpers/operational';

test.use({ serviceWorkers: 'block' });

test('adds existing and new ECO parts without losing edits or submitting the ECO early', async ({ page, baseURL, isMobile }) => {
  const labels = isMobile
    ? { create: '新增 ECO', plus: '添加料号', add: '添加', save: '保存' }
    : { create: '새 ECO', plus: '품번 추가', add: '추가', save: '저장' };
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

  const existing = { id: 12, part_no: 'AAN00843723', description: 'BASE' };
  const fresh = { part_no: 'AAN00843724', description: 'COVER' };
  const creates: unknown[] = [];
  const headers: unknown[] = [];
  const batches: unknown[] = [];
  await page.route('**/api/eco-parts/**', route => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.pathname !== '/api/eco-parts/') return route.fallback();
    if (request.method() === 'GET') {
      const results = url.searchParams.get('search') === existing.part_no ? [existing] : [];
      return route.fulfill({ json: { results, next: null } });
    }
    if (request.method() !== 'POST') return route.fallback();
    creates.push(request.postDataJSON());
    if (creates.length === 1) return route.fulfill({ status: 503, json: { detail: 'Retry' } });
    return route.fulfill({ status: 201, json: { ...fresh, id: 27 } });
  });
  await page.route('**/api/injection/inventory/**', route => route.fulfill({ json: { '12': 7, '27': 0 } }));
  await page.route('**/api/ecos/**', route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (request.method() === 'GET' && path === '/api/ecos/') return route.fulfill({ json: [] });
    if (request.method() !== 'POST') return route.fallback();
    if (path === '/api/ecos/') headers.push(request.postDataJSON());
    else if (path === '/api/ecos/42/details/bulk/') batches.push(request.postDataJSON());
    else return route.fallback();
    return route.fulfill({ json: { id: 42 } });
  });

  await page.goto('/eco2');
  await page.getByRole('button', { name: labels.create, exact: true }).click();
  await page.locator('#eco_no').fill('ECO-TEST');
  const form = page.locator('form').filter({ has: page.locator('#eco_no') });
  const plus = form.getByRole('columnheader', { name: /Part No/ }).getByRole('button', { name: labels.plus });
  const dialog = page.getByRole('dialog').filter({ has: page.locator('#modal-part-no') });
  const number = dialog.locator('#modal-part-no');
  const add = dialog.getByRole('button', { name: labels.add, exact: true });
  const rows = form.locator('tbody tr');

  await plus.click();
  await expect(add).toBeDisabled();
  await number.fill('  aan00843723  ');
  await expect(dialog.locator('#modal-description')).toHaveValue(existing.description);
  await expect(add).toBeEnabled();
  await number.press('Enter');
  await expect(rows).toHaveCount(1);
  await expect(rows.first()).toContainText('BASE');
  expect(creates).toEqual([]);
  await rows.first().getByRole('textbox').fill('Rev B');
  await rows.first().getByRole('combobox').selectOption('CLOSED');

  await plus.click();
  await number.fill(' aan00843723 ');
  await expect(dialog.getByRole('alert')).toBeVisible();
  await expect(add).toBeDisabled();
  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
  await expect(rows).toHaveCount(1);

  await plus.click();
  await number.fill(' aan00843724 ');
  await dialog.locator('#modal-description').fill(fresh.description);
  await add.click();
  await expect(dialog.getByRole('alert')).toBeVisible();
  await expect(dialog.locator('#modal-description')).toHaveValue(fresh.description);
  await expect(rows).toHaveCount(1);
  await add.click();
  await expect(rows).toHaveCount(2);
  await expect(rows.last()).toContainText(fresh.part_no);
  await expect(rows.first().getByRole('textbox')).toHaveValue('Rev B');
  await expect(rows.first().getByRole('combobox')).toHaveValue('CLOSED');
  expect(creates).toEqual([fresh, fresh]);
  expect(headers).toEqual([]);
  expect(batches).toEqual([]);

  // Selecting an already added item from search must neither duplicate it nor submit the ECO.
  await form.getByPlaceholder(/모델 또는 Part|搜索型号或料号/).fill(existing.part_no);
  await form.getByRole('checkbox', { name: existing.part_no }).check();
  await form.getByRole('button', { name: /^(선택|选择)$/ }).click();
  await expect(rows).toHaveCount(2);
  await expect(rows.first().getByRole('textbox')).toHaveValue('Rev B');
  expect(headers).toEqual([]);

  await form.getByRole('button', { name: labels.save, exact: true }).click();
  await expect(form).toBeHidden();
  expect(headers).toEqual([expect.objectContaining({ eco_no: 'ECO-TEST' })]);
  expect(batches).toEqual([{ details: [
    { eco_part_spec: 12, change_details: 'Rev B', status: 'CLOSED' },
    { eco_part_spec: 27, change_details: '', status: 'OPEN' },
  ] }]);
  expect(blocked).toEqual([]);
});
