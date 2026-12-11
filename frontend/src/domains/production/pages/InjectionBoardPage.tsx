import { InjectionQualityStatus } from '../components/InjectionQualityStatus';
import { MesProductionReadStatusPanel } from '../components/MesProductionReadStatusPanel';
import { reduceInjectionQuality, type InjectionQualityState } from '../injection-quality-status';
import { selectBoardInspection } from '../injection-quality-binding';
import { boardPartQueryOptions } from "../board-part-api";
import { BOARD_PART_STALE_MS, prefetchBoardParts } from "../board-part-prefetch";
import { BoardPartSummaryModal } from "../components/BoardPartSummaryModal";
import { InjectionKioskBoard } from "../components/InjectionKioskBoard";
import { Fragment, useEffect, useId, useMemo, useState } from "react";
import { isBoardMachineStale, summarizeBoardAvailability } from "@/domains/production/board-availability";
import { getBoardCycleTime, getBoardTone, isMesDataReadyForBusinessDate, type BoardTone } from "@/domains/production/board-machine-status";
import { createPortal } from "react-dom";
import { Link, useSearchParams } from "react-router-dom";
import { MarqueeLine } from "@/shared/components/MarqueeLine";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { History, Maximize2, Minimize2, RefreshCw } from "lucide-react";
import { reloadAfterAuthRefreshSettles } from "@/domains/auth/auth-refresh";
import {
  getInjectionBoardMatrix,
  type InjectionProductionMatrix,
} from "@/domains/mes/api";
import { getProductionPlanSummary, getProductionStatus } from "@/domains/production/api";
import {
  buildRealtimeProgressSummary,
  type RealtimeProgressRow,
  type RealtimeProgressSummary,
} from "@/domains/production/realtime-progress";
import { setStoredLanguage, type AppLanguage, useStoredLanguage } from "@/shared/i18n/language";
import { useShanghaiBusinessDate } from "@/shared/hooks/useShanghaiBusinessDate";
import { useModalFocusTrap } from "@/shared/hooks/useModalFocusTrap";
import { useRetainedValue } from "@/shared/hooks/useRetainedValue";
import { addIsoDateDays } from "@/shared/utils/date";

const BOARD_REFRESH_INTERVAL_MS = 60_000;
const STALE_DATA_THRESHOLD_MS = 5 * 60_000;
const MACHINE_COUNT = 17;
const VISITOR_CYCLE_TIME_MIN_MULTIPLIER = 1.1;
const VISITOR_CYCLE_TIME_MAX_MULTIPLIER = 1.12;
const PREVIOUS_SUMMARY_CACHE_PREFIX = "injection-board:previous-summary:";
const PREVIOUS_SUMMARY_CACHE_VERSION = 4;
// One calm hue for production; consecutive products alternate two shades and a
// thin divider marks each change. Status colors stay reserved for the card state.
const BOARD_PRODUCT_SHADES = ["#0f6e56", "#1d9e75"] as const;

type PreviousSummaryCache = {
  version: number;
  businessDate: string;
  expiresAt: number;
  summary: RealtimeProgressSummary;
  timelines: Record<string, BoardTimelineSegment[]>;
};

type PreviousBoardSnapshot = Pick<PreviousSummaryCache, "summary" | "timelines">;

type BoardTimelineSegment = {
  startPct: number;
  widthPct: number;
  startMs: number;
  endMs: number;
  productKey?: string;
  partNo?: string;
  model?: string;
  classification?: string;
  color?: string;
};

type BoardMachine = {
  machineNumber: number;
  tonnage: string;
  row?: RealtimeProgressRow;
  tone: BoardTone;
  currentCycleTimeSec: number | null;
  activePart: string;
  activePartNumbers: string[];
  activeModel: string;
  activeFamily: string;
  timelineSegments: BoardTimelineSegment[];
};

const boardCopy = {
  ko: {
    title: "사출 실시간 현황판",
    subtitle: "계획, 생산 실적과 최근 60분 C/T를 1분마다 갱신합니다.",
    productionDate: "기준일",
    refreshed: "화면 갱신",
    dataTime: "MES 기준",
    autoRefresh: "1분 자동 갱신",
    previousSummary: "전일 생산 요약",
    previousSummaryTitle: "전일 사출 생산 요약",
    previousSummaryHint: "화면을 누르면 실시간 현황판으로 돌아갑니다.",
    previousPlanResult: "계획 달성률",
    previousTotalOutput: "총 생산수량",
    plannedOutputOnly: "계획 생산 실적 합계",
    operatedEquipment: "가동 설비",
    outsidePlanResult: "계획 외 가동",
    plannedMachinesLabel: "계획 설비",
    actualShots: "실제 형합수",
    productionQuantity: "생산수량",
    partNo: "Part No.",
    classification: "구분",
    quantityPending: "수량 환산 대기",
    pieces: "개",
    actual: "실적",
    plan: "계획",
    machineSummary: "설비별 생산 결과",
    productionRecorded: "생산 실적",
    shortfall: "계획 미달",
    noProduction: "생산 없음",
    previousLoading: "전일 생산 이력을 불러오는 중입니다.",
    previousError: "전일 생산 이력을 불러오지 못했습니다.",
    fullscreen: "전체 화면",
    exitFullscreen: "전체 화면 종료",
    close: "닫기",
    backToBoards: "현황판 목록으로",
    refresh: "지금 새로고침",
    korean: "한국어",
    chinese: "中文",
    overview: "전체 가동 현황",
    planProgress: "계획 생산 진도",
    actionRequired: "즉시 확인 필요",
    totalMachines: "전체 설비",
    managementRequired: "관리 필요",
    timeProgress: "시간 기준",
    paceTitle: "시간 기준 대비 진도",
    progressGap: "진도 차이",
    noIssue: "이상 없음",
    running: "최근 형합 관측",
    plannedRunning: "정상 가동",
    plannedEquipment: "계획 설비",
    plannedMachines: "가동 계획",
    unplannedRunning: "계획 외 가동",
    warning: "진도 확인",
    stopped: "금형 교체 중",
    productionStopped: "현재 정지 추정",
    shotIssue: "형합 실적 이상",
    changeoverEstimate: "전환 후보·현장 확인",
    newRunEstimate: "모델 전환 추정·현장 확인",
    overproducing: "초과 생산 중",
    completed: "생산 완료",
    statusCheckMachines: "형합·상태 이상 설비",
    completedMachines: "완료 설비",
    idle: "형합 미관측",
    stale: "데이터 지연",
    machines: "대",
    shots: "회",
    totalPlan: "계획",
    totalActual: "실적",
    completion: "완료율",
    statusChecks: "형합·상태 이상",
    ctWarnings: "C/T 주의",
    rateWarnings: "진도주의",
    unplanned: "계획없음",
    currentCt: "현재 C/T",
    recentCt: "최근 60분 기준",
    visitorCt: "C/T 범위",
    enableVisitorMode: "방문객 모드 켜기",
    disableVisitorMode: "방문객 모드 끄기",
    progress: "달성률",
    part: "생산 Part",
    model: "모델",
    noPart: "Part 확인 대기",
    noPlan: "계획없음",
    timeline: "24시간 생산 기록",
    timelineHint: "그래프 위치에 마우스를 올리면 해당 시각을 확인할 수 있습니다.",
    timelineRecord: "생산 기록 구간",
    timelineNoRecord: "생산 기록 없음",
    remainingShots: "잔여 형합",
    loading: "사출 현황을 불러오는 중입니다.",
    newDayLoading: "새 기준일의 MES 형합 자료를 기다리는 중입니다.",
    error: "현황 데이터를 불러오지 못했습니다. 1분 후 다시 시도합니다.",
    staleBanner: "일부 설비의 수집 데이터가 없거나 5분 이상 지연됐습니다. 해당 설비의 가동·정지 판단은 보류합니다.",
  },
  zh: {
    title: "注塑实时看板",
    subtitle: "计划、生产实绩与最近60分钟周期每分钟更新。",
    productionDate: "基准日",
    refreshed: "页面更新",
    dataTime: "MES基准",
    autoRefresh: "每分钟自动更新",
    previousSummary: "前日生产摘要",
    previousSummaryTitle: "前日注塑生产摘要",
    previousSummaryHint: "点击画面即可返回实时看板。",
    previousPlanResult: "计划完成率",
    previousTotalOutput: "总生产数量",
    plannedOutputOnly: "计划生产实绩合计",
    operatedEquipment: "运行设备",
    outsidePlanResult: "计划外运行",
    plannedMachinesLabel: "计划设备",
    actualShots: "实际模次",
    productionQuantity: "生产数量",
    partNo: "Part No.",
    classification: "区分",
    quantityPending: "数量待换算",
    pieces: "件",
    actual: "实绩",
    plan: "计划",
    machineSummary: "设备生产结果",
    productionRecorded: "有生产实绩",
    shortfall: "未达计划",
    noProduction: "无生产",
    previousLoading: "正在读取前日生产记录。",
    previousError: "无法读取前日生产记录。",
    fullscreen: "全屏",
    exitFullscreen: "退出全屏",
    close: "关闭",
    backToBoards: "返回看板列表",
    refresh: "立即刷新",
    korean: "한국어",
    chinese: "中文",
    overview: "设备运行总览",
    planProgress: "计划生产进度",
    actionRequired: "需要立即确认",
    totalMachines: "全部设备",
    managementRequired: "需要管理",
    timeProgress: "时间进度",
    paceTitle: "相对时间进度",
    progressGap: "进度差异",
    noIssue: "无异常",
    running: "近期合模已观测",
    plannedRunning: "按计划运行",
    plannedEquipment: "计划设备",
    plannedMachines: "运行计划",
    unplannedRunning: "计划外运行",
    warning: "进度待确认",
    stopped: "正在换模",
    productionStopped: "推测当前停产",
    shotIssue: "合模次数异常",
    changeoverEstimate: "换型候选·待现场确认",
    newRunEstimate: "推测已换型·待现场确认",
    overproducing: "超额生产中",
    completed: "生产完成",
    statusCheckMachines: "合模·状态异常设备",
    completedMachines: "完成设备",
    idle: "未观测到合模",
    stale: "数据延迟",
    machines: "台",
    shots: "模次",
    totalPlan: "计划",
    totalActual: "实绩",
    completion: "完成率",
    statusChecks: "合模·状态异常",
    ctWarnings: "周期注意",
    rateWarnings: "进度注意",
    unplanned: "无计划",
    currentCt: "当前周期",
    recentCt: "最近60分钟基准",
    visitorCt: "周期范围",
    enableVisitorMode: "开启访客模式",
    disableVisitorMode: "关闭访客模式",
    progress: "完成率",
    part: "生产Part",
    model: "型号",
    noPart: "等待确认Part",
    noPlan: "无计划",
    timeline: "24小时生产记录",
    timelineHint: "将鼠标移到图表位置即可查看对应时间。",
    timelineRecord: "生产记录区间",
    timelineNoRecord: "无生产记录",
    remainingShots: "剩余模次",
    loading: "正在读取注塑运行状态。",
    newDayLoading: "正在等待新基准日的MES合模数据。",
    error: "无法读取看板数据，将在1分钟后重试。",
    staleBanner: "部分设备的采集数据缺失或延迟超过5分钟，暂不判定其运行或停机状态。",
  },
} satisfies Record<AppLanguage, Record<string, string>>;

