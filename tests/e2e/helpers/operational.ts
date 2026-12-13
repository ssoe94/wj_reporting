import { expect, type Page } from '@playwright/test';

type PageIssueGuard = {
  assertClean: () => void;
};

function base64UrlEncode(value: string) {
  return Buffer.from(value).toString('base64url');
}

function createDevJwt(kind: 'access' | 'refresh') {
  const header = base64UrlEncode(JSON.stringify({ alg: 'HS256', typ: 'JWT' }));
  const payload = base64UrlEncode(JSON.stringify({
    sub: 'dev-admin',
    name: 'superuser',
    env: 'wj-next-local',
    token_kind: kind,
    exp: Math.floor(Date.now() / 1000) + 60 * 60,
  }));
  return `${header}.${payload}.local-preview`;
}

export async function installDevSession(page: Page, language: 'ko' | 'zh' = 'ko') {
  const accessToken = createDevJwt('access');
  const refreshToken = createDevJwt('refresh');

  await page.addInitScript(({ accessToken, refreshToken, language }) => {
    window.localStorage.setItem('wj_next_access_token', accessToken);
    window.localStorage.setItem('wj_next_refresh_token', refreshToken);
    window.localStorage.setItem('access_token', accessToken);
    window.localStorage.setItem('refresh_token', refreshToken);
    window.localStorage.setItem('lang', language);
    window.localStorage.setItem('wj_next_language', language);
    window.localStorage.setItem('wj_next_login_language', language);
  }, { accessToken, refreshToken, language });
}

export function installPageIssueGuard(page: Page): PageIssueGuard {
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  const failedResponses: string[] = [];

  page.on('console', (message) => {
    if (message.type() === 'error') {
      consoleErrors.push(message.text());
    }
  });
  page.on('pageerror', (error) => {
    pageErrors.push(error.message);
  });
  page.on('response', (response) => {
    const status = response.status();
    const url = response.url();
    if (status >= 400 && !url.includes('/favicon')) {
      failedResponses.push(`${status} ${url}`);
    }
  });

  return {
    assertClean() {
      expect(consoleErrors, 'console errors').toEqual([]);
      expect(pageErrors, 'page errors').toEqual([]);
      expect(failedResponses, 'failed network responses').toEqual([]);
    },
  };
}

export async function expectNoUndefinedOrNaN(page: Page) {
  const bodyText = await page.locator('body').innerText();
  expect(bodyText).not.toMatch(/\bundefined\b/i);
  expect(bodyText).not.toMatch(/\bNaN\b/i);
}

/**
 * Mocks the deep-analysis (expert tier) queue reads: one completed `deep_analysis` job per kind/language
 * and a `pending_job` of null. Register before any broader `**\/api/ai/jobs/latest/**` route so that route
 * can `fallback()` to this one for `job_type=deep_analysis`.
 */
export async function installDeepAnalysisMocks(
  page: Page,
  options: { pendingJobStatus?: 'pending' | 'claimed' | 'running' } = {},
) {
  await page.route('**/api/ai/jobs/latest/**', async (route) => {
    const url = new URL(route.request().url());
    if (url.searchParams.get('job_type') !== 'deep_analysis') {
      await route.fallback();
      return;
    }
    const kind = url.searchParams.get('kind') === 'quality_weekly' ? 'quality_weekly' : 'production_weekly';
    const language = url.searchParams.get('language') === 'zh' ? 'zh' : 'ko';
    const isProduction = kind === 'production_weekly';
    await route.fulfill({
      json: {
        model_id: 'chatgpt',
        schedule: { cadence: 'daily', hour: 9, timezone: 'Asia/Shanghai', context_days: 7, date_basis: 'previous_completed_business_day' },
        job: {
          id: isProduction ? 1201 : 1202,
          job_type: 'deep_analysis',
          status: 'completed',
          scope: {
            kind,
            language,
            period_start: '2026-05-11',
            period_end: '2026-05-17',
            trigger: 'weekly',
            model_id: 'claude',
          },
          result_payload: {
            schema_version: 'deep-analysis.v1',
            source: 'claude_desktop_review',
            model_id: 'claude',
            kind,
            language,
            period: { start: '2026-05-11', end: '2026-05-17', day_count: 7, timezone: 'Asia/Shanghai' },
            summary: isProduction
              ? (language === 'ko' ? '주간 사출 완료율은 95%로 계획 대비 안정적이었습니다.' : '每周注塑完成率为 95%，与计划相比保持稳定。')
              : (language === 'ko' ? '주간 품질 이력에서 반복 유형 3건이 확인되었습니다.' : '每周质量记录中发现 3 个重复类型。'),
            findings: [
              {
                title: isProduction
                  ? (language === 'ko' ? '사출 완료율 유지' : '注塑完成率保持稳定')
                  : (language === 'ko' ? '반복 유형 집중' : '重复类型集中'),
                statement: isProduction
                  ? (language === 'ko' ? '5월 15일 사출 완료율 95%가 주간 최고치입니다.' : '5 月 15 日注塑完成率为 95%，是当周最高值。')
                  : (language === 'ko' ? '색차 이력이 3건으로 가장 많습니다.' : '色差记录最多，共 3 条。'),
                evidence_refs: [isProduction ? '2026-05-15:injection.completion_rate' : '2026-05-15:quality.problem_type.color_difference'],
              },
            ],
            actions: [language === 'ko' ? '다음 주 첫 교대에서 계획 대비 진도를 확인하세요.' : '请在下周首个班次检查计划完成进度。'],
            caveats: [language === 'ko' ? '수치는 서버 계산 결과이며 AI가 재계산하지 않았습니다.' : '数值由服务器计算，AI 未重新计算。'],
            llm_fallback: false,
            llm_fallback_code: null,
          },
          error_message: '',
          claimed_by: 'mac-studio-claude-desktop',
          claimed_at: '2026-05-18T08:05:00+08:00',
          started_at: '2026-05-18T08:05:01+08:00',
          completed_at: '2026-05-18T08:09:00+08:00',
          model_name: 'claude',
          model_display_name: 'Claude',
          prompt_version: 'deep-analysis-v1',
          created_at: '2026-05-18T08:00:00+08:00',
          updated_at: '2026-05-18T08:09:00+08:00',
        },
        pending_job: options.pendingJobStatus
          ? {
            id: isProduction ? 1301 : 1302,
            job_type: 'deep_analysis',
            status: options.pendingJobStatus,
            scope: { kind, language, period_start: '2026-05-12', period_end: '2026-05-18', trigger: 'daily', model_id: 'chatgpt' },
            result_payload: {},
            error_message: '',
            claimed_by: options.pendingJobStatus === 'pending' ? null : 'mac-studio-chatgpt-desktop',
            claimed_at: null,
            started_at: null,
            completed_at: null,
            model_name: '',
            model_display_name: 'ChatGPT',
            prompt_version: '',
            created_at: '2026-05-25T08:00:00+08:00',
            updated_at: '2026-05-25T08:00:00+08:00',
          }
          : null,
        failed_job: null,
      },
    });
  });
}

