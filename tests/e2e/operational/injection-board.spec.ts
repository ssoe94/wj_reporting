import { expect, test, type Page } from '@playwright/test';
import {
  expectNoUndefinedOrNaN,
  installDevSession,
  installOperationalApiMocks,
  installPageIssueGuard,
} from '../helpers/operational';

function createSessionJwt(expiresAt: number, tokenKind: 'access' | 'refresh') {
  const encode = (value: unknown) => Buffer.from(JSON.stringify(value)).toString('base64url');
  return `${encode({ alg: 'HS256', typ: 'JWT' })}.${encode({ exp: expiresAt, token_kind: tokenKind })}.test-signature`;
}

async function installStoredSession(page: Page, access: string, refresh: string) {
  await page.addInitScript(({ access, refresh }) => {
    if (!window.localStorage.getItem('wj_next_access_token') && !window.localStorage.getItem('access_token')) {
      window.localStorage.setItem('wj_next_access_token', access);
      window.localStorage.setItem('access_token', access);
    }
    if (!window.localStorage.getItem('wj_next_refresh_token') && !window.localStorage.getItem('refresh_token')) {
      window.localStorage.setItem('wj_next_refresh_token', refresh);
      window.localStorage.setItem('refresh_token', refresh);
    }
  }, { access, refresh });
}

async function expectKioskLayout(page: Page) {
  const board = page.locator('.injection-board');
  const cells = board.locator('.injection-board__grid > article');
  await expect(board.locator('.injection-board__loading')).toBeHidden();
  await expect(board.locator('.injection-board__summary .injection-board-summary')).toHaveCount(3);
  await expect(cells).toHaveCount(18);
  await expect(cells.last()).toHaveClass(/injection-board-reminders/);
  await expect(board.locator('.injection-board-card .injection-quality__summary')).toHaveCount(17);

  // Measure the actual geometry so a clipped final row cannot pass by being present in the DOM.
  const layout = await board.evaluate((root) => {
    const cards = Array.from(root.querySelectorAll<HTMLElement>('.injection-board__grid > article'));
    const summary = root.querySelector<HTMLElement>('.injection-board__summary')!;
    const sections = [root, summary, ...summary.querySelectorAll<HTMLElement>('.injection-board-summary'), ...cards];
    const boxes = cards.map(card => card.getBoundingClientRect());
    return {
      ids: cards.slice(0, 17).map(card => Number(card.dataset.machine)),
      inOrder: boxes.every((box, i) => {
        const col = i % 6;
        const row = Math.floor(i / 6);
        return Math.abs(box.left - boxes[col].left) < 1 && Math.abs(box.top - boxes[row * 6].top) < 1
          && (!col || box.left >= boxes[i - 1].right - 1)
          && box.top >= (row ? boxes[i - 6].bottom : summary.getBoundingClientRect().bottom) - 1;
      }),
      fullScreen: root.clientWidth === window.innerWidth && root.clientHeight === window.innerHeight,
      clipped: sections.filter(section => {
        const rect = section.getBoundingClientRect();
        return !rect.width || !rect.height || rect.left < -1 || rect.top < -1
          || rect.right > window.innerWidth + 1 || rect.bottom > window.innerHeight + 1
          || section.scrollWidth > section.clientWidth + 1 || section.scrollHeight > section.clientHeight + 1;
      }).map(section => section.dataset.machine || section.className),
      clippedBadges: Array.from(root.querySelectorAll<HTMLElement>('.injection-board-card__header em'))
        .filter(badge => badge.scrollHeight > badge.clientHeight + 1 || badge.scrollWidth > badge.clientWidth + 1)
        .map(badge => badge.textContent),
    };
  });
  expect(layout.ids).toEqual(Array.from({ length: 17 }, (_, index) => index + 1));
  expect(layout.inOrder).toBe(true);
  expect(layout.fullScreen).toBe(true);
  expect(layout.clipped).toEqual([]);
  expect(layout.clippedBadges).toEqual([]);
}