function formatNumber(value: number) {
  return new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 }).format(Math.max(0, value));
}

function getPreviousSummaryCacheKey(businessDate: string) {
  return `${PREVIOUS_SUMMARY_CACHE_PREFIX}${businessDate}`;
}

function getPreviousSummaryCacheExpiry(activeBusinessDate: string) {
  return new Date(`${addIsoDateDays(activeBusinessDate, 1)}T08:00:00+08:00`).getTime();
}

function readPreviousSummaryCache(businessDate: string): PreviousBoardSnapshot | null {
  if (typeof window === "undefined") return null;
  const cacheKey = getPreviousSummaryCacheKey(businessDate);
  try {
    const rawValue = window.localStorage.getItem(cacheKey);
    if (!rawValue) return null;
    const cached = JSON.parse(rawValue) as PreviousSummaryCache;
    if (
      cached.version !== PREVIOUS_SUMMARY_CACHE_VERSION
      || cached.businessDate !== businessDate
      || cached.expiresAt <= Date.now()
      || !Array.isArray(cached.summary?.rows)
      || !cached.timelines
    ) {
      window.localStorage.removeItem(cacheKey);
      return null;
    }
    return { summary: cached.summary, timelines: cached.timelines };
  } catch {
    window.localStorage.removeItem(cacheKey);
    return null;
  }
}

function writePreviousSummaryCache(
  businessDate: string,
  activeBusinessDate: string,
  snapshot: PreviousBoardSnapshot,
) {
  if (typeof window === "undefined") return;
  const cached: PreviousSummaryCache = {
    version: PREVIOUS_SUMMARY_CACHE_VERSION,
    businessDate,
    expiresAt: getPreviousSummaryCacheExpiry(activeBusinessDate),
    ...snapshot,
  };
  try {
    window.localStorage.setItem(getPreviousSummaryCacheKey(businessDate), JSON.stringify(cached));
  } catch {
    // The live query remains available if browser storage is disabled or full.
  }
}

function prunePreviousSummaryCaches(activeBusinessDate: string) {
  if (typeof window === "undefined") return;
  const activeKey = getPreviousSummaryCacheKey(addIsoDateDays(activeBusinessDate, -1));
  for (let index = window.localStorage.length - 1; index >= 0; index -= 1) {
    const key = window.localStorage.key(index);
    if (key?.startsWith(PREVIOUS_SUMMARY_CACHE_PREFIX) && key !== activeKey) {
      window.localStorage.removeItem(key);
    }
  }
}

function formatProductFamily(value: string | null | undefined) {
  const normalized = String(value ?? "").trim().toUpperCase().replaceAll("/", "");
  if (normalized === "BC") return "B/C";
  if (normalized === "CA") return "C/A";
  if (normalized === "GP") return "G/P";
  return String(value ?? "").trim();
}

function formatTime(value: Date | string | null | undefined) {
  if (!value) return "-";
  const date = value instanceof Date ? value : new Date(value);
  if (Number.isNaN(date.getTime())) return "-";
  return new Intl.DateTimeFormat("ko-KR", {
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
    timeZone: "Asia/Shanghai",
  }).format(date);
}

function formatLastShotTime(value: string | null | undefined, businessDate: string) {
  if (!value) return "-";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "-";
  const dateParts = new Intl.DateTimeFormat("en-US", {
    year: "numeric", month: "2-digit", day: "2-digit", timeZone: "Asia/Shanghai",
  }).formatToParts(date);
  const part = (type: string) => dateParts.find((item) => item.type === type)?.value ?? "";
  const shotDate = `${part("year")}-${part("month")}-${part("day")}`;
  return shotDate < businessDate ? `${part("month")}/${part("day")} ${formatTime(date)}` : formatTime(date);
}

function getMachineNumber(value: string | null | undefined) {
  const text = String(value ?? "");
  const suffix = text.match(/-(\d+)\s*$/);
  if (suffix) return Number(suffix[1]);
  const leading = text.match(/^(\d+)\s*(?:호기|号机)/);
  if (leading) return Number(leading[1]);
  return Number.NaN;
}

function getTonnage(value: string | null | undefined) {
  const match = String(value ?? "").match(/(\d+)\s*T?/i);
  return match ? match[1] : "-";
}

function getLatestMesTime(data: InjectionProductionMatrix | undefined) {
  const slotTime = data?.time_slots?.at(-1)?.time;
  const candidate = slotTime ?? data?.timestamp;
  if (!candidate) return null;
  const parsed = new Date(candidate);
  return Number.isNaN(parsed.getTime()) ? null : parsed;
}

function getMachineProductionValues(data: InjectionProductionMatrix, machineNumber: number) {
  const machine = data.machines.find((item) => item.machine_number === machineNumber);
  const candidateKeys = [
    String(machineNumber),
    machine?.machine_name,
    machine?.display_name,
    `${machineNumber}호기`,
  ].filter((value): value is string => Boolean(value));

  for (const key of candidateKeys) {
    const values = data.actual_production_matrix[key];
    if (values) return values;
  }
  return [];
}

function getTimelineSlotMinutes(data: InjectionProductionMatrix, index: number) {
  const explicit = Number(data.time_slots[index]?.interval_minutes ?? 0);
  if (explicit > 0) return explicit;
  const current = new Date(data.time_slots[index]?.time ?? 0);
  const next = new Date(data.time_slots[index + 1]?.time ?? 0);
  const inferred = (next.getTime() - current.getTime()) / 60_000;
  return Number.isFinite(inferred) && inferred > 0 ? inferred : 2;
}

type TimelineProductWindow = {
  startShot: number;
  endShot: number;
  productKey: string;
  partNo: string;
  model: string;
  classification: string;
  color: string;
};

function buildTimelineProductWindows(row: RealtimeProgressRow | undefined): TimelineProductWindow[] {
  if (!row?.segments.length) return [];
  const grouped = new Map<string, {
    allocatedShots: number;
    partNos: Set<string>;
    models: Set<string>;
    classifications: Set<string>;
  }>();

  row.segments.forEach((segment) => {
    const groupKey = segment.shotGroupKey || segment.key;
    const current = grouped.get(groupKey) ?? {
      allocatedShots: 0,
      partNos: new Set<string>(),
      models: new Set<string>(),
      classifications: new Set<string>(),
    };
    current.allocatedShots = Math.max(current.allocatedShots, Number(segment.allocatedShots) || 0);
    if (segment.partNo && segment.partNo !== "-") current.partNos.add(segment.partNo);
    if (segment.modelName && segment.modelName !== "-") current.models.add(segment.modelName);
    const classification = formatProductFamily(segment.productFamilyCode) || segment.productFamilyName || "";
    if (classification) current.classifications.add(classification);
    grouped.set(groupKey, current);
  });

  let cumulativeShots = 0;
  let productIndex = 0;
  return [...grouped.entries()].flatMap(([groupKey, group]) => {
    if (group.allocatedShots <= 0) return [];
    const color = BOARD_PRODUCT_SHADES[productIndex % BOARD_PRODUCT_SHADES.length];
    productIndex += 1;
    const partNo = [...group.partNos].join(" + ") || "-";
    const model = [...group.models].join(" + ") || "-";
    const classification = [...group.classifications].join(" + ") || "-";
    const startShot = cumulativeShots;
    cumulativeShots += group.allocatedShots;
    return [{
      startShot,
      endShot: cumulativeShots,
      productKey: groupKey,
      partNo,
      model,
      classification,
      color,
    }];
  });
}