export async function installOperationalApiMocks(
  page: Page,
  options: { unplannedRunning?: boolean; completedStopped?: boolean; boardSources?: boolean } = {},
) {
  const date = '2026-05-18';
  const planRecord = {
    id: 1,
    machine_name: '850T-1',
    lot_no: 'A01',
    model_name: 'MODEL-A',
    part_spec: 'B/C 完',
    product_family_code: 'BC',
    product_family_name: 'Back Cover',
    is_finished_product: true,
    part_no: 'PART-A',
    planned_quantity: 100,
    cavity: 2,
    sequence: 1,
    created_at: '2026-05-18T08:00:00+08:00',
    updated_at: '2026-05-18T08:00:00+08:00',
  };
  const secondPlanRecord = {
    ...planRecord,
    id: 2,
    lot_no: 'A02',
    model_name: 'MODEL-B',
    part_no: 'PART-B',
    sequence: 2,
  };
  const futurePlanRecord = {
    ...planRecord,
    id: 3,
    machine_name: '1800T-7',
    lot_no: 'F01',
    model_name: 'MODEL-FUTURE',
    part_no: 'PART-FUTURE',
    planned_quantity: 80,
    sequence: 1,
  };
  const sameLengthCorePlanRecord = {
    ...planRecord,
    id: 13,
    machine_name: '850T-2',
    lot_no: 'B01',
    model_name: '32QN600',
    part_no: 'ABJ76507604',
    planned_quantity: 198,
    cavity: 1,
    sequence: 1,
  };
  const sameLengthCoreSecondPlanRecord = {
    ...sameLengthCorePlanRecord,
    id: 14,
    lot_no: 'B02',
    model_name: '32QN600-CORE',
    part_no: 'ABJ76507601',
    planned_quantity: 539,
    sequence: 2,
  };
  const compensatedMesPlanRecord = {
    ...planRecord,
    id: 4,
    machine_name: '1300T-3',
    lot_no: 'M01',
    model_name: 'MODEL-MES-COMPENSATED',
    part_no: 'MESCOMP0001',
    planned_quantity: 500,
    cavity: 1,
    sequence: 1,
  };
  const corePlanRecord = {
    ...planRecord,
    id: 5,
    machine_name: '1400T-4',
    lot_no: 'C01',
    model_name: 'MODEL-CORE',
    part_no: 'ABJ76763510',
    planned_quantity: 40,
    cavity: 1,
    sequence: 1,
  };
  const coreSecondPlanRecord = {
    ...corePlanRecord,
    id: 6,
    lot_no: 'C02',
    part_no: 'ABJ76763511',
    planned_quantity: 400,
    sequence: 2,
  };
  const delayedGeneralStopPlanRecord = {
    ...planRecord,
    id: 7,
    machine_name: '1400T-5',
    lot_no: 'G01',
    model_name: 'MODEL-GENERAL-A',
    part_no: 'GENSTOP0001',
    planned_quantity: 40,
    cavity: 1,
    sequence: 1,
  };
  const delayedGeneralStopSecondPlanRecord = {
    ...delayedGeneralStopPlanRecord,
    id: 8,
    lot_no: 'G02',
    model_name: 'MODEL-GENERAL-B',
    part_no: 'GENSTOP0002',
    planned_quantity: 400,
    sequence: 2,
  };
  const rolloverPlanRecord = {
    ...planRecord,
    id: 9,
    machine_name: '1050T-16',
    lot_no: 'R01',
    model_name: '27G523',
    part_no: 'ACQ30854203',
    planned_quantity: 37,
    cavity: 1,
    sequence: 1,
  };
  const rolloverSecondPlanRecord = {
    ...rolloverPlanRecord,
    id: 10,
    lot_no: 'R02',
    part_no: 'ACQ30854211',
    planned_quantity: 1475,
    sequence: 2,
  };
  const duplicatePartPlanRecord = {
    ...planRecord,
    id: 11,
    machine_name: '2500T-6',
    lot_no: 'D01',
    model_name: '24U411B-BA.AWFYJVN',
    part_no: 'ACQ30776309',
    planned_quantity: 1000,
    cavity: 1,
    sequence: 1,
  };
  const duplicatePartSecondPlanRecord = {
    ...duplicatePartPlanRecord,
    id: 12,
    lot_no: 'D02',
    model_name: '24U411B-BA.AWFYJVN',
    planned_quantity: 920,
    sequence: 2,
  };
  const injectionPlanRecords = [
    planRecord,
    secondPlanRecord,
    sameLengthCorePlanRecord,
    sameLengthCoreSecondPlanRecord,
    compensatedMesPlanRecord,
    corePlanRecord,
    coreSecondPlanRecord,
    delayedGeneralStopPlanRecord,
    delayedGeneralStopSecondPlanRecord,
    rolloverPlanRecord,
    rolloverSecondPlanRecord,
    duplicatePartPlanRecord,
    duplicatePartSecondPlanRecord,
  ];
  const tonnageMap: Record<number, string> = {
    1: '850T',
    2: '850T',
    3: '1300T',
    4: '1400T',
    5: '1400T',
    6: '2500T',
    7: '1800T',
    8: '850T',
    9: '850T',
    10: '650T',
    11: '550T',
    12: '550T',
    13: '450T',
    14: '850T',
    15: '650T',
    16: '1050T',
    17: '1200T',
  };
  const machines = Array.from({ length: 17 }, (_, index) => {
    const machineNumber = index + 1;
    const tonnage = tonnageMap[machineNumber] ?? '850T';
    return {
      machine_number: machineNumber,
      machine_name: `${machineNumber}호기`,
      tonnage,
      display_name: `${tonnage}-${machineNumber}`,
    };
  });
  const slotCount = 80;
  const timeSlots = Array.from({ length: slotCount }, (_, index) => {
    const totalMinutes = index * 2;
    const hour = 8 + Math.floor(totalMinutes / 60);
    const minute = totalMinutes % 60;
    const label = `${String(hour).padStart(2, '0')}:${String(minute).padStart(2, '0')}`;
    return {
      hour_offset: index,
      time: `2026-05-18T${label}:00+08:00`,
      label,
      interval_minutes: 2,
    };
  });
  const padSeries = (values: number[], fillValue = 0) => [
    ...values,
    ...Array.from({ length: Math.max(0, slotCount - values.length) }, () => fillValue),
  ].slice(0, slotCount);
  const toCumulative = (values: number[]) => values.reduce<number[]>((totals, value, index) => {
    totals.push((totals[index - 1] ?? 0) + value);
    return totals;
  }, []);
  const machineOneActual = padSeries([
    10, 10, 10, 10,
    0, 0, 0, 0, 0, 0, 0,
    5, 5, 5, 5,
    0, 0, 0, 0, 0, 0,
    1, 3, 7, 7, 7,
  ], 7);
  const machineOneCumulative = toCumulative(machineOneActual);
  const machineTwoActual = Array.from({ length: slotCount }, (_, index) => {
    if (index < 79) return 6;
    return 5;
  });
  const machineTwoCumulative = toCumulative(machineTwoActual);
  const machineThreeActual = Array.from({ length: slotCount }, (_, index) => {
    if (index === 0) return 4.5;
    if (index < 4) return 5;
    if (index < 10) return 0;
    if (index === 10) return 30;
    return 5;
  });
  const machineThreeCumulative = toCumulative(machineThreeActual);
  const machineFourActual = Array.from({ length: slotCount }, (_, index) => {
    if (index < 4) return 10;
    if (index < 10) return 0;
    return 5;
  });
  const machineFourCumulative = toCumulative(machineFourActual);
  const machineFiveActual = Array.from({ length: slotCount }, (_, index) => {
    if (index < 4) return 10;
    if (index < 55) return 0;
    return 5;
  });
  const machineFiveCumulative = toCumulative(machineFiveActual);
  const machineSixActual = Array.from({ length: slotCount }, (_, index) => {
    if (options.completedStopped) {
      if (index < 75) return 25;
      if (index === 75) return 45;
      return 0;
    }
    if (index < 78) return 25;
    if (index === 78) return 24;
    return 0;
  });
  const machineSixCumulative = toCumulative(machineSixActual);
  const machineSevenActual = padSeries([
    0, 2, 2, 2,
    0, 0, 0, 0, 0, 0, 0,
    0, 0, 0, 0,
    0, 0, 0, 0, 0, 0,
    0, 0, 0, 0, 0,
  ]);
  const machineSevenCumulative = toCumulative(machineSevenActual);
  const machineEightActual = Array.from(
    { length: slotCount },
    (_, index) => (options.unplannedRunning || index < 12 ? 1 : 0),
  );
  const machineEightCumulative = toCumulative(machineEightActual);
  const machineSixteenActual = Array.from({ length: slotCount }, (_, index) => {
    if (index < 72) return 20;
    if (index === 72) return 12;
    return 0;
  });
  const machineSixteenCumulative = toCumulative(machineSixteenActual);
  const zeroSeries = Array.from({ length: timeSlots.length }, () => 0);
  const matrixKeys = machines.map((machine) => machine.machine_name);
  const cumulativeProductionMatrix = Object.fromEntries(
    matrixKeys.map((machineName) => [
      machineName,
      machineName === '1호기'
        ? machineOneCumulative
        : machineName === '2호기'
          ? machineTwoCumulative
          : machineName === '3호기'
            ? machineThreeCumulative
            : machineName === '4호기'
              ? machineFourCumulative
              : machineName === '5호기'
                ? machineFiveCumulative
                : machineName === '6호기'
                  ? machineSixCumulative
                  : machineName === '7호기'
                    ? machineSevenCumulative
                    : machineName === '8호기'
                      ? machineEightCumulative
                    : machineName === '16호기'
                      ? machineSixteenCumulative
                      : zeroSeries,
    ]),
  );
  const actualProductionMatrix = Object.fromEntries(
    matrixKeys.map((machineName) => [
      machineName,
      machineName === '1호기'
        ? machineOneActual
        : machineName === '2호기'
          ? machineTwoActual
          : machineName === '3호기'
            ? machineThreeActual
            : machineName === '4호기'
              ? machineFourActual
              : machineName === '5호기'
                ? machineFiveActual
                : machineName === '6호기'
                  ? machineSixActual
                  : machineName === '7호기'
                    ? machineSevenActual
                    : machineName === '8호기'
                      ? machineEightActual
                    : machineName === '16호기'
                      ? machineSixteenActual
                      : zeroSeries,
    ]),
  );
  const oilTemperatureMatrix = Object.fromEntries(
    matrixKeys.map((machineName) => [machineName, machineName === '1호기' ? timeSlots.map((_, index) => 35 + Math.min(index, 3)) : zeroSeries]),
  );
  const powerKwhMatrix = Object.fromEntries(
    matrixKeys.map((machineName) => [machineName, machineName === '1호기' ? timeSlots.map((_, index) => index + 1) : zeroSeries]),
  );
  const powerUsageMatrix = Object.fromEntries(
    matrixKeys.map((machineName) => [machineName, machineName === '1호기' ? timeSlots.map((_, index) => index + 1) : zeroSeries]),
  );

  await page.route('**/api/injection/user/me/**', async (route) => {
    await route.fulfill({
      json: {
        id: 1,
        username: 'superuser',
        email: 'superuser@local.preview',
        is_staff: true,
        groups: ['local-preview'],
        department: 'Production',
        permissions: {
          can_view_injection: true,
          can_view_assembly: true,
          can_view_quality: true,
          can_view_sales: true,
          can_view_development: true,
          can_edit_injection: true,
          can_edit_assembly: true,
          can_edit_quality: true,
          can_edit_sales: true,
          can_edit_development: true,
          is_admin: true,
          can_edit_machining: true,
          can_edit_eco: true,
          can_edit_inventory: true,
        },
      },
    });
  });

  await page.route('**/api/production/plan-dates/**', async (route) => {
    await route.fulfill({ json: { injection: [date], machining: [date] } });
  });

  await page.route('**/api/production/plans/**', async (route) => {
    if (route.request().method() === 'POST') {
      const payload = route.request().postDataJSON() as Record<string, unknown>;
      await route.fulfill({
        json: {
          id: 99,
          ...payload,
          created_at: '2026-05-18T10:00:00+08:00',
          updated_at: '2026-05-18T10:00:00+08:00',
        },
      });
      return;
    }

    if (route.request().method() === 'PATCH') {
      const updates = route.request().postDataJSON() as Partial<typeof planRecord>;
      await route.fulfill({
        json: {
          ...planRecord,
          ...updates,
          planned_quantity: Number(updates.planned_quantity ?? planRecord.planned_quantity),
          updated_at: '2026-05-18T09:00:00+08:00',
        },
      });
      return;
    }

    await route.fulfill({ json: injectionPlanRecords });
  });

  await page.route('**/api/production/part-cavity/**', async (route) => {
    const payload = route.request().postDataJSON() as {
      part_no?: string;
      part_nos?: string[];
      cavity?: number;
      cavity_pattern?: string;
    };
    const partNos = [...new Set((payload.part_nos ?? [payload.part_no ?? planRecord.part_no]).map((partNo) => partNo.toUpperCase()))];
    const patternMatch = String(payload.cavity_pattern ?? '').match(/^(\d+)x(\d+)$/i);
    const partsPerShot = Math.max(1, Number(patternMatch?.[1] ?? 1));
    const cavity = Math.max(1, Number(patternMatch?.[2] ?? payload.cavity ?? 1));
    const cavityGroup = partsPerShot > 1 ? [...partNos].sort().join('+') : partNos[0];
    await route.fulfill({
      json: {
        part_no: partNos[0],
        part_nos: partNos,
        cavity,
        cavity_pattern: `${partsPerShot}x${cavity}`,
        parts_per_shot: partsPerShot,
        cavity_group: cavityGroup,
        total_cavity: partsPerShot * cavity,
      },
    });
  });

  await page.route('**/api/production/plan-change-logs/**', async (route) => {
    await route.fulfill({
      json: {
        date,
        latest_updated_at: '2026-05-18T08:00:00+08:00',
        logs: [],
      },
    });
  });

  await page.route('**/api/production/injection-downtime-confirmations/**', async (route) => {
    const requestUrl = new URL(route.request().url());
    const requestedDate = requestUrl.searchParams.get('date') ?? date;
    if (route.request().method() === 'GET') {
      await route.fulfill({ json: { business_date: requestedDate, latest_updated_at: null, confirmations: [] } });
      return;
    }
    const payload = route.request().postDataJSON() as Record<string, unknown>;
    await route.fulfill({
      json: payload.action === 'reset'
        ? { event_key: payload.event_key, deleted: true }
        : {
          id: 1,
          ...payload,
          confirmed_by_name: 'superuser',
          confirmed_at: '2026-05-18T10:00:00+08:00',
          updated_at: '2026-05-18T10:00:00+08:00',
        },
    });
  });

  await page.route('**/api/production/injection-activity-confirmations/**', async (route) => {
    const requestUrl = new URL(route.request().url());
    const requestedDate = requestUrl.searchParams.get('date') ?? date;
    if (route.request().method() === 'GET') {
      await route.fulfill({ json: { business_date: requestedDate, latest_updated_at: null, confirmations: [] } });
      return;
    }
    const payload = route.request().postDataJSON() as Record<string, unknown>;
    await route.fulfill({
      json: payload.action === 'reset'
        ? { business_date: payload.business_date, machine_key: payload.machine_key, deleted: true }
        : {
          id: 1,
          ...payload,
          confirmed_by_name: 'superuser',
          confirmed_at: '2026-05-18T10:00:00+08:00',
          updated_at: '2026-05-18T10:00:00+08:00',
        },
    });
  });

  await page.route('**/api/production/plan-summary/**', async (route) => {
    const requestUrl = new URL(route.request().url());
    const requestedDate = requestUrl.searchParams.get('date') ?? date;
    const isFutureDate = requestedDate !== date;
    const records = isFutureDate ? [futurePlanRecord] : injectionPlanRecords;
    await route.fulfill({
      json: {
          plan_date: requestedDate,
          latest_updated_at: '2026-05-18T08:00:00+08:00',
          injection: {
            records,
          machine_summary: isFutureDate
            ? [{ machine_name: '1800T-7', plan_qty: 80, plan_date: requestedDate }]
            : [
              { machine_name: '850T-1', plan_qty: 200, plan_date: requestedDate },
              { machine_name: '850T-2', plan_qty: 737, plan_date: requestedDate },
              { machine_name: '1300T-3', plan_qty: 500, plan_date: requestedDate },
              { machine_name: '1400T-4', plan_qty: 440, plan_date: requestedDate },
              { machine_name: '1400T-5', plan_qty: 440, plan_date: requestedDate },
              { machine_name: '2500T-6', plan_qty: 1920, plan_date: requestedDate },
              { machine_name: '1050T-16', plan_qty: 1512, plan_date: requestedDate },
            ],
          model_summary: isFutureDate ? [
            { model_name: 'MODEL-FUTURE', plan_qty: 80, plan_date: requestedDate },
          ] : [
            { model_name: 'MODEL-A', plan_qty: 100, plan_date: date },
            { model_name: 'MODEL-B', plan_qty: 100, plan_date: date },
            { model_name: '32QN600', plan_qty: 198, plan_date: date },
            { model_name: '32QN600-CORE', plan_qty: 539, plan_date: date },
            { model_name: 'MODEL-MES-COMPENSATED', plan_qty: 500, plan_date: date },
            { model_name: 'MODEL-CORE', plan_qty: 440, plan_date: date },
            { model_name: 'MODEL-GENERAL-A', plan_qty: 40, plan_date: date },
            { model_name: 'MODEL-GENERAL-B', plan_qty: 400, plan_date: date },
            { model_name: '27G523', plan_qty: 1512, plan_date: date },
            { model_name: '24U411B-BA.AWFYJVN', plan_qty: 1920, plan_date: date },
          ],
          daily_totals: [{ date: requestedDate, plan_qty: isFutureDate ? 80 : 5749 }],
        },
        machining: {
          records: [],
          machine_summary: [],
          model_summary: [],
          daily_totals: [{ date, plan_qty: 0 }],
        },
      },
    });
  });

  await page.route('**/api/production/status/**', async (route) => {
    await route.fulfill({
      json: {
        injection: [
          {
            machine_name: '850T-1',
            total_planned: 200,
            total_actual: 180,
            progress: 90,
            // Two products require explicit shot allocation to confirm a model change.
            parts: options.boardSources ? [
              { plan_id: 1, part_no: 'PART-A', model_name: 'MODEL-A', planned_quantity: 100,
                allocated_shots: 50, actual_quantity: 100, progress: 100 },
              { plan_id: 2, part_no: 'PART-B', model_name: 'MODEL-B', planned_quantity: 100,
                allocated_shots: 40, actual_quantity: 80, progress: 80 },
            ] : [{
              part_no: 'PART-A',
              model_name: 'MODEL-A',
              planned_quantity: 100,
              actual_quantity: 180,
              progress: 180,
            }],
          },
          {
            machine_name: '850T-2',
            total_planned: 737,
            total_actual: 479,
            progress: 65,
            parts: [{
              part_no: 'ABJ76507604',
              model_name: '32QN600',
              planned_quantity: 737,
              actual_quantity: 479,
              progress: 65,
            }],
          },
          {
            machine_name: '1050T-16',
            total_planned: 1512,
            total_actual: 1452,
            progress: 96,
            parts: [{
              part_no: 'ACQ30854203',
              model_name: '27G523',
              planned_quantity: 37,
              actual_quantity: 1452,
              progress: 3924,
            }],
          },
          {
            machine_name: '2500T-6',
            total_planned: 1920,
            total_actual: 1974,
            progress: 102.8,
            parts: [{
              part_no: 'ACQ30776309',
              model_name: '24U411B-BA.AWFYJVN',
              planned_quantity: 1920,
              actual_quantity: 1974,
              progress: 102.8,
            }],
          },
        ],
        machining: [],
      },
    });
  });

  await page.route('**/api/production/mes-report-stats/**', async (route) => {
    const requestUrl = new URL(route.request().url());
    const requestedPlanType = requestUrl.searchParams.get('plan_type') ?? 'injection';

    if (requestedPlanType === 'injection') {
      await route.fulfill({
        json: {
          date,
          plan_type: 'injection',
          range_mode: 'day',
          range_start: '2026-05-18T08:00:00+08:00',
          range_end: '2026-05-19T08:00:00+08:00',
          latest_synced_at: '2026-05-18T10:30:00+08:00',
          summary: {
            total_planned: 200,
            total_mes: 165,
            gap_qty: -35,
            achievement_rate: 82.5,
            matched_rows: 2,
            plan_only_rows: 0,
            mes_only_rows: 0,
            raw_mes_count: 2,
            grouped_mes_count: 2,
          },
          rows: [
            {
              equipment_key: '1',
              equipment_name: '850T-1',
              equipment_label: '1호기 850T',
              part_no: 'SEMI-PART-A',
              model_name: 'PART-X/A',
              planned_qty: 0,
              mes_qty: 120,
              gap_qty: 120,
              achievement_rate: null,
              mes_report_count: 1,
              latest_report_time: '2026-05-18T10:20:00+08:00',
              compare_status: 'mes_only',
              process_code: 'ZS',
              plan_row_count: 0,
              mes_material_names: ['PART-X/A'],
            },
            {
              equipment_key: '2',
              equipment_name: '850T-2',
              equipment_label: '2호기 850T',
              part_no: 'SEMI-PART-B',
              model_name: 'MODEL-B',
              planned_qty: 0,
              mes_qty: 55,
              gap_qty: 55,
              achievement_rate: null,
              mes_report_count: 1,
              latest_report_time: '2026-05-18T10:30:00+08:00',
              compare_status: 'mes_only',
              process_code: 'ZS',
              plan_row_count: 0,
              mes_material_names: ['MODEL-B'],
            },
            {
              equipment_key: '2',
              equipment_name: '850T-2',
              equipment_label: '2호기 850T',
              part_no: 'ABJ76507604',
              model_name: '32QN600',
              planned_qty: 198,
              mes_qty: 198,
              gap_qty: 0,
              achievement_rate: 100,
              mes_report_count: 1,
              latest_report_time: '2026-05-18T10:32:00+08:00',
              compare_status: 'matched',
              process_code: 'ZS',
              plan_row_count: 1,
              mes_material_names: ['32QN600'],
            },
            {
              equipment_key: '2',
              equipment_name: '850T-2',
              equipment_label: '2호기 850T',
              part_no: 'ABJ76507601',
              model_name: '32QN600-CORE',
              planned_qty: 539,
              mes_qty: 281,
              gap_qty: -258,
              achievement_rate: 52.1,
              mes_report_count: 1,
              latest_report_time: '2026-05-18T10:34:00+08:00',
              compare_status: 'matched',
              process_code: 'ZS',
              plan_row_count: 1,
              mes_material_names: ['32QN600-CORE'],
            },
            {
              equipment_key: '16',
              equipment_name: '1050T-16',
              equipment_label: '16호기 1050T',
              part_no: 'ACQ30854203',
              model_name: '27G523',
              planned_qty: 37,
              mes_qty: 37,
              gap_qty: 0,
              achievement_rate: 100,
              mes_report_count: 1,
              latest_report_time: '2026-05-18T10:36:00+08:00',
              compare_status: 'matched',
              process_code: 'ZS',
              plan_row_count: 1,
              mes_material_names: ['27G523'],
            },
            {
              equipment_key: '16',
              equipment_name: '1050T-16',
              equipment_label: '16호기 1050T',
              part_no: 'ACQ30854211',
              model_name: '27G523',
              planned_qty: 1475,
              mes_qty: 1415,
              gap_qty: -60,
              achievement_rate: 95.9,
              mes_report_count: 1,
              latest_report_time: '2026-05-18T10:40:00+08:00',
              compare_status: 'matched',
              process_code: 'ZS',
              plan_row_count: 1,
              mes_material_names: ['27G523'],
            },
            {
              equipment_key: '6',
              equipment_name: '2500T-6',
              equipment_label: '6호기 2500T',
              part_no: 'ACQ30776309',
              model_name: '24U411B-BA.AWFYJVN',
              planned_qty: 1920,
              mes_qty: 1974,
              gap_qty: 0,
              achievement_rate: 102.8,
              mes_report_count: 2,
              latest_report_time: '2026-05-18T10:42:00+08:00',
              compare_status: 'matched',
              process_code: 'ZS',
              plan_row_count: 2,
              mes_material_names: ['24U411B-BA.AWFYJVN'],
            },
          ],
        },
      });
      return;
    }

    await route.fulfill({
      json: {
        date,
        plan_type: 'machining',
        range_mode: 'day',
        range_start: '2026-05-18T08:00:00+08:00',
        range_end: '2026-05-19T08:00:00+08:00',
        latest_synced_at: null,
        summary: {
          total_planned: 180,
          total_mes: 120,
          gap_qty: -60,
          achievement_rate: 66.7,
          matched_rows: 1,
          plan_only_rows: 1,
          mes_only_rows: 1,
          raw_mes_count: 0,
          grouped_mes_count: 2,
        },
        rows: [
          {
            equipment_key: 'A',
            equipment_name: 'A LINE',
            equipment_label: 'A라인',
            part_no: 'PART-MATCHED',
            model_name: 'MACH-A',
            planned_qty: 100,
            mes_qty: 80,
            gap_qty: -20,
            achievement_rate: 80,
            mes_report_count: 1,
            latest_report_time: '2026-05-18T10:00:00+08:00',
            compare_status: 'matched',
            process_code: 'JG',
            plan_row_count: 1,
          },
          {
            equipment_key: 'B',
            equipment_name: 'B LINE',
            equipment_label: 'B라인',
            part_no: 'PART-PLAN-ONLY',
            model_name: 'MACH-B',
            planned_qty: 80,
            mes_qty: 0,
            gap_qty: -80,
            achievement_rate: 0,
            mes_report_count: 0,
            latest_report_time: null,
            compare_status: 'plan_only',
            process_code: 'JG',
            plan_row_count: 1,
          },
          {
            equipment_key: 'C',
            equipment_name: 'C LINE',
            equipment_label: 'C라인',
            part_no: 'PART-MES-ONLY',
            model_name: 'MACH-C',
            planned_qty: 0,
            mes_qty: 40,
            gap_qty: 40,
            achievement_rate: null,
            mes_report_count: 1,
            latest_report_time: '2026-05-18T11:00:00+08:00',
            compare_status: 'mes_only',
            process_code: 'JG',
            plan_row_count: 0,
          },
        ],
      },
    });
  });

  await page.route('**/api/production/machining/provision/**', async (route) => {
    await route.fulfill({
      json: {
        business_date: date,
        range: {
          plan_date_from: date,
          plan_date_to: '2026-05-20',
          range_start: '2026-05-18T08:00:00+08:00',
          range_end: '2026-05-19T08:00:00+08:00',
        },
        summary: {
          total_planned: 180,
          mes_qty: 80,
          manual_open_qty: 40,
          manual_matched_qty: 0,
          effective_actual_qty: 120,
          gap_qty: -60,
          achievement_rate: 66.7,
          open_manual_count: 1,
          mismatch_count: 0,
          advance_qty: 0,
        },
        rows: [
          {
            business_date: date,
            plan_date: date,
            day_offset: 0,
            plan_id: 21,
            plan_identity_hash: 'machining-a',
            machine_name: 'A LINE',
            equipment_key: 'A',
            equipment_label: 'A라인',
            part_no: 'PART-MATCHED',
            model_name: 'MACH-A',
            lot_no: 'M01',
            sequence: 1,
            planned_qty: 100,
            mes_qty: 80,
            direct_mes_qty: 80,
            matched_manual_qty: 0,
            manual_qty: 0,
            manual_open_qty: 0,
            effective_actual_qty: 80,
            gap_qty: -20,
            achievement_rate: 80,
            status: 'mes_reported',
            defect_qty: 0,
            manual_reports: [],
          },
          {
            business_date: date,
            plan_date: date,
            day_offset: 0,
            plan_id: 22,
            plan_identity_hash: 'machining-b',
            machine_name: 'B LINE',
            equipment_key: 'B',
            equipment_label: 'B라인',
            part_no: 'PART-PLAN-ONLY',
            model_name: 'MACH-B',
            lot_no: 'M02',
            sequence: 1,
            planned_qty: 80,
            mes_qty: 0,
            direct_mes_qty: 0,
            matched_manual_qty: 0,
            manual_qty: 40,
            manual_open_qty: 40,
            effective_actual_qty: 40,
            gap_qty: -40,
            achievement_rate: 50,
            status: 'manual_open',
            defect_qty: 1,
            manual_reports: [],
          },
        ],
      },
    });
  });

  await page.route('**/api/production/machining/manual-reports/**', async (route) => {
    await route.fulfill({
      status: 201,
      json: {
        id: 1,
        business_date: date,
        plan_date: date,
        plan_id: 21,
        machine_name: 'A LINE',
        equipment_key: 'A',
        part_no: 'PART-MATCHED',
        model_name: 'MACH-A',
        lot_no: 'M01',
        sequence: 1,
        planned_qty_at_report: 100,
        good_qty: 20,
        defect_qty: 0,
        total_reported_qty: 20,
        matched_qty: 0,
        open_qty: 20,
        reason_code: 'mes_work_order_missing',
        note: '',
        status: 'open',
        credit_business_date: date,
        reported_by_name: 'dev-admin',
        reported_at: '2026-05-18T10:30:00+08:00',
        updated_at: '2026-05-18T10:30:00+08:00',
        defect_items: [],
      },
    });
  });

  await page.route('**/api/injection/update-recent-snapshots/status/**', async (route) => {
    await route.fulfill({
      json: {
        status: 'completed',
        job_id: 'qa-backfill',
        percent: 100,
        completed_steps: 12,
        total_steps: 12,
        last_slot: '2026-05-18T10:00:00+08:00',
        error: '',
      },
    });
  });

  await page.route('**/api/injection/update-recent-snapshots/**', async (route) => {
    if (route.request().url().includes('/status/')) {
      await route.fulfill({
        json: {
          status: 'completed',
          job_id: 'qa-backfill',
          percent: 100,
          completed_steps: 12,
          total_steps: 12,
          last_slot: '2026-05-18T10:00:00+08:00',
          error: '',
        },
      });
      return;
    }

    await route.fulfill({
      json: {
        status: 'running',
        job_id: 'qa-backfill',
        percent: 20,
        completed_steps: 2,
        total_steps: 12,
        last_slot: '2026-05-18T08:20:00+08:00',
        error: '',
      },
    });
  });

  await page.route('**/api/injection/monitoring-dates/**', async (route) => {
    await route.fulfill({
      json: {
        dates: [date],
        latest_timestamp: '2026-05-18T10:00:00+08:00',
        earliest_timestamp: '2026-05-18T08:00:00+08:00',
      },
    });
  });

  await page.route('**/api/injection/production-matrix/**', async (route) => {
    await route.fulfill({
      json: {
        timestamp: '2026-05-18T10:00:00+08:00',
        interval_type: '2min',
        columns: timeSlots.length,
        time_slots: timeSlots,
        machine_sources: options.boardSources || options.completedStopped ? Object.fromEntries(machines.map(machine => [
          machine.machine_number, { status: 'ok', latest_capacity_at: timeSlots[slotCount - 1].time },
        ])) : undefined,
        machines,
        cumulative_production_matrix: cumulativeProductionMatrix,
        actual_production_matrix: actualProductionMatrix,
        oil_temperature_matrix: oilTemperatureMatrix,
        power_kwh_matrix: powerKwhMatrix,
        power_usage_matrix: powerUsageMatrix,
        mes_source: true,
      },
    });
  });

  await page.route('**/api/production/ai/briefing/**', async (route) => {
    await route.fulfill({
      json: {
        answer: '기준일 2026-05-18 사출 완료율은 95%입니다.',
        severity: 'normal',
        facts: {
          injection: {
            actual_qty: 1632,
            planned_qty: 1712,
            progress_rate: 95,
            time_progress_rate: 10,
            gap_qty: -80,
            status: 'ahead',
            active_equipment_count: 1,
            running_equipment_count: 1,
            total_equipment_count: 17,
          },
          machining: {
            actual_qty: 0,
            planned_qty: 0,
            progress_rate: 0,
            time_progress_rate: null,
            gap_qty: 0,
            status: 'no_plan',
            active_equipment_count: 0,
            running_equipment_count: 0,
            total_equipment_count: 0,
          },
        },
        top_risks: [],
        used_data: [{ name: 'ProductionPlan', row_count: 1, filters: { plan_date: date } }],
        calculation_basis: ['기준일은 08:00 ~ 익일 08:00 기준입니다.'],
        data_freshness: {
          last_plan_updated_at: '2026-05-18T09:55:00+08:00',
          last_mes_recorded_at: '2026-05-18T10:00:00+08:00',
          last_machining_reported_at: null,
          is_stale: false,
        },
        warnings: ['machining_plan_missing'],
        retrieval_trace: [
          'production.plan:date=2026-05-18',
          'injection.mes:business_day=2026-05-18T08:00:00+08:00/2026-05-19T08:00:00+08:00',
        ],
        context_pack: {
          question: 'daily_production_briefing',
          language: 'ko',
          scope: { business_date: date, processes: ['injection', 'machining'] },
          facts: {},
          tables: [],
          calculation_basis: [],
          retrieval_trace: ['production.plan:date=2026-05-18'],
        },
        cache: { hit: false, generated_at: '2026-05-18T10:00:00+08:00', expires_at: null },
      },
    });
  });

  await page.route('**/api/production/ai/ask/**', async (route) => {
    await route.fulfill({
      json: {
        answer: '검증된 서버 계산 결과로 사출 완료율은 95%입니다.',
        source: 'intent_calculated',
        model_id: 'qwen38',
        model_label: 'Qwen 3.8 27B',
        intent: { intent: 'production_summary', filters: {} },
        context: {
          business_date: date,
          range_start: '2026-05-18T08:00:00+08:00',
          range_end: '2026-05-19T08:00:00+08:00',
          recent_range_start: null,
          recent_range_end: null,
        },
        facts: { injection: { actual_qty: 1632, planned_qty: 1712, progress_rate: 95 } },
        used_data: [{ name: 'ProductionPlan', row_count: 1, filters: { plan_date: date } }],
        calculation_basis: ['서버의 검증된 생산 지표 함수를 사용합니다.'],
        data_freshness: {
          last_plan_updated_at: '2026-05-18T09:55:00+08:00',
          last_mes_recorded_at: '2026-05-18T10:00:00+08:00',
          last_machining_reported_at: null,
          is_stale: false,
        },
        warnings: ['ai_model_unavailable'],
        retrieval_trace: ['production.plan:date=2026-05-18'],
        job_id: null,
        job_status: null,
      },
    });
  });

  await page.route('**/api/ai/worker/status/**', async (route) => {
    await route.fulfill({
      json: {
        state: 'offline',
        online: false,
        tier: 'local',
        worker_name: '',
        last_heartbeat_at: null,
        heartbeat_age_seconds: null,
        stale_after_seconds: 180,
        llm_ready: false,
        worker_version: '',
        model_name: '',
        // Mirrors the backend: the registry display name for the local tier even without a heartbeat.
        model_display_name: 'Qwen 3.8 27B',
        available_model_ids: [],
        last_analysis_completed_at: null,
        last_analysis_model_name: '',
        last_analysis_model_display_name: '',
        last_analysis_llm_fallback: null,
        workers: [
          {
            tier: 'local',
            worker_name: 'mac-studio-local-ai',
            state: 'offline',
            online: false,
            model_name: 'Qwen3.8-27B-4bit',
            model_display_name: 'Qwen 3.8 27B',
            available_model_ids: [],
            advertised_model_ids: ['qwen38'],
            llm_ready: false,
            worker_version: 'production-ai-worker-v2',
            worker_compatible: true,
            last_heartbeat_at: '2026-05-17T10:00:00+08:00',
            heartbeat_age_seconds: 86400,
          },
          {
            tier: 'deep',
            worker_name: 'mac-studio-claude-desktop',
            state: 'offline',
            online: false,
            model_name: '',
            model_display_name: 'Claude',
            available_model_ids: [],
            advertised_model_ids: ['claude'],
            llm_ready: null,
            worker_version: 'production-ai-worker-v2',
            worker_compatible: true,
            last_heartbeat_at: null,
            heartbeat_age_seconds: null,
          },
        ],
      },
    });
  });

  await installDeepAnalysisMocks(page);

  await page.route('**/api/ai/jobs/latest/**', async (route) => {
    if (route.request().url().includes('job_type=deep_analysis')) {
      await route.fallback();
      return;
    }
    await route.fulfill({
      json: {
        job: {
          id: 991,
          job_type: 'production_daily_analysis',
          status: 'completed',
          scope: { date, language: 'ko', trigger: 'hourly', model_id: 'qwen38' },
          result_payload: {
            summary: '오래된 시간진도 요약은 표시되면 안 됩니다.',
            source: 'local_llm_rewrite',
            llm_fallback: false,
            model_id: 'qwen38',
            facts: {
              injection: {
                actual_qty: 1632,
                planned_qty: 1712,
                progress_rate: 95,
                time_progress_rate: 9,
                gap_qty: -80,
                status: 'ahead',
                active_equipment_count: 1,
                running_equipment_count: 1,
                total_equipment_count: 17,
              },
              machining: {
                actual_qty: 0,
                planned_qty: 0,
                progress_rate: 0,
                time_progress_rate: null,
                gap_qty: 0,
                status: 'no_plan',
                active_equipment_count: 0,
                running_equipment_count: 0,
                total_equipment_count: 0,
              },
            },
            top_risks: [],
            warnings: ['machining_plan_missing'],
            data_freshness: {
              last_plan_updated_at: '2026-05-18T09:55:00+08:00',
              last_mes_recorded_at: '2026-05-18T10:00:00+08:00',
              last_machining_reported_at: null,
              is_stale: false,
            },
          },
          error_message: '',
          claimed_by: 'mac-studio-local-ai',
          claimed_at: '2026-05-18T09:59:00+08:00',
          started_at: '2026-05-18T09:59:01+08:00',
          completed_at: '2026-05-18T10:00:01+08:00',
          model_name: '/models/Qwen3.8-27B-4bit',
          prompt_version: 'production-daily-v3',
          created_at: '2026-05-18T09:59:00+08:00',
          updated_at: '2026-05-18T10:00:01+08:00',
        },
      },
    });
  });
}