test.describe('injection office board', () => {
  test.beforeEach(async ({ page }) => {
    await page.route('https://fonts.googleapis.com/**', route => route.fulfill({ contentType: 'text/css', body: '' }));
    await page.route('**/api/quality/inspection-requests/capabilities/**', route => route.fulfill({
      json: { can_view: false, can_manage: false, can_submit: false, can_review: false,
        can_view_kanban: false, access_scope: 'assigned_only' },
    }));
    // The board warms part history without a click. Keep these requests within the fixture.
    await page.route('**/api/injection/board-part-cycle-time/**', route => route.fulfill({
      json: { start_date: '2026-04-19', end_date: '2026-05-18', cycle_time_seconds: null, daily: [] },
    }));
  });

  test('restores an expired session after a deployment-style reload', async ({ page }) => {
    const guard = installPageIssueGuard(page);
    await installOperationalApiMocks(page);

    const now = Math.floor(Date.now() / 1000);
    const expiredAccess = createSessionJwt(now - 60, 'access');
    const renewedAccess = createSessionJwt(now + 30 * 60, 'access');
    const originalRefresh = createSessionJwt(now + 7 * 24 * 60 * 60, 'refresh');
    const rotatedRefresh = createSessionJwt(now + 7 * 24 * 60 * 60 + 1, 'refresh');
    let refreshRequests = 0;

    await installStoredSession(page, expiredAccess, originalRefresh);
    await page.route('**/api/token/refresh/', async (route) => {
      refreshRequests += 1;
      expect(route.request().postDataJSON()).toEqual({ refresh: originalRefresh });
      await route.fulfill({ json: { access: renewedAccess, refresh: rotatedRefresh } });
    });

    await page.goto('/production/injection-board/index.html');
    await expect(page.locator('.injection-board__grid')).toBeVisible();
    await expect(page).toHaveURL(/\/production\/injection-board\/index\.html$/);
    expect(refreshRequests).toBe(1);
    expect(await page.evaluate(() => window.localStorage.getItem('wj_next_refresh_token'))).toBe(rotatedRefresh);
    expect(await page.evaluate(() => window.localStorage.getItem('refresh_token'))).toBe(rotatedRefresh);

    await page.reload();
    await expect(page.locator('.injection-board__grid')).toBeVisible();
    await expect(page).toHaveURL(/\/production\/injection-board\/index\.html$/);
    expect(refreshRequests).toBe(1);
    guard.assertClean();
  });

  test('shares one rotated refresh across simultaneous board API 401 responses', async ({ page }) => {
    await installOperationalApiMocks(page);

    const now = Math.floor(Date.now() / 1000);
    const originalAccess = createSessionJwt(now + 30 * 60, 'access');
    const renewedAccess = createSessionJwt(now + 60 * 60, 'access');
    const originalRefresh = createSessionJwt(now + 7 * 24 * 60 * 60, 'refresh');
    const rotatedRefresh = createSessionJwt(now + 7 * 24 * 60 * 60 + 1, 'refresh');
    let refreshRequests = 0;
    let requestsWithOriginalAccess = 0;

    await installStoredSession(page, originalAccess, originalRefresh);
    await page.route('**/api/token/refresh/', async (route) => {
      refreshRequests += 1;
      await new Promise((resolve) => setTimeout(resolve, 75));
      await route.fulfill({ json: { access: renewedAccess, refresh: rotatedRefresh } });
    });

    for (const pattern of [
      '**/api/production/plan-summary/**',
      '**/api/production/status/**',
      '**/api/injection/production-matrix/**',
    ]) {
      await page.route(pattern, async (route) => {
        if (route.request().headers().authorization === `Bearer ${originalAccess}`) {
          requestsWithOriginalAccess += 1;
          await new Promise((resolve) => setTimeout(resolve, 25));
          await route.fulfill({ status: 401, json: { detail: 'expired access' } });
          return;
        }
        await route.fallback();
      });
    }

    await page.goto('/production/injection-board');
    await expect(page.locator('.injection-board__grid')).toBeVisible();
    await expect.poll(() => requestsWithOriginalAccess).toBeGreaterThanOrEqual(2);
    await expect.poll(() => refreshRequests).toBe(1);
    await expect.poll(() => page.evaluate(() => window.localStorage.getItem('wj_next_access_token'))).toBe(renewedAccess);
    await expect.poll(() => page.evaluate(() => window.localStorage.getItem('wj_next_refresh_token'))).toBe(rotatedRefresh);
  });

  test('keeps the previous business date until the 08:00 cutoff', async ({ page }) => {
    const guard = installPageIssueGuard(page);
    await page.clock.setFixedTime(new Date('2026-05-19T07:59:00+08:00'));
    await installOperationalApiMocks(page);
    await installDevSession(page, 'ko');

    await page.goto('/production/injection-board');
    await expect(page.locator('.injection-board__meta > div').first()).toContainText('2026-05-18');
    guard.assertClean();
  });

  test('uses the new business date from 08:00', async ({ page }) => {
    const guard = installPageIssueGuard(page);
    await page.clock.setFixedTime(new Date('2026-05-19T08:00:00+08:00'));
    await installOperationalApiMocks(page);
    await installDevSession(page, 'ko');

    await page.goto('/production/injection-board');
    await expect(page.locator('.injection-board__meta > div').first()).toContainText('2026-05-19');
    guard.assertClean();
  });

  test('renders from the nested static index entry used by production', async ({ page }) => {
    const guard = installPageIssueGuard(page);
    await installOperationalApiMocks(page);
    await installDevSession(page, 'ko');

    await page.goto('/production/injection-board/index.html');
    await expect(page.locator('.injection-board__grid')).toBeVisible();
    await expect(page.locator('.injection-board-card')).toHaveCount(17);

    guard.assertClean();
  });

  test('distinguishes ongoing overproduction from a completed stopped machine', async ({ page }) => {
    const guard = installPageIssueGuard(page);
    await page.clock.setFixedTime(new Date('2026-05-18T10:40:00+08:00'));
    await installOperationalApiMocks(page, { completedStopped: true });
    const accessExpiresAt = Math.floor(new Date('2026-05-19T10:40:00+08:00').getTime() / 1000);
    const refreshExpiresAt = Math.floor(new Date('2026-05-25T10:40:00+08:00').getTime() / 1000);
    await installStoredSession(
      page,
      createSessionJwt(accessExpiresAt, 'access'),
      createSessionJwt(refreshExpiresAt, 'refresh'),
    );

    await page.goto('/production/injection-board');

    const runningOverPlanCard = page.locator('.injection-board-card[data-machine="1"]');
    await expect(runningOverPlanCard).toHaveClass(/injection-board-card--overproducing/);
    await expect(runningOverPlanCard.locator('.injection-board-card__header em')).toHaveText('초과 생산 중');

    const stoppedAtPlanCard = page.locator('.injection-board-card[data-machine="6"]');
    await expect(stoppedAtPlanCard).toHaveClass(/injection-board-card--completed/);
    await expect(stoppedAtPlanCard.locator('.injection-board-card__header em')).toHaveText('생산 완료');

    guard.assertClean();
  });

  test('returns a direct board bookmark to the board after login', async ({ page }) => {
    const guard = installPageIssueGuard(page);
    await installOperationalApiMocks(page);
    await page.route('**/api/token/', async (route) => {
      await route.fulfill({ json: { access: 'board-access-token', refresh: 'board-refresh-token' } });
    });

    await page.goto('/production/injection-board/index.html');
    await expect(page).toHaveURL(/\/login\?/);
    expect(new URL(page.url()).searchParams.get('returnTo')).toBe('/production/injection-board/index.html');

    await page.reload();
    await page.locator('input[autocomplete="username"]').fill('board-user');
    await page.locator('input[autocomplete="current-password"]').fill('board-password');
    await page.locator('form').getByRole('button').click();

    await expect(page).toHaveURL(/\/production\/injection-board\/index\.html$/);
    await expect(page.locator('.injection-board__grid')).toBeVisible();
    await expect(page.locator('.injection-board-card')).toHaveCount(17);
    guard.assertClean();
  });

  test('renders a unified summary, 17 fixed machine positions and inspection reminders in 4K', async ({ page }) => {
    const guard = installPageIssueGuard(page);
    await page.clock.setFixedTime(new Date('2026-05-18T10:40:00+08:00'));
    await installOperationalApiMocks(page, { boardSources: true });
    await installDevSession(page, 'ko');
    await page.setViewportSize({ width: 3840, height: 2160 });

    await page.goto('/production/injection-board');
    await expect(page.getByRole('heading', { name: '사출 실시간 현황판' })).toBeVisible();
    await expect(page.getByTitle('1분 자동 갱신')).toBeVisible();
    await expectKioskLayout(page);
    const summaries = page.locator('.injection-board__summary .injection-board-summary');
    await expect(summaries.nth(0)).toContainText(/형합|가동/);
    await expect(summaries.nth(1)).toContainText(/계획.*(달성률|진도)/);
    await expect(summaries.nth(2)).toContainText('즉시 확인');
    await expect(page.locator('.injection-board-reminders')).toContainText('타임체크');
    await expect(page.locator('.injection-board-card')).toHaveCount(17);
    await expect(page.locator('.injection-board-card__timeline')).toHaveCount(17);
    await expect(page.locator('.injection-board-card__timeline > span')).not.toHaveCount(0);
    const firstTimeline = page.locator('.injection-board-card__timeline').first();
    const firstTimelineModels = await firstTimeline.locator('> span[data-model]').evaluateAll((segments) => (
      segments.map((segment) => ({
        model: segment.getAttribute('data-model'),
        color: (segment as HTMLElement).style.backgroundColor,
      }))
    ));
    expect(new Set(firstTimelineModels.map(({ model }) => model))).toEqual(new Set(['MODEL-A', 'MODEL-B']));
    expect(new Set(firstTimelineModels.map(({ color }) => color)).size).toBe(2);
    await firstTimeline.locator('> span[data-model="MODEL-B"]').first().hover();
    await expect(page.getByRole('tooltip')).toContainText('PART-B');
    await expect(page.getByRole('tooltip')).toContainText('MODEL-B');
    await expect(page.getByRole('tooltip')).toContainText('B/C');
    const firstTimelineBox = await firstTimeline.boundingBox();
    expect(firstTimelineBox).not.toBeNull();
    expect(firstTimelineBox?.height ?? 0).toBeGreaterThanOrEqual(14);
    await page.mouse.move(
      (firstTimelineBox?.x ?? 0) + (firstTimelineBox?.width ?? 0) / 2,
      (firstTimelineBox?.y ?? 0) + (firstTimelineBox?.height ?? 0) / 2,
    );
    await expect(page.getByRole('tooltip')).toContainText('20:00');
    for (let machineNumber = 1; machineNumber <= 17; machineNumber += 1) {
      await expect(page.locator(`.injection-board-card[data-machine="${machineNumber}"]`)).toBeVisible();
    }
    await expect(page.locator('.injection-board-card').first().getByTitle('최근 60분 기준')).toContainText('C/T');
    await expect(page.locator('.injection-board-card__metrics').first()).toContainText(/\d+(?:\.\d+)?%/);
    await expect(page.locator('.injection-board-card').first()).toContainText('MODEL-B');
    await expect(page.locator('.injection-board-card').first()).not.toContainText('필요 C/T');
    await expect(page.getByText('계획없음', { exact: true }).first()).toBeVisible();
    await expect(page.getByText('무계획', { exact: true })).toHaveCount(0);

    const typography = await page.locator('.injection-board').evaluate((board) => {
      const machineMetrics = Array.from(board.querySelectorAll<HTMLElement>('.injection-board-card__metrics'));
      return {
        readableValues: machineMetrics.every(metric => {
          const values = Array.from(metric.querySelectorAll('strong'));
          return values.length >= 2 && values.slice(0, 2).every(value =>
            parseFloat(getComputedStyle(value).fontSize) >= 20 && value.getBoundingClientRect().width > 0);
        }),
        count: machineMetrics.length,
      };
    });
    expect(typography).toEqual({ readableValues: true, count: 17 });

    await expectNoUndefinedOrNaN(page);
    guard.assertClean();
  });

  test('shows the previous business-day summary in a smaller floating layer and closes on one click', async ({ page }) => {
    const guard = installPageIssueGuard(page);
    await page.clock.setFixedTime(new Date('2026-05-19T09:00:00+08:00'));
    await installOperationalApiMocks(page);
    await installDevSession(page, 'ko');
    await page.setViewportSize({ width: 1920, height: 1080 });

    await page.goto('/production/injection-board');
    const cacheKey = 'injection-board:previous-summary:2026-05-18';
    await expect.poll(() => page.evaluate((key) => Boolean(window.localStorage.getItem(key)), cacheKey)).toBe(true);
    const cached = await page.evaluate((key) => JSON.parse(window.localStorage.getItem(key) ?? '{}'), cacheKey);
    expect(cached.businessDate).toBe('2026-05-18');
    expect(cached.version).toBe(3);
    expect(cached.expiresAt).toBe(new Date('2026-05-20T08:00:00+08:00').getTime());
    expect(Object.keys(cached.timelines)).toHaveLength(17);
    expect(cached.timelines['1'][0]).toMatchObject({
      startMs: new Date('2026-05-18T08:00:00+08:00').getTime(),
      endMs: new Date('2026-05-18T08:08:00+08:00').getTime(),
    });

    await page.getByRole('button', { name: '전일 생산 요약' }).click();

    const history = page.locator('.injection-board-history');
    const panel = page.locator('.injection-board-history__panel');
    await expect(history).toBeVisible();
    await expect(panel).toContainText('전일 사출 생산 요약');
    await expect(panel).toContainText('2026-05-18');
    await expect(panel.locator('.injection-board-history__kpi')).toHaveCount(4);
    await expect(panel).toContainText('계획 달성률');
    await expect(panel).toContainText('총 생산수량');
    await expect(panel.locator('.injection-board-history-card')).toHaveCount(17);
    await expect(panel.locator('.injection-board-history-card__timeline')).toHaveCount(17);
    await expect(panel.locator('.injection-board-history-card__timeline > span')).not.toHaveCount(0);
    const historyKpiBox = await panel.locator('.injection-board-history__kpi').first().boundingBox();
    const historyTimeline = panel.locator('.injection-board-history-card__timeline').first();
    const historyTimelineBox = await historyTimeline.boundingBox();
    expect(historyKpiBox?.height ?? 0).toBeGreaterThanOrEqual(100);
    expect(historyTimelineBox?.height ?? 0).toBeGreaterThanOrEqual(12);
    const firstHistorySegment = historyTimeline.locator('> span').first();
    await firstHistorySegment.hover();
    await expect(page.getByRole('tooltip')).toContainText('08:00–08:08');
    const shotLabels = await panel.locator('.injection-board-history-card__shots strong').allTextContents();
    expect(shotLabels.every((label) => /^\d[\d,]*회$/.test(label))).toBe(true);
    const firstHistoryCard = panel.locator('.injection-board-history-card[data-machine="1"]');
    const firstProductTicker = firstHistoryCard.locator('.injection-board-history-card__products');
    await expect(firstProductTicker).toHaveAttribute('aria-label', /Part No\. PART-A, 모델 MODEL-A, 구분 B\/C/);
    await expect(firstProductTicker).toHaveAttribute('aria-label', /Part No\. PART-B, 모델 MODEL-B, 구분 B\/C/);
    await expect(firstProductTicker.locator('.injection-board-history-card__product-item')).toHaveCount(3);
    await page.clock.runFor(4_000);
    await expect(firstProductTicker.locator('.injection-board-history-card__product-track')).toHaveAttribute('style', /translateY\(-33\.333/);

    const metricPositions = await firstHistoryCard.locator('.injection-board-history-card__metrics > div')
      .evaluateAll((metrics) => metrics.map((metric) => metric.getBoundingClientRect().top));
    expect(metricPositions).toHaveLength(3);
    expect(metricPositions[0]).toBeLessThan(metricPositions[1]);
    expect(metricPositions[1]).toBeLessThan(metricPositions[2]);
    const metricTypography = await firstHistoryCard.locator('.injection-board-history-card__metrics > div')
      .evaluateAll((metrics) => metrics.map((metric) => ({
        titleSize: window.getComputedStyle(metric.querySelector('span') as HTMLElement).fontSize,
        valueSize: window.getComputedStyle(metric.querySelector('strong') as HTMLElement).fontSize,
      })));
    expect(new Set(metricTypography.map(({ titleSize }) => titleSize))).toHaveProperty('size', 1);
    expect(new Set(metricTypography.map(({ valueSize }) => valueSize))).toHaveProperty('size', 1);
    await expect(firstHistoryCard.locator('.injection-board-history-card__production-actual--met')).toBeVisible();
    await expect(panel.locator('.injection-board-history-card[data-machine="4"] .injection-board-history-card__production-actual--shortfall')).toBeVisible();
    await expect(panel.locator('.injection-board-history__kpi--outside strong')).not.toContainText('.5');

    const panelBox = await panel.boundingBox();
    expect(panelBox).not.toBeNull();
    expect(panelBox?.width ?? 0).toBeLessThan(1920);
    expect(panelBox?.height ?? 0).toBeLessThan(1080);
    const overflowingHistoryCards = await panel.locator('.injection-board-history-card').evaluateAll((cards) => (
      cards
        .filter((card) => card.scrollWidth > card.clientWidth + 1 || card.scrollHeight > card.clientHeight + 1)
        .map((card) => card.getAttribute('data-machine'))
    ));
    expect(overflowingHistoryCards).toEqual([]);

    await panel.click({ position: { x: 12, y: 12 } });
    await expect(history).toBeHidden();
    await expect(page.locator('.injection-board__grid')).toBeVisible();
    guard.assertClean();
  });

  test('uses the lighter historical matrix and recovers a failed prefetch when the summary is opened', async ({ page }) => {
    await page.clock.setFixedTime(new Date('2026-05-19T09:00:00+08:00'));
    await installOperationalApiMocks(page);
    await installDevSession(page, 'ko');

    let historicalRequests = 0;
    let rejectHistoricalRequest = true;
    const historicalIntervals: string[] = [];
    await page.route('**/api/injection/production-matrix/**', async (route) => {
      const requestUrl = new URL(route.request().url());
      if (requestUrl.searchParams.get('date') !== '2026-05-18') {
        await route.fallback();
        return;
      }

      historicalRequests += 1;
      historicalIntervals.push(requestUrl.searchParams.get('interval') ?? '');
      if (rejectHistoricalRequest) {
        await route.fulfill({ status: 502, json: { detail: 'temporary historical matrix failure' } });
        return;
      }
      await route.fallback();
    });

    await page.goto('/production/injection-board');
    await expect.poll(() => historicalRequests).toBe(4);
    expect(historicalIntervals).toEqual(['10min', '30min', '10min', '30min']);

    rejectHistoricalRequest = false;
    await page.getByRole('button', { name: '전일 생산 요약' }).click();

    const panel = page.locator('.injection-board-history__panel');
    await expect(panel).toBeVisible();
    await expect(panel.locator('.injection-board-history__state--error')).toHaveCount(0);
    await expect(panel.locator('.injection-board-history-card')).toHaveCount(17);
    await expect.poll(() => historicalRequests).toBe(5);
    expect(historicalIntervals.at(-1)).toBe('10min');
  });

  test('shows the previous summary when the optional production status request fails', async ({ page }) => {
    await page.clock.setFixedTime(new Date('2026-05-19T09:00:00+08:00'));
    await installOperationalApiMocks(page);
    await installDevSession(page, 'ko');

    await page.route('**/api/production/status/**', async (route) => {
      const requestUrl = new URL(route.request().url());
      if (requestUrl.searchParams.get('date') === '2026-05-18') {
        await route.fulfill({ status: 503, json: { detail: 'temporary status failure' } });
        return;
      }
      await route.fallback();
    });

    await page.goto('/production/injection-board');
    await page.getByRole('button', { name: '전일 생산 요약' }).click();

    const panel = page.locator('.injection-board-history__panel');
    await expect(panel).toBeVisible();
    await expect(panel.locator('.injection-board-history__state--error')).toHaveCount(0);
    await expect(panel.locator('.injection-board-history-card')).toHaveCount(17);
  });

  test('fits the full board without clipped card content on a 1280 by 720 field display', async ({ page }) => {
    const guard = installPageIssueGuard(page);
    await page.clock.setFixedTime(new Date('2026-05-18T10:40:00+08:00'));
    await installOperationalApiMocks(page, { boardSources: true });
    await installDevSession(page, 'zh');
    await page.setViewportSize({ width: 1280, height: 720 });

    await page.goto('/boards/injection');
    await expectKioskLayout(page);
    await expect(page.locator('.injection-board-reminders')).toContainText('巡检');
    const quality = page.locator('.injection-board-card[data-machine="17"] .injection-quality__summary');
    await expect(quality).toContainText('首检');
    await expect(quality).toContainText('巡检');
    await quality.click();
    const qualityDialog = page.locator('.injection-quality-dialog');
    await expect(qualityDialog).toBeVisible();
    await expect(qualityDialog).toContainText('17号机');
    await qualityDialog.getByRole('button', { name: '关闭' }).click();
    await expect(qualityDialog).toBeHidden();

    const first = page.locator('.injection-board-card[data-machine="1"]');
    await first.locator('.injection-board-card__metric-link').click();
    const history = page.getByRole('dialog');
    await expect(history).toContainText('合模记录');
    await history.getByRole('button', { name: '关闭' }).click();
    await page.getByRole('button', { name: '开启访客模式' }).click();
    await expect(first.locator('.injection-board-card__ct-range')).toContainText('–');
    await expect(first.locator('.injection-board-card__metric-link, .injection-board-card__part-button')).toHaveCount(0);
    await expectKioskLayout(page);
    await page.getByRole('button', { name: '关闭访客模式' }).click();

    await page.getByRole('button', { name: '前日生产摘要' }).click();
    const compactHistoryPanel = page.locator('.injection-board-history__panel');
    await expect(compactHistoryPanel).toBeVisible();
    const compactHistoryLayout = await compactHistoryPanel.evaluate((panel) => ({
      panelOverflow: panel.scrollWidth > panel.clientWidth + 1 || panel.scrollHeight > panel.clientHeight + 1,
      overflowingCards: Array.from(panel.querySelectorAll<HTMLElement>('.injection-board-history-card'))
        .filter((card) => card.scrollWidth > card.clientWidth + 1 || card.scrollHeight > card.clientHeight + 1)
        .map((card) => card.dataset.machine),
    }));
    expect(compactHistoryLayout.panelOverflow).toBe(false);
    expect(compactHistoryLayout.overflowingCards).toEqual([]);
    await expectNoUndefinedOrNaN(page);
    guard.assertClean();
  });

  test('opens from the visible launcher below the production KPI cards', async ({ page }) => {
    const guard = installPageIssueGuard(page);
    await installOperationalApiMocks(page);
    await installDevSession(page, 'ko');

    await page.goto('/production');
    const launcher = page.getByRole('button', { name: '사출 현황판 열기' });
    await launcher.scrollIntoViewIfNeeded();
    await expect(launcher).toBeInViewport();
    const popupPromise = page.waitForEvent('popup');
    await launcher.click();
    const popup = await popupPromise;
    await popup.waitForLoadState('domcontentloaded');
    await expect(popup).toHaveURL(/\/production\/injection-board$/);
    await expect(popup.getByRole('heading', { name: '사출 실시간 현황판' })).toBeVisible();

    await popup.close();
    guard.assertClean();
  });

  test('shares the Korean and Chinese language preference', async ({ page }) => {
    const guard = installPageIssueGuard(page);
    await page.clock.setFixedTime(new Date('2026-05-18T10:40:00+08:00'));
    await installOperationalApiMocks(page, { boardSources: true });
    await installDevSession(page, 'ko');
    await page.setViewportSize({ width: 1100, height: 600 });

    await page.goto('/production/injection-board');
    await expectKioskLayout(page);
    const firstHeader = page.locator('.injection-board-card[data-machine="1"] .injection-board-card__header');
    await expect(firstHeader).toContainText(/01\s*호기/);
    await page.getByRole('button', { name: '中文' }).click();
    await expect(page.getByRole('heading', { name: '注塑实时看板' })).toBeVisible();
    await expect(firstHeader).toContainText(/01\s*号机/);
    await expectKioskLayout(page);
    expect(await page.evaluate(() => window.localStorage.getItem('lang'))).toBe('zh');

    guard.assertClean();
  });
});