function buildMachineTimeline(
  businessDate: string,
  data: InjectionProductionMatrix | undefined,
  machineNumber: number,
  row: RealtimeProgressRow | undefined,
) {
  if (!data?.time_slots?.length) return [];
  const businessStart = new Date(`${businessDate}T08:00:00+08:00`);
  const businessEnd = new Date(businessStart.getTime() + 24 * 60 * 60 * 1000);
  const values = getMachineProductionValues(data, machineNumber);
  const productWindows = buildTimelineProductWindows(row);
  const stoppedAt = row?.transition?.stopped_at ? Date.parse(row.transition.stopped_at) : Number.NaN;
  const resumedAtValue = row?.transition?.confirmed_start_at || row?.transition?.estimated_start_at;
  const resumedAt = resumedAtValue ? Date.parse(resumedAtValue) : Number.NaN;
  const intervals: Array<{
    startMs: number;
    endMs: number;
    productKey?: string;
    partNo?: string;
    model?: string;
    classification?: string;
    color?: string;
  }> = [];
  let cumulativeShots = 0;

  data.time_slots.forEach((slot, index) => {
    const slotShots = Number(values[index] ?? 0);
    if (slotShots <= 0) return;
    const slotStart = new Date(slot.time);
    if (Number.isNaN(slotStart.getTime()) || slotStart < businessStart || slotStart >= businessEnd) return;
    const slotMinutes = getTimelineSlotMinutes(data, index);
    const slotStartMs = slotStart.getTime();
    const slotEndMs = Math.min(businessEnd.getTime(), slotStartMs + slotMinutes * 60_000);
    const slotDurationMs = slotEndMs - slotStartMs;
    // Trial shots during an observed changeover have no verified part identity.
    // They must not consume the next product's cumulative shot window.
    const crossesStop = Number.isFinite(stoppedAt) && slotStartMs < stoppedAt && stoppedAt < slotEndMs;
    const crossesResume = Number.isFinite(resumedAt) && slotStartMs < resumedAt && resumedAt < slotEndMs;
    if (crossesStop || crossesResume || (Number.isFinite(stoppedAt) && slotStartMs >= stoppedAt
      && (!Number.isFinite(resumedAt) || slotEndMs <= resumedAt))) {
      intervals.push({ startMs: slotStartMs, endMs: slotEndMs });
      // Mixed-resolution slots cannot identify which shots were setup output.
      // Keep their interval visible without assigning a product color.
      if (crossesStop || crossesResume) cumulativeShots += slotShots;
      return;
    }
    const slotShotEnd = cumulativeShots + slotShots;

    if (!productWindows.length) {
      intervals.push({ startMs: slotStartMs, endMs: slotEndMs });
      cumulativeShots = slotShotEnd;
      return;
    }

    let shotCursor = cumulativeShots;
    while (shotCursor < slotShotEnd) {
      const product = productWindows.find((candidate) => shotCursor < candidate.endShot)
        ?? productWindows.at(-1);
      if (!product) break;
      const boundary = product.endShot > shotCursor
        ? Math.min(slotShotEnd, product.endShot)
        : slotShotEnd;
      const startRatio = (shotCursor - cumulativeShots) / slotShots;
      const endRatio = (boundary - cumulativeShots) / slotShots;
      intervals.push({
        startMs: slotStartMs + slotDurationMs * startRatio,
        endMs: slotStartMs + slotDurationMs * endRatio,
        productKey: product.productKey,
        partNo: product.partNo,
        model: product.model,
        classification: product.classification,
        color: product.color,
      });
      shotCursor = boundary;
    }
    cumulativeShots = slotShotEnd;
  });

  if (!intervals.length) return [];
  const bridgeMinutes = Math.min(15, Math.max(4, ((row?.expectedCycleTimeSec ?? 120) * 3) / 60));
  const merged: typeof intervals = [];
  intervals.forEach((interval) => {
    const previous = merged.at(-1);
    if (
      previous
      && previous.productKey === interval.productKey
      && interval.startMs - previous.endMs <= bridgeMinutes * 60_000
    ) {
      previous.endMs = Math.max(previous.endMs, interval.endMs);
      return;
    }
    merged.push({ ...interval });
  });

  const durationMs = businessEnd.getTime() - businessStart.getTime();
  return merged.map((interval) => {
    const startPct = Math.max(0, Math.min(100, ((interval.startMs - businessStart.getTime()) / durationMs) * 100));
    const widthPct = Math.max(0.25, Math.min(100 - startPct, ((interval.endMs - interval.startMs) / durationMs) * 100));
    return { ...interval, startPct, widthPct };
  });
}

function buildBoardTimelines(
  businessDate: string,
  data: InjectionProductionMatrix | undefined,
  summary: RealtimeProgressSummary,
) {
  const rowsByMachine = new Map<number, RealtimeProgressRow>();
  summary.rows.forEach((row) => {
    const machineNumber = getMachineNumber(row.label) || Number(row.key);
    if (Number.isFinite(machineNumber)) rowsByMachine.set(machineNumber, row);
  });
  return Object.fromEntries(Array.from({ length: MACHINE_COUNT }, (_, index) => {
    const machineNumber = index + 1;
    return [String(machineNumber), buildMachineTimeline(
      businessDate,
      data,
      machineNumber,
      rowsByMachine.get(machineNumber),
    )];
  }));
}

function getActiveProduct(row: RealtimeProgressRow | undefined, fallback: string, noPlan: string) {
  if (!row?.segments.length) {
    return { part: row?.isRunning ? fallback : noPlan, partNumbers: [], model: "", family: "" };
  }
  const activeSegment = row.segments.find((segment) => segment.planId === row.transition?.current_plan_id)
    ?? row.segments.find((segment) => segment.status === "in_progress")
    ?? row.segments.find((segment) => segment.status === "pending")
    ?? row.segments.at(-1);
  if (!activeSegment) return { part: fallback, partNumbers: [], model: "", family: "" };

  const paired = activeSegment.shotGroupKey
    ? row.segments.filter((segment) => segment.shotGroupKey === activeSegment.shotGroupKey)
    : [activeSegment];
  return {
    part: paired.map((segment) => segment.partNo).filter(Boolean).join(" + ") || fallback,
    partNumbers: [...new Set(paired.map((segment) => segment.partNo).filter(Boolean))],
    model: [...new Set(paired.map((segment) => segment.modelName).filter((value) => value && value !== "-"))].join(" + "),
    family: [...new Set(paired.map((segment) => formatProductFamily(segment.productFamilyCode)).filter(Boolean))].join(" + "),
  };
}

function getStatusLabel(tone: BoardTone, copy: typeof boardCopy.ko) {
  return {
    running: copy.plannedRunning,
    warning: copy.warning,
    shot_issue: copy.shotIssue,
    production_stopped: copy.productionStopped,
    transition_review: copy.changeoverEstimate,
    stopped: copy.stopped,
    overproducing: copy.overproducing,
    completed: copy.completed,
    unplanned: copy.unplannedRunning,
    idle: copy.idle,
    stale: copy.stale,
  }[tone];
}

function buildBoardMachines(
  businessDate: string,
  summary: RealtimeProgressSummary,
  mesData: InjectionProductionMatrix | undefined,
  elapsedRate: number,
  isStale: boolean,
  noPartText: string,
  noPlanText: string,
) {
  const rowsByMachine = new Map<number, RealtimeProgressRow>();
  summary.rows.forEach((row) => {
    const machineNumber = getMachineNumber(row.label) || Number(row.key);
    if (Number.isFinite(machineNumber)) rowsByMachine.set(machineNumber, row);
  });
  const mesMachines = new Map((mesData?.machines ?? []).map((machine) => [machine.machine_number, machine]));

  return Array.from({ length: MACHINE_COUNT }, (_, index): BoardMachine => {
    const machineNumber = index + 1;
    const row = rowsByMachine.get(machineNumber);
    const mesMachine = mesMachines.get(machineNumber);
    const tone = getBoardTone(row, elapsedRate, isStale || isBoardMachineStale(mesData?.machine_sources, machineNumber, Date.now()));
    const currentCycleTimeSec = getBoardCycleTime(row, tone);
    const activeProduct = getActiveProduct(row, noPartText, noPlanText);
    return {
      machineNumber,
      tonnage: getTonnage(mesMachine?.tonnage || row?.label || mesMachine?.display_name),
      row,
      tone,
      currentCycleTimeSec,
      activePart: activeProduct.part,
      activePartNumbers: activeProduct.partNumbers,
      activeModel: activeProduct.model,
      activeFamily: activeProduct.family,
      timelineSegments: buildMachineTimeline(
        businessDate,
        mesData,
        machineNumber,
        row,
      ),
    };
  });
}

type HistoryProduct = {
  partNo: string;
  model: string;
  classification: string;
};

function getHistoryProducts(row: RealtimeProgressRow | undefined, fallback: string, noPlan: string): HistoryProduct[] {
  const segments = row?.segments ?? [];
  const producedSegments = segments.filter((segment) => (
    Number(segment.estimatedQty) > 0 || Number(segment.allocatedShots) > 0
  ));
  const visibleSegments = producedSegments.length ? producedSegments : segments;
  const uniqueProducts = new Map<string, { partNo: string; model: string; classification: string }>();

  visibleSegments.forEach((segment) => {
    const partNo = segment.partNo || "-";
    const model = segment.modelName && segment.modelName !== "-" ? segment.modelName : "-";
    const classification = formatProductFamily(segment.productFamilyCode)
      || segment.productFamilyName
      || "-";
    const key = `${partNo}\u0000${model}\u0000${classification}`;
    if (!uniqueProducts.has(key)) {
      uniqueProducts.set(key, { partNo, model, classification });
    }
  });

  if (uniqueProducts.size) return [...uniqueProducts.values()];
  return [{
    partNo: row?.isRunning ? fallback : noPlan,
    model: "-",
    classification: "-",
  }];
}

function HistoryProductTicker({
  classificationLabel,
  modelLabel,
  partNoLabel,
  products,
}: {
  classificationLabel: string;
  modelLabel: string;
  partNoLabel: string;
  products: HistoryProduct[];
}) {
  const [position, setPosition] = useState(0);
  const [isTransitioning, setIsTransitioning] = useState(true);
  const [isPaused, setIsPaused] = useState(false);
  const accessibleLabel = products
    .map((product) => `${partNoLabel} ${product.partNo}, ${modelLabel} ${product.model}, ${classificationLabel} ${product.classification}`)
    .join(" / ");
  const tickerProducts = products.length > 1 ? [...products, products[0]] : products;

  useEffect(() => {
    setPosition(0);
    setIsTransitioning(false);
    const frame = window.requestAnimationFrame(() => setIsTransitioning(true));
    return () => window.cancelAnimationFrame(frame);
  }, [accessibleLabel]);

  useEffect(() => {
    if (products.length <= 1 || isPaused) return undefined;
    const timer = window.setInterval(() => {
      setIsTransitioning(true);
      setPosition((current) => current + 1);
    }, 3_500);
    return () => window.clearInterval(timer);
  }, [isPaused, products.length]);

  function handleTransitionEnd() {
    if (position < products.length) return;
    setIsTransitioning(false);
    setPosition(0);
    window.requestAnimationFrame(() => {
      window.requestAnimationFrame(() => setIsTransitioning(true));
    });
  }

  return (
    <div
      aria-label={accessibleLabel}
      className={`injection-board-history-card__products${products.length > 1 ? " is-rolling" : ""}`}
      onMouseEnter={() => setIsPaused(true)}
      onMouseLeave={() => setIsPaused(false)}
      title={accessibleLabel}
    >
      <div
        aria-hidden="true"
        className={`injection-board-history-card__product-track${isTransitioning ? " is-transitioning" : ""}`}
        onTransitionEnd={handleTransitionEnd}
        style={{ transform: `translateY(-${position * (100 / tickerProducts.length)}%)` }}
      >
        {tickerProducts.map((product, index) => (
          <div className="injection-board-history-card__product-item" key={`${product.partNo}-${product.model}-${product.classification}-${index}`}>
            <b>{partNoLabel}</b> {product.partNo}
            <i>·</i>
            <b>{modelLabel}</b> {product.model}
            <i>·</i>
            <b>{classificationLabel}</b> {product.classification}
          </div>
        ))}
      </div>
    </div>
  );
}

type TimelineTooltip = {
  left: number;
  top: number;
  cursorPct: number;
  time: string;
  detail: string;
  product?: string;
};

const TIMELINE_TICK_HOURS = [4, 8, 12, 16, 20];
/** Sporadic setup or test shots do not make an unplanned machine "producing", so no stop hatching. */
const TIMELINE_GAP_MIN_SHOTS = 50;

function ProductionTimeline({
  businessDate,
  className,
  language,
  machineNumber,
  segments,
  nowPct = 0,
  showGaps = false,
}: {
  businessDate: string;
  className: string;
  language: AppLanguage;
  machineNumber: number;
  segments: BoardTimelineSegment[];
  /** Position of the latest MES observation within the business day, 0-100. */
  nowPct?: number;
  /** Hatch the part of the day already elapsed; production segments cover it where shots exist. */
  showGaps?: boolean;
}) {
  const copy = boardCopy[language];
  const tooltipId = useId();
  const [tooltip, setTooltip] = useState<TimelineTooltip | null>(null);
  const businessStartMs = new Date(`${businessDate}T08:00:00+08:00`).getTime();
  const durationMs = 24 * 60 * 60 * 1000;
  const machineLabel = `${machineNumber}${language === "ko" ? "호기" : "号机"}`;

  function showTooltip(clientX: number, track: HTMLDivElement) {
    const bounds = track.getBoundingClientRect();
    if (bounds.width <= 0) return;
    const ratio = Math.max(0, Math.min(1, (clientX - bounds.left) / bounds.width));
    const pointMs = businessStartMs + ratio * durationMs;
    const activeSegment = segments.find((segment) => pointMs >= segment.startMs && pointMs < segment.endMs);
    const detail = activeSegment
      ? `${copy.timelineRecord} ${formatTime(new Date(activeSegment.startMs))}–${formatTime(new Date(activeSegment.endMs))}`
      : copy.timelineNoRecord;
    const product = activeSegment?.model
      ? `${copy.partNo} ${activeSegment.partNo || "-"} · ${copy.model} ${activeSegment.model} · ${copy.classification} ${activeSegment.classification || "-"}`
      : undefined;
    const horizontalMargin = 128;
    setTooltip({
      left: Math.max(horizontalMargin, Math.min(window.innerWidth - horizontalMargin, clientX)),
      top: Math.max(48, bounds.top - 8),
      cursorPct: ratio * 100,
      time: formatTime(new Date(pointMs)),
      detail,
      product,
    });
  }

  return (
    <>
      <div
        aria-describedby={tooltip ? tooltipId : undefined}
        aria-label={`${machineLabel} ${copy.timeline}. ${copy.timelineHint}`}
        className={`${className} injection-board-timeline`}
        onBlur={() => setTooltip(null)}
        onFocus={(event) => {
          const bounds = event.currentTarget.getBoundingClientRect();
          showTooltip(bounds.left + bounds.width / 2, event.currentTarget);
        }}
        onPointerLeave={() => setTooltip(null)}
        onPointerMove={(event) => showTooltip(event.clientX, event.currentTarget)}
        role="group"
        tabIndex={0}
      >
        {showGaps && nowPct > 0 ? (
          <i aria-hidden="true" className="injection-board-timeline__gap" style={{ width: `${Math.min(100, nowPct)}%` }} />
        ) : null}
        {TIMELINE_TICK_HOURS.map((hour) => (
          <i aria-hidden="true" className="injection-board-timeline__tick" key={hour} style={{ left: `${(hour / 24) * 100}%` }} />
        ))}
        {nowPct > 0 && nowPct < 100 ? (
          <>
            <i aria-hidden="true" className="injection-board-timeline__future" style={{ left: `${nowPct}%` }} />
            <i aria-hidden="true" className="injection-board-timeline__now" style={{ left: `${nowPct}%` }} />
          </>
        ) : null}
        {segments.map((segment, index) => {
          const rangeLabel = `${formatTime(new Date(segment.startMs))}–${formatTime(new Date(segment.endMs))}`;
          return (
            <span
              aria-hidden="true"
              className={index > 0 && segment.productKey && segments[index - 1].productKey
                && segments[index - 1].productKey !== segment.productKey ? "is-product-start" : undefined}
              data-classification={segment.classification}
              data-end-ms={segment.endMs}
              data-model={segment.model}
              data-part-no={segment.partNo}
              data-start-ms={segment.startMs}
              key={`${machineNumber}-timeline-${index}`}
              style={{
                left: `${segment.startPct}%`,
                width: `${segment.widthPct}%`,
                backgroundColor: segment.color,
              }}
              title={`${machineLabel} ${copy.timelineRecord} ${rangeLabel}${segment.model ? ` · ${segment.partNo} · ${segment.model} · ${segment.classification}` : ""}`}
            />
          );
        })}
        {tooltip ? (
          <i
            aria-hidden="true"
            className="injection-board-timeline__cursor"
            style={{ left: `${tooltip.cursorPct}%` }}
          />
        ) : null}
      </div>
      {tooltip && typeof document !== "undefined" ? createPortal(
        <div
          className="injection-board-timeline-tooltip"
          id={tooltipId}
          role="tooltip"
          style={{ left: tooltip.left, top: tooltip.top }}
        >
          <strong>{tooltip.time}</strong>
          <span>{tooltip.detail}</span>
          {tooltip.product ? <span className="injection-board-timeline-tooltip__product">{tooltip.product}</span> : null}
        </div>,
        document.body,
      ) : null}
    </>
  );
}

function MachineHistoryDialog({ machine, businessDate, language, onClose }: {
  machine: BoardMachine;
  businessDate: string;
  language: AppLanguage;
  onClose: () => void;
}) {
  const copy = boardCopy[language];
  const titleId = useId();
  const ref = useModalFocusTrap<HTMLDivElement>({ onEscape: onClose });
  const machineLabel = `${machine.machineNumber}${language === "ko" ? "호기" : "号机"}`;
  return createPortal(
    <div className="board-part-summary-backdrop" onClick={onClose}>
      <div ref={ref} className="board-part-summary injection-board-machine-history" role="dialog" aria-modal="true" aria-labelledby={titleId} tabIndex={-1} onClick={(event) => event.stopPropagation()}>
        <header>
          <div><span>{businessDate} · {getStatusLabel(machine.tone, copy)}</span><h2 id={titleId}>{machineLabel} · {language === "ko" ? "형합 이력" : "合模记录"}</h2></div>
          <button type="button" onClick={onClose}>{language === "ko" ? "닫기" : "关闭"}</button>
        </header>
        <dl>
          <div><dt>{language === "ko" ? "최근 60분 형합수" : "最近60分钟合模次数"}</dt><dd>{machine.row && machine.tone !== "stale" ? `${formatNumber(machine.row.recentShots)}${copy.shots}` : "—"}</dd></div>
          <div><dt>{language === "ko" ? "마지막 형합 관측" : "最后合模观测"}</dt><dd>{machine.row?.lastShotAt ? formatLastShotTime(machine.row.lastShotAt, businessDate) : "—"}</dd></div>
        </dl>
        <Link className="button button--ghost" to={`/mes/monitoring?date=${businessDate}&machine=${machine.machineNumber}#cycle-time-history`}>
          {language === "ko" ? "C/T 이력 열기" : "打开 C/T 历史"}
        </Link>
      </div>
    </div>, document.fullscreenElement ?? document.body,
  );
}

function MachineInspectionStatus({ inspection, state, language, transportError }: {
  inspection: ReturnType<typeof selectBoardInspection>;
  state: InjectionQualityState | undefined;
  language: AppLanguage;
  transportError: boolean;
}) {
  const availability = inspection.payload && typeof inspection.payload === 'object'
    && 'availability' in inspection.payload ? inspection.payload.availability : undefined;
  return <InjectionQualityStatus state={state} expectedScope={inspection.scope}
    language={language} transportError={transportError || availability === 'error'} />;
}

function MachineBoardCard({
  onPartSummary,
  businessDate,
  isVisitorMode,
  machine,
  language,
  inspection,
  inspectionTransportError,
  qualityState,
  elapsedRate,
}: {
  onPartSummary: (partNo: string) => void;
  businessDate: string;
  isVisitorMode: boolean;
  machine: BoardMachine;
  language: AppLanguage;
  inspection: ReturnType<typeof selectBoardInspection>;
  inspectionTransportError: boolean;
  qualityState: InjectionQualityState | undefined;
  /** Elapsed share of the business day at the latest MES time, 0-100. */
  elapsedRate: number;
}) {
  const copy = boardCopy[language];
  const row = machine.row;
  const [historyOpen, setHistoryOpen] = useState(false);
  const historyLabel = language === "ko" ? "형합·C/T 이력" : "合模与 C/T 历史";
  // Progress against the elapsed business day, the same measure as the summary's progress gap.
  const paceGap = row?.hasPlan && elapsedRate > 0 ? row.progressRate - elapsedRate : null;
  const paceText = paceGap === null ? "" : `${paceGap >= 0 ? "+" : "−"}${Math.abs(Math.round(paceGap))}%p`;

  return (
    <article className={`injection-board-card injection-board-card--${machine.tone}`} data-machine={machine.machineNumber}>
      <header className="injection-board-card__header">
        <div>
          <strong>{machine.machineNumber}{language === "ko" ? "호기" : "号机"}</strong>
          <span>{machine.tonnage === "-" ? "-" : `${machine.tonnage}T`}</span>
        </div>
        <em>{machine.tone !== "shot_issue" && machine.tone !== "production_stopped" && row?.transition?.phase === "new_running" && row.transition.confirmation_status === "pending"
            ? copy.newRunEstimate
            : getStatusLabel(machine.tone, copy)}</em>
      </header>

      <MarqueeLine
        className="injection-board-card__part"
        title={[machine.activePart, machine.activeModel, machine.activeFamily].filter(Boolean).join(" · ")}
        watch={`${machine.activePart}|${machine.activeModel}|${machine.activeFamily}|${machine.activePartNumbers.join(",")}`}
      >
        <strong>{!isVisitorMode && row?.hasPlan && machine.activePartNumbers.length
          ? machine.activePartNumbers.map((partNo, index) => <Fragment key={partNo}>
            {index > 0 ? " + " : null}
            <button type="button" className="injection-board-card__history-link injection-board-card__part-button" onClick={() => onPartSummary(partNo)} aria-haspopup="dialog" aria-label={`${partNo} · ${language === "ko" ? "C/T 요약" : "C/T 概览"}`}>{partNo}</button>
          </Fragment>)
          : machine.activePart}</strong>
        {machine.activeModel ? <span>{machine.activeModel}</span> : null}
        {machine.activeFamily ? <em>{machine.activeFamily}</em> : null}
      </MarqueeLine>

      <div className="injection-board-card__metrics">
        <div className="injection-board-card__metric injection-board-card__metric--ct">
          <div className="injection-board-card__metric-head">
            <span className="injection-board-card__metric-label" title={copy.recentCt}>
              {isVisitorMode ? copy.visitorCt : copy.currentCt}
            </span>
            {!isVisitorMode ? (
              <button type="button" className="injection-board-card__metric-link" onClick={() => setHistoryOpen(true)} aria-haspopup="dialog" title={historyLabel} aria-label={`${machine.machineNumber}${language === "ko" ? "호기" : "号机"} · ${historyLabel}`}>
                <History aria-hidden="true" size={13} strokeWidth={2.4} />
              </button>
            ) : null}
          </div>
          <strong className={isVisitorMode ? "injection-board-card__ct-range" : undefined}>
            {machine.currentCycleTimeSec === null
              ? "—"
              : isVisitorMode
                ? `${(machine.currentCycleTimeSec * VISITOR_CYCLE_TIME_MIN_MULTIPLIER).toFixed(1)}–${(machine.currentCycleTimeSec * VISITOR_CYCLE_TIME_MAX_MULTIPLIER).toFixed(1)}s`
                : `${machine.currentCycleTimeSec.toFixed(1)}s`}
          </strong>
        </div>
        <div className="injection-board-card__metric">
          <div className="injection-board-card__metric-head">
            <span className="injection-board-card__metric-label">{copy.progress}</span>
            {paceGap !== null ? (
              <i className="injection-board-card__pace" title={copy.paceTitle} aria-label={`${copy.paceTitle} ${paceText}`}>{paceText}</i>
            ) : null}
          </div>
          <strong>{row?.hasPlan ? `${row.progressRate.toFixed(1)}%` : row?.shotCount ? `${formatNumber(row.shotCount)}${copy.shots}` : "-"}</strong>
          <small>
            {row?.hasPlan
              ? <b>{formatNumber(row.estimatedQty)} / {formatNumber(row.plannedQty)}</b>
              : <span>{copy.unplanned}</span>}

          </small>
        </div>
      </div>

      <ProductionTimeline
        businessDate={businessDate}
        className="injection-board-card__track injection-board-card__timeline"
        language={language}
        machineNumber={machine.machineNumber}
        nowPct={elapsedRate}
        segments={machine.timelineSegments}
        showGaps={Boolean(row?.hasPlan || (row?.shotCount ?? 0) >= TIMELINE_GAP_MIN_SHOTS)}
      />
      {historyOpen && !isVisitorMode ? <MachineHistoryDialog machine={machine} businessDate={businessDate} language={language} onClose={() => setHistoryOpen(false)} /> : null}
      <footer className="injection-board-card__footer-with-quality">
        <MachineInspectionStatus inspection={inspection} state={qualityState} language={language}
          transportError={inspectionTransportError} />
      </footer>
    </article>
  );
}

function useReloadOnNewBuild() {
  useEffect(() => {
    let active = true;
    let loadedCommit: string | null = null;

    async function checkBuild() {
      try {
        const response = await fetch(`${import.meta.env.BASE_URL}build-info.json?t=${Date.now()}`, {
          cache: "no-store",
        });
        if (!response.ok) return;
        const build = await response.json() as { commit?: string };
        const commit = String(build.commit ?? "").trim();
        if (!active || !commit || commit === "local") return;
        if (loadedCommit && loadedCommit !== commit) {
          await reloadAfterAuthRefreshSettles();
          return;
        }
        loadedCommit = commit;
      } catch {
        // A transient network failure should not interrupt the operations board.
      }
    }

    void checkBuild();
    const timer = window.setInterval(checkBuild, BOARD_REFRESH_INTERVAL_MS);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, []);
}

type PreviousDaySummaryProps = {
  businessDate: string;
  language: AppLanguage;
  summary: RealtimeProgressSummary;
  timelines: Record<string, BoardTimelineSegment[]>;
  isLoading: boolean;
  isError: boolean;
  onClose: () => void;
};

function PreviousDaySummary({
  businessDate,
  language,
  summary,
  timelines,
  isLoading,
  isError,
  onClose,
}: PreviousDaySummaryProps) {
  const copy = boardCopy[language];
  const rowsByMachine = new Map<number, RealtimeProgressRow>();
  summary.rows.forEach((row) => {
    const machineNumber = getMachineNumber(row.label) || Number(row.key);
    if (Number.isFinite(machineNumber)) rowsByMachine.set(machineNumber, row);
  });
  const machineRows = Array.from({ length: MACHINE_COUNT }, (_, index) => ({
    machineNumber: index + 1,
    row: rowsByMachine.get(index + 1),
  }));
  const plannedMachines = machineRows.filter(({ row }) => row?.hasPlan).length;
  const plannedOperatedMachines = machineRows.filter(({ row }) => row?.hasPlan && Number(row.shotCount) > 0).length;
  const operatedMachines = machineRows.filter(({ row }) => Number(row?.shotCount ?? 0) > 0).length;
  const outsidePlanMachines = machineRows.filter(({ row }) => !row?.hasPlan && Number(row?.shotCount ?? 0) > 0);
  const outsidePlanShots = Math.round(outsidePlanMachines.reduce((total, { row }) => total + Number(row?.shotCount ?? 0), 0));
  const completionRate = summary.plannedQty > 0 ? (summary.estimatedQty / summary.plannedQty) * 100 : 0;

  return (
    <div
      aria-label={copy.previousSummaryTitle}
      className="injection-board-history"
      onClick={onClose}
      role="button"
      tabIndex={0}
    >
      <section aria-modal="true" className="injection-board-history__panel" role="dialog">
        <header className="injection-board-history__header">
          <div>
            <History aria-hidden="true" />
            <span>{copy.previousSummaryTitle}</span>
            <strong>{businessDate}</strong>
          </div>
          <p>{copy.previousSummaryHint}</p>
        </header>

        {isLoading ? <div className="injection-board-history__state">{copy.previousLoading}</div> : null}
        {isError ? <div className="injection-board-history__state injection-board-history__state--error">{copy.previousError}</div> : null}

        {!isLoading && !isError ? (
          <>
            <div className="injection-board-history__kpis">
              <article className="injection-board-history__kpi injection-board-history__kpi--rate">
                <span>{copy.previousPlanResult}</span>
                <strong>{completionRate.toFixed(1)}%</strong>
                <small>{copy.plannedMachinesLabel} {plannedMachines}{copy.machines}</small>
              </article>
              <article className="injection-board-history__kpi injection-board-history__kpi--output">
                <span>{copy.previousTotalOutput}</span>
                <strong>{formatNumber(summary.estimatedQty)}{copy.pieces}</strong>
                <small>{copy.plan} {formatNumber(summary.plannedQty)}{copy.pieces} · {copy.plannedOutputOnly}</small>
              </article>
              <article className="injection-board-history__kpi injection-board-history__kpi--machines">
                <span>{copy.operatedEquipment}</span>
                <strong>{operatedMachines} / {MACHINE_COUNT}{copy.machines}</strong>
                <small>{copy.plannedMachinesLabel} {plannedOperatedMachines}{copy.machines} · {copy.outsidePlanResult} {outsidePlanMachines.length}{copy.machines}</small>
              </article>
              <article className="injection-board-history__kpi injection-board-history__kpi--outside">
                <span>{copy.outsidePlanResult}</span>
                <strong>{formatNumber(outsidePlanShots)}{copy.shots} / {outsidePlanMachines.length}{copy.machines}</strong>
                <small>{outsidePlanMachines.map(({ machineNumber }) => `${machineNumber}${language === "ko" ? "호기" : "号机"}`).join(", ") || copy.noIssue}</small>
              </article>
            </div>

            <div className="injection-board-history__section-title">{copy.machineSummary}</div>
            <div className="injection-board-history__machines">
              {machineRows.map(({ machineNumber, row }) => {
                const hasOutput = Number(row?.shotCount ?? 0) > 0;
                const products = getHistoryProducts(row, copy.noPart, copy.noPlan);
                const productionMet = Boolean(
                  row?.hasPlan && Number(row.estimatedQty) >= Number(row.plannedQty),
                );
                const resultTone = row?.hasPlan
                  ? row.progressRate >= 99.9 ? "complete" : "shortfall"
                  : hasOutput ? "outside" : "idle";
                const resultLabel = row?.hasPlan
                  ? row.progressRate >= 99.9 ? copy.completed : copy.shortfall
                  : hasOutput ? copy.outsidePlanResult : copy.noProduction;
                return (
                  <article
                    className={`injection-board-history-card injection-board-history-card--${resultTone}`}
                    data-machine={machineNumber}
                    key={machineNumber}
                  >
                    <header>
                      <strong>{machineNumber}{language === "ko" ? "호기" : "号机"}</strong>
                      <em>{resultLabel}</em>
                    </header>
                    <HistoryProductTicker
                      classificationLabel={copy.classification}
                      modelLabel={copy.model}
                      partNoLabel={copy.partNo}
                      products={products}
                    />
                    <ProductionTimeline
                      businessDate={businessDate}
                      className="injection-board-history-card__timeline"
                      language={language}
                      machineNumber={machineNumber}
                      segments={timelines[String(machineNumber)] ?? []}
                    />
                    <div className="injection-board-history-card__metrics">
                      <div className="injection-board-history-card__completion">
                        <span>{copy.completion}</span>
                        <strong>{row?.hasPlan ? `${row.progressRate.toFixed(1)}%` : "-"}</strong>
                      </div>
                      <div className="injection-board-history-card__shots">
                        <span>{copy.actualShots}</span>
                        <strong>{hasOutput ? `${formatNumber(row?.shotCount ?? 0)}${copy.shots}` : `0${copy.shots}`}</strong>
                      </div>
                      <div className="injection-board-history-card__production">
                        <span>{copy.productionQuantity}</span>
                        <strong>
                          {row?.hasPlan
                            ? <><b className={`injection-board-history-card__production-actual injection-board-history-card__production-actual--${productionMet ? "met" : "shortfall"}`}>{formatNumber(row.estimatedQty)}</b>{` / ${formatNumber(row.plannedQty)}`}</>
                            : hasOutput ? copy.quantityPending : copy.noPlan}
                        </strong>
                      </div>
                    </div>
                  </article>
                );
              })}
            </div>
          </>
        ) : null}
      </section>
    </div>
  );
}

export function InjectionBoardPage() {
  const queryClient = useQueryClient();
  const [searchParams] = useSearchParams();
  // The wall display has one passive default. Existing desktop history tools
  // remain directly addressable without introducing controls on the kiosk.
  const isDetailView = searchParams.get("view") === "details";
  const [summaryPartNo, setSummaryPartNo] = useState<string | null>(null);
  const [language, setLanguage] = useStoredLanguage();
  const [isFullscreen, setIsFullscreen] = useState(Boolean(document.fullscreenElement));
  const [isVisitorMode, setIsVisitorMode] = useState(false);
  const [isMobileHeaderCompact, setIsMobileHeaderCompact] = useState(false);
  const requestedBusinessDate = useShanghaiBusinessDate();
  const copy = boardCopy[language];
  useReloadOnNewBuild();
  const planQuery = useQuery({
    queryKey: ["production-plan-summary", requestedBusinessDate, "injection-board"],
    queryFn: () => getProductionPlanSummary(requestedBusinessDate),
    refetchInterval: BOARD_REFRESH_INTERVAL_MS,
    placeholderData: (previousData) => previousData,
  });
  const statusQuery = useQuery({
    queryKey: ["production-status", requestedBusinessDate, "injection-board"],
    queryFn: () => getProductionStatus(requestedBusinessDate, { skipAuth: true }),
    refetchInterval: BOARD_REFRESH_INTERVAL_MS,
    placeholderData: (previousData) => previousData,
  });
  const mesQuery = useQuery({
    queryKey: ["mes", "injection-board-matrix", requestedBusinessDate],
    queryFn: () => getInjectionBoardMatrix(),
    refetchInterval: BOARD_REFRESH_INTERVAL_MS,
    placeholderData: (previousData) => previousData,
  });
  const currentBoardSnapshot = useMemo(() => {
    if (
      !planQuery.data
      || !statusQuery.data
      || !mesQuery.data
      || planQuery.isPlaceholderData
      || statusQuery.isPlaceholderData
      || mesQuery.isPlaceholderData
      || !isMesDataReadyForBusinessDate(getLatestMesTime(mesQuery.data), requestedBusinessDate)
    ) return undefined;
    return {
      businessDate: requestedBusinessDate,
      planData: planQuery.data,
      statusData: statusQuery.data,
      mesData: mesQuery.data,
      refreshedAt: Math.max(planQuery.dataUpdatedAt, statusQuery.dataUpdatedAt, mesQuery.dataUpdatedAt),
    };
  }, [
    mesQuery.data,
    mesQuery.dataUpdatedAt,
    mesQuery.isPlaceholderData,
    planQuery.data,
    planQuery.dataUpdatedAt,
    planQuery.isPlaceholderData,
    requestedBusinessDate,
    statusQuery.data,
    statusQuery.dataUpdatedAt,
    statusQuery.isPlaceholderData,
  ]);
  const visibleBoardSnapshot = useRetainedValue(currentBoardSnapshot);
  const businessDate = visibleBoardSnapshot?.businessDate ?? requestedBusinessDate;
  const planData = visibleBoardSnapshot?.planData;
  const statusData = visibleBoardSnapshot?.statusData;
  const mesData = visibleBoardSnapshot?.mesData;
  const refreshedAt = visibleBoardSnapshot?.refreshedAt ?? 0;
  const previousBusinessDate = addIsoDateDays(businessDate, -1);
  const [isPreviousSummaryOpen, setIsPreviousSummaryOpen] = useState(false);
  const [cachedPreviousSnapshot, setCachedPreviousSnapshot] = useState<PreviousBoardSnapshot | null>(
    () => readPreviousSummaryCache(previousBusinessDate),
  );
  const previousPlanQuery = useQuery({
    queryKey: ["production-plan-summary", previousBusinessDate, "injection-board-history"],
    queryFn: () => getProductionPlanSummary(previousBusinessDate),
    enabled: isDetailView || isPreviousSummaryOpen,
    retry: 1,
    staleTime: 30 * 60_000,
    refetchOnWindowFocus: false,
  });
  const previousStatusQuery = useQuery({
    queryKey: ["production-status", previousBusinessDate, "injection-board-history"],
    queryFn: () => getProductionStatus(previousBusinessDate, { skipAuth: true }),
    enabled: isDetailView || isPreviousSummaryOpen,
    retry: 1,
    staleTime: 30 * 60_000,
    refetchOnWindowFocus: false,
  });
  const previousMesQuery = useQuery({
    queryKey: ["mes", "injection-board-history", previousBusinessDate],
    queryFn: () => getInjectionBoardMatrix(previousBusinessDate),
    enabled: isDetailView || isPreviousSummaryOpen,
    retry: 1,
    staleTime: 30 * 60_000,
    refetchOnWindowFocus: false,
  });
  const summary = useMemo(
    () => buildRealtimeProgressSummary(planData, mesData, statusData, businessDate),
    [businessDate, mesData, planData, statusData],
  );
  const previousSummary = useMemo(
    () => buildRealtimeProgressSummary(
      previousPlanQuery.data,
      previousMesQuery.data,
      previousStatusQuery.data,
      previousBusinessDate,
    ),
    [previousBusinessDate, previousMesQuery.data, previousPlanQuery.data, previousStatusQuery.data],
  );
  const previousTimelines = useMemo(
    () => buildBoardTimelines(previousBusinessDate, previousMesQuery.data, previousSummary),
    [previousBusinessDate, previousMesQuery.data, previousSummary],
  );
  const previousQueriesReady = previousPlanQuery.isSuccess && previousMesQuery.isSuccess && previousStatusQuery.isSuccess;
  const visiblePreviousSnapshot = previousQueriesReady
    ? { summary: previousSummary, timelines: previousTimelines }
    : cachedPreviousSnapshot ?? { summary: previousSummary, timelines: previousTimelines };
  const previousSummaryIsLoading = !cachedPreviousSnapshot && !previousQueriesReady
    && (previousPlanQuery.isPending || previousPlanQuery.isFetching || previousMesQuery.isPending || previousMesQuery.isFetching
      || previousStatusQuery.isPending || previousStatusQuery.isFetching);
  const previousSummaryIsError = !cachedPreviousSnapshot && !previousQueriesReady && !previousSummaryIsLoading
    && (previousPlanQuery.isError || previousMesQuery.isError || previousStatusQuery.isError);
  const latestMesTime = getLatestMesTime(mesData);
  const isStale = Boolean(latestMesTime && Date.now() - latestMesTime.getTime() > STALE_DATA_THRESHOLD_MS);
  const businessStart = new Date(`${businessDate}T08:00:00+08:00`);
  const businessEnd = new Date(businessStart.getTime() + 24 * 60 * 60 * 1000);
  const elapsedRate = latestMesTime
    ? Math.max(0, Math.min(100, ((latestMesTime.getTime() - businessStart.getTime()) / (businessEnd.getTime() - businessStart.getTime())) * 100))
    : 0;
  const machines = useMemo(
    () => buildBoardMachines(businessDate, summary, mesData, elapsedRate, isStale, copy.noPart, copy.noPlan),
    [businessDate, copy.noPart, copy.noPlan, elapsedRate, isStale, mesData, summary],
  );
  const inspections = useMemo(() => Object.fromEntries(machines.map(machine => [machine.machineNumber,
    selectBoardInspection({ businessDate, requestedBusinessDate,
      machineNumber: machine.machineNumber, currentPlanId: machine.row?.transition?.current_plan_id,
      planDate: planData?.plan_date, planRecords: planData?.injection.records ?? [],
      machinePlanIds: (planData?.injection.records ?? [])
        .filter(record => getMachineNumber(record.machine_name) === machine.machineNumber).map(record => record.id),
      statusMachines: statusData?.injection ?? [] })])),
    [businessDate, requestedBusinessDate, machines, planData, statusData]);
  // Keep generation high-water marks while machines move between status groups.
  // The reducer still clears data when its business date or production-plan scope changes.
  const [qualityStates, setQualityStates] = useState<Record<number, InjectionQualityState>>({});
  useEffect(() => {
    setQualityStates(previous => Object.fromEntries(Object.entries(inspections).map(([number, inspection]) => {
      const payload = inspection.payload;
      const unavailable = payload && typeof payload === 'object' && 'availability' in payload
        && payload.availability === 'unavailable';
      return [number, reduceInjectionQuality(previous[Number(number)] ?? null, unavailable ? null : payload, inspection.scope)];
    })));
  }, [inspections]);
  const visiblePartKey = JSON.stringify([...new Set(machines.flatMap(machine => machine.activePartNumbers))].sort());
  useEffect(() => {
    if (!isDetailView) return;
    let cancelled = false;
    const warm = () => prefetchBoardParts(JSON.parse(visiblePartKey) as string[],
      part => queryClient.prefetchQuery(boardPartQueryOptions(part, businessDate)), () => cancelled);
    void warm();
    const timer = window.setInterval(() => { if (!document.hidden) void warm(); }, BOARD_PART_STALE_MS);
    return () => { cancelled = true; window.clearInterval(timer); };
  }, [businessDate, isDetailView, queryClient, visiblePartKey]);
  const { plannedRunningCount, unplannedRunningCount, totalRunningCount, idleMachineCount, staleMachineCount } = summarizeBoardAvailability(machines);
  const staleMachineLabels = machines.filter((machine) => machine.tone === "stale")
    .map((machine) => `${machine.machineNumber}${language === "ko" ? "호기" : "号机"}`).join(", ");
  const statusCheckCount = machines.filter((machine) => machine.tone === "stopped" || machine.tone === "production_stopped" || machine.tone === "shot_issue").length;
  const warningCount = machines.filter((machine) => machine.tone === "warning" || machine.tone === "transition_review").length;
  const plannedMachineCount = machines.filter((machine) => machine.row?.hasPlan).length;
  const statusCheckMachineLabels = machines
    .filter((machine) => machine.tone === "stopped" || machine.tone === "production_stopped" || machine.tone === "shot_issue")
    .map((machine) => `${machine.machineNumber}${language === "ko" ? "호기" : "号机"}`)
    .join(", ");
  const unplannedMachineLabels = machines
    .filter((machine) => machine.tone === "unplanned")
    .map((machine) => `${machine.machineNumber}${language === "ko" ? "호기" : "号机"}`)
    .join(", ");
  const completionRate = summary.plannedQty > 0 ? (summary.estimatedQty / summary.plannedQty) * 100 : 0;
  const isLoading = planQuery.isPending || statusQuery.isPending || mesQuery.isPending;
  const isRefreshing = planQuery.isFetching || statusQuery.isFetching || mesQuery.isFetching;
  const isError = planQuery.isError || statusQuery.isError || mesQuery.isError;
  const isWaitingForNewDay = Boolean(mesQuery.data
    && !isMesDataReadyForBusinessDate(getLatestMesTime(mesQuery.data), requestedBusinessDate));
  const showBlockingLoading = !visibleBoardSnapshot && (isLoading || isWaitingForNewDay);

  useEffect(() => {
    const handleFullscreenChange = () => setIsFullscreen(Boolean(document.fullscreenElement));
    document.addEventListener("fullscreenchange", handleFullscreenChange);
    return () => document.removeEventListener("fullscreenchange", handleFullscreenChange);
  }, []);

  useEffect(() => {
    const syncMobileHeader = () => {
      const shouldCompact = window.innerWidth <= 760 && window.scrollY > 56;
      setIsMobileHeaderCompact((current) => current === shouldCompact ? current : shouldCompact);
    };
    syncMobileHeader();
    window.addEventListener("scroll", syncMobileHeader, { passive: true });
    window.addEventListener("resize", syncMobileHeader);
    return () => {
      window.removeEventListener("scroll", syncMobileHeader);
      window.removeEventListener("resize", syncMobileHeader);
    };
  }, []);

  useEffect(() => {
    prunePreviousSummaryCaches(businessDate);
    setCachedPreviousSnapshot(readPreviousSummaryCache(previousBusinessDate));
    const expiresAt = getPreviousSummaryCacheExpiry(businessDate);
    const timer = window.setTimeout(() => {
      window.localStorage.removeItem(getPreviousSummaryCacheKey(previousBusinessDate));
      setCachedPreviousSnapshot(null);
    }, Math.max(0, expiresAt - Date.now()));
    return () => window.clearTimeout(timer);
  }, [businessDate, previousBusinessDate]);

  useEffect(() => {
    if (!previousQueriesReady) return;
    const snapshot = { summary: previousSummary, timelines: previousTimelines };
    writePreviousSummaryCache(previousBusinessDate, businessDate, snapshot);
    setCachedPreviousSnapshot(snapshot);
  }, [businessDate, previousBusinessDate, previousQueriesReady, previousSummary, previousTimelines]);

  useEffect(() => {
    if (!isPreviousSummaryOpen) return undefined;
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape" || event.key === "Enter" || event.key === " ") {
        setIsPreviousSummaryOpen(false);
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [isPreviousSummaryOpen]);

  function changeLanguage(nextLanguage: AppLanguage) {
    setLanguage(nextLanguage);
    setStoredLanguage(nextLanguage);
  }

  function openPreviousSummary() {
    setIsPreviousSummaryOpen(true);
    if (previousPlanQuery.isError) void previousPlanQuery.refetch();
    if (previousStatusQuery.isError) void previousStatusQuery.refetch();
    if (previousMesQuery.isError) void previousMesQuery.refetch();
  }

  async function toggleFullscreen() {
    if (document.fullscreenElement) {
      await document.exitFullscreen();
    } else {
      await document.documentElement.requestFullscreen();
    }
  }

  function refreshBoard() {
    void planQuery.refetch();
    void statusQuery.refetch();
    void mesQuery.refetch();
  }

  const boardHeader = (
      <header className={`injection-board__topbar${isMobileHeaderCompact ? " is-compact" : ""}`}>
        <div className="injection-board__title">
          {isDetailView ? <button
            aria-label={isVisitorMode ? copy.disableVisitorMode : copy.enableVisitorMode}
            aria-pressed={isVisitorMode}
            className="injection-board__mode-toggle"
            onClick={() => setIsVisitorMode((current) => !current)}
            title={isVisitorMode ? copy.disableVisitorMode : copy.enableVisitorMode}
            type="button"
          >
            <img alt="" aria-hidden="true" className="injection-board__logo" src="/logo-transparent.png" />
          </button> : <div className="injection-board__mode-toggle"><img alt="" aria-hidden="true" className="injection-board__logo" src="/logo-transparent.png" /></div>}
          <div className="injection-board__heading">
            <span className="injection-board__eyebrow">INJECTION LIVE BOARD</span>
            <h1>{copy.title}</h1>
            <p>{copy.subtitle}</p>
          </div>
        </div>
        <div className="injection-board__meta">
          <div><span>{copy.productionDate}</span><strong>{businessDate}</strong></div>
          <div><span>{copy.dataTime}</span><strong>{formatTime(latestMesTime)}</strong></div>
          <div title={copy.autoRefresh}>
            <span>
              {copy.refreshed}
              <i aria-label={copy.autoRefresh} className="injection-board__live-dot" role="img" />
            </span>
            <strong>{refreshedAt ? formatTime(new Date(refreshedAt)) : "-"}</strong>
          </div>
          {!isDetailView || !isVisitorMode ? <MesProductionReadStatusPanel businessDate={requestedBusinessDate} language={language} variant="board" /> : null}
          <button
            className="injection-board__history-button"
            onClick={openPreviousSummary}
            type="button"
          >
            <History aria-hidden="true" />
            {copy.previousSummary}
          </button>
          <div className="injection-board__language" aria-label="Language">
            <button aria-pressed={language === "ko"} className={language === "ko" ? "is-active" : ""} onClick={() => changeLanguage("ko")} type="button">한국어</button>
            <button aria-pressed={language === "zh"} className={language === "zh" ? "is-active" : ""} onClick={() => changeLanguage("zh")} type="button">中文</button>
          </div>
          <button
            aria-label={copy.refresh}
            aria-busy={isRefreshing}
            className="injection-board__action"
            onClick={refreshBoard}
            title={copy.refresh}
            type="button"
          >
            <RefreshCw aria-hidden="true" className={isRefreshing ? "is-spinning" : ""} />
          </button>
          <button
            aria-label={isFullscreen ? copy.exitFullscreen : copy.fullscreen}
            className="injection-board__action"
            onClick={toggleFullscreen}
            title={isFullscreen ? copy.exitFullscreen : copy.fullscreen}
            type="button"
          >
            {isFullscreen ? <Minimize2 aria-hidden="true" /> : <Maximize2 aria-hidden="true" />}
          </button>
        </div>
      </header>
  );
  const previousSummaryDialog = (isPreviousSummaryOpen ? (
        <PreviousDaySummary
          businessDate={previousBusinessDate}
          isError={previousSummaryIsError}
          isLoading={previousSummaryIsLoading}
          language={language}
          onClose={() => setIsPreviousSummaryOpen(false)}
          summary={visiblePreviousSnapshot.summary}
          timelines={visiblePreviousSnapshot.timelines}
        />
      ) : null);

  if (!isDetailView) {
    return <><InjectionKioskBoard
      header={boardHeader}
      summary={summary}
      elapsedRate={elapsedRate}
      renderInspection={machine => <MachineInspectionStatus inspection={inspections[machine.machineNumber]}
        state={qualityStates[machine.machineNumber]}
        language={language} transportError={statusQuery.isError || planQuery.isError} />}
      renderTimeline={machine => <ProductionTimeline
        businessDate={businessDate}
        className="injection-board-card__track injection-board-card__timeline"
        language={language}
        machineNumber={machine.machineNumber}
        nowPct={elapsedRate}
        segments={machines.find(item => item.machineNumber === machine.machineNumber)?.timelineSegments ?? []}
        showGaps={Boolean(machine.row?.hasPlan || (machine.row?.shotCount ?? 0) >= TIMELINE_GAP_MIN_SHOTS)}
      />}
      machines={machines}
      businessDate={businessDate}
      latestMesTime={latestMesTime}
      refreshedAt={refreshedAt}
      language={language}
      isLoading={showBlockingLoading}
      error={isError || isWaitingForNewDay}
    />{previousSummaryDialog}</>;
  }

  return (
    <main className={`injection-board${isVisitorMode ? " injection-board--visitor" : ""}${staleMachineCount > 0 || isError ? " injection-board--with-notices" : ""}`}>
      {boardHeader}

      {staleMachineCount > 0 || isError ? (
        <div className="injection-board__notices">
          {staleMachineCount > 0 ? <div className="injection-board__stale-banner">{copy.staleBanner} {staleMachineLabels} ({staleMachineCount}{copy.machines})</div> : null}
          {isError ? <div className="injection-board__error" role="alert">{copy.error}</div> : null}
        </div>
      ) : null}

      <section className="injection-board__grid" aria-busy={isLoading}>
        <article className="injection-board-summary injection-board-summary--overview">
          <header>
            <div><strong>{copy.overview}</strong></div>
            <em>{copy.totalMachines} {MACHINE_COUNT}{copy.machines}</em>
          </header>
          <div className="injection-board-summary__hero">
            <strong>{totalRunningCount} / {MACHINE_COUNT}</strong><span>{copy.running}</span>
          </div>
          <div className="injection-board-summary__metrics">
            <span>{copy.plannedEquipment}<strong>{plannedRunningCount} / {plannedMachineCount}{copy.machines}</strong></span>
            <span>{copy.unplannedRunning}<strong>{unplannedRunningCount}{copy.machines}</strong></span>
            <span>{copy.idle}<strong>{idleMachineCount}{copy.machines}</strong></span>
          </div>
          <footer><span>{copy.statusCheckMachines}</span><strong>{statusCheckMachineLabels || copy.noIssue}</strong></footer>
        </article>

        <article className="injection-board-summary injection-board-summary--plan">
          <header>
            <div><strong>{copy.planProgress}</strong></div>
            <em>{copy.timeProgress} {elapsedRate.toFixed(1)}%</em>
          </header>
          <div className="injection-board-summary__hero">
            <strong>{completionRate.toFixed(1)}%</strong><span>{copy.completion}</span>
          </div>
          <div className="injection-board-summary__metrics">
            <span>{copy.totalActual}<strong>{formatNumber(summary.estimatedQty)}</strong></span>
            <span>{copy.totalPlan}<strong>{formatNumber(summary.plannedQty)}</strong></span>
            <span>{copy.timeProgress}<strong>{elapsedRate.toFixed(1)}%</strong></span>
          </div>
          <footer>
            <span>{copy.progressGap}</span>
            <strong>{completionRate - elapsedRate >= 0 ? "+" : ""}{(completionRate - elapsedRate).toFixed(1)}%p</strong>
          </footer>
        </article>

        <article className={`injection-board-summary injection-board-summary--alerts${statusCheckCount + warningCount + unplannedRunningCount === 0 ? " injection-board-summary--clear" : ""}`}>
          <header>
            <div><strong>{copy.actionRequired}</strong></div>
          </header>
          <div className="injection-board-summary__hero">
            <strong>{statusCheckCount + warningCount + unplannedRunningCount}{copy.machines}</strong><span>{copy.managementRequired}</span>
          </div>
          <div className="injection-board-summary__metrics">
            <span>{copy.statusChecks}<strong>{statusCheckCount}{copy.machines}</strong></span>
            <span>{copy.rateWarnings}<strong>{warningCount}{copy.machines}</strong></span>
            <span>{copy.unplanned}<strong>{unplannedRunningCount}{copy.machines}</strong></span>
          </div>
          <footer>
            <span>{copy.unplannedRunning}</span>
            <strong>{unplannedMachineLabels || copy.noIssue}</strong>
          </footer>
        </article>

        {machines.map((machine) => (
          <MachineBoardCard
            elapsedRate={elapsedRate}
            onPartSummary={setSummaryPartNo}
            businessDate={businessDate}
            isVisitorMode={isVisitorMode}
            key={machine.machineNumber}
            language={language}
            machine={machine}
            inspection={inspections[machine.machineNumber]}
            inspectionTransportError={statusQuery.isError || planQuery.isError}
            qualityState={qualityStates[machine.machineNumber]}
          />
        ))}
      </section>

      {summaryPartNo && !isVisitorMode ? <BoardPartSummaryModal
        key={summaryPartNo}
        partNo={summaryPartNo}
        businessDate={businessDate}
        language={language}
        onClose={() => setSummaryPartNo(null)}
        machines={machines.filter((machine) => machine.activePartNumbers.includes(summaryPartNo)).map((machine) => ({ machineNumber: machine.machineNumber, model: machine.activeModel, cycleTime: machine.currentCycleTimeSec, stale: machine.tone === "stale" }))}
      /> : null}
      {showBlockingLoading ? <div className="injection-board__loading">{isWaitingForNewDay ? copy.newDayLoading : copy.loading}</div> : null}
      {previousSummaryDialog}
    </main>
  );
}
