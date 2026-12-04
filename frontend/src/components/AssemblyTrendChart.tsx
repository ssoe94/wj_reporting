import { useId, useMemo, useState } from 'react';
import { AreaChart, Area, BarChart, Bar, CartesianGrid, XAxis, YAxis, Tooltip, ResponsiveContainer, ReferenceLine } from 'recharts';
import type { TooltipProps } from 'recharts';
import { ChartNoAxesCombined, Info } from 'lucide-react';
import { useLang } from '../i18n';
import { useAssemblyDailyPerformance } from '../hooks/useAssemblyDailyPerformance';
import {
  assemblyAchievementDomain, assemblyRecordedTrendDays, assemblyTrendValue,
  type AssemblyDailyPoint, type AssemblyTrendMetric,
} from '../domains/assembly/record-trend';
import '../styles/assembly-trend-chart.css';

interface Props {
  selectedDate: string | null;
  onSelectDate: (date: string) => void;
  globalSearch?: boolean;
}

const axis = { fontSize: 12, fill: 'var(--wj-muted)' };
const shortDate = (date: string) => date.slice(5).replace('-', '.');

function DateTarget({ cx, cy, payload, onSelect, zh, single, globalSearch }: {
  cx?: number; cy?: number; payload?: AssemblyDailyPoint; onSelect: (date: string) => void; zh: boolean; single: boolean; globalSearch: boolean;
}) {
  if (cx == null || cy == null || !payload?.count) return <g />;
  return <g className="assembly-daily-date-target" role="button" tabIndex={0}
    aria-label={`${payload.date} ${globalSearch ? (zh ? '更改趋势基准日期' : '추이 기준일 변경') : (zh ? '查看记录' : '기록 조회')}`}
    onClick={event => { event.stopPropagation(); onSelect(payload.date); }}
    onKeyDown={event => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); onSelect(payload.date); } }}>
    <rect x={cx - 10} y={cy - 12} width={20} height={24} fill="transparent" />
    <rect className={`assembly-daily-date-marker${single ? ' assembly-daily-date-marker--single' : ''}`} x={cx - 3.5} y={cy - 3.5} width={7} height={7} rx={1.5}
      transform={`rotate(45 ${cx} ${cy})`} fill="currentColor" stroke="var(--wj-surface-solid)" strokeWidth={1.5} />
  </g>;
}

function ActiveMarker({ cx, cy }: { cx?: number; cy?: number }) {
  if (cx == null || cy == null) return <g />;
  return <rect x={cx - 4} y={cy - 4} width={8} height={8} rx={1.5}
    transform={`rotate(45 ${cx} ${cy})`} fill="currentColor" stroke="var(--wj-surface-solid)" strokeWidth={2} pointerEvents="none" />;
}

function TrendTooltip({ active, payload, zh, globalSearch }: TooltipProps<number, string> & { zh: boolean; globalSearch: boolean }) {
  if (!active || !payload?.length) return null;
  const point = payload[0].payload as AssemblyDailyPoint;
  return <div className="assembly-daily-tooltip"><strong>{point.date}</strong>
    <span>{zh ? '计划 / 实际' : '계획 / 실적'}<b>{assemblyTrendValue(point.plan_qty)} / {assemblyTrendValue(point.actual_qty)}</b></span>
    <span>{zh ? '达成率' : '달성률'}<b>{assemblyTrendValue(point.achievement_rate, 1, '%')}</b></span>
    <span>{zh ? '未达数量' : '미달수량'}<b>{assemblyTrendValue(point.shortfall)}</b></span>
    <span>UPH<b>{assemblyTrendValue(point.uph, 1)}</b></span>
    <span>{zh ? '不良率' : '불량률'}<b>{assemblyTrendValue(point.defect_rate, 2, '%')}</b></span>
    <small>{globalSearch ? (zh ? '选择日期 → 更改趋势基准日期' : '날짜 선택 → 추이 기준일 변경') : (zh ? '点击日期查看下方记录' : '날짜를 클릭하면 아래 기록을 조회합니다')}</small>
  </div>;
}

export default function AssemblyTrendChart({ selectedDate, onSelectDate, globalSearch = false }: Props) {
  const { lang } = useLang();
  const zh = lang === 'zh';
  const [days, setDays] = useState<14 | 30>(30);
  const [metric, setMetric] = useState<AssemblyTrendMetric>('achievement_rate');
  const { data, isPending, isFetching, isError, refetch } = useAssemblyDailyPerformance(selectedDate, days);
  const points = useMemo(() => assemblyRecordedTrendDays(data?.results ?? []), [data]);
  const achievementDomain = useMemo(() => assemblyAchievementDomain(points), [points]);
  const hasMetricValues = metric === 'volume' || points.some(point => point[metric] !== null && Number.isFinite(point[metric]));
  const gradientId = `assembly-daily-${useId().replace(/:/g, '')}`;
  const helpId = `${gradientId}-help`;
  const color = metric === 'defect_rate' ? 'var(--wj-danger)' : 'var(--wj-accent-strong)';
  const metrics: [AssemblyTrendMetric, string][] = [
    ['achievement_rate', zh ? '达成率' : '달성률'], ['volume', zh ? '计划·实际' : '계획·실적'],
    ['uph', 'UPH'], ['defect_rate', zh ? '不良率' : '불량률'],
  ];
  const selectBar = (point: { date?: string; count?: number }) => {
    if (point.date && point.count) onSelectDate(point.date);
  };
  const selectChart = (state?: { activeLabel?: string | number }) => {
    const point = points.find(item => item.date === state?.activeLabel);
    if (point) onSelectDate(point.date);
  };
  const common = [
    <CartesianGrid key="grid" vertical={false} stroke="var(--wj-border)" strokeDasharray="2 5" />,
    <XAxis key="x" dataKey="date" tick={axis} tickFormatter={shortDate} minTickGap={34} axisLine={false} tickLine={false} height={24} />,
    <Tooltip key="tooltip" content={<TrendTooltip zh={zh} globalSearch={globalSearch} />} cursor={{ stroke: 'var(--wj-muted)', strokeDasharray: '3 4' }} />,
  ];
  const summary = !isError ? data?.summary : undefined;
  const periodLabel = data && !isError ? `${data.start_date} — ${data.end_date}` : '';
  const dateHint = globalSearch
    ? (zh ? '选择日期 → 更改趋势基准日期' : '날짜 선택 → 추이 기준일 변경')
    : (zh ? '点击日期 → 查询当日记录' : '날짜 클릭 → 해당일 기록 조회');
  const helpText = zh
    ? `仅连接有记录的日期。${globalSearch ? '选择日期只更改趋势基准日期，保留跨日期搜索。' : '点击日期查看当日记录。'}UPH 为运行时间加权值。`
    : `기록이 있는 날짜만 연결합니다. ${globalSearch ? '날짜를 선택하면 추이 기준일만 바뀌며 전체 기간 검색은 유지됩니다.' : '날짜를 누르면 해당일 기록을 조회합니다.'} UPH는 가동시간 가중값입니다.`;

  return <section className="assembly-trend-card assembly-trend-card--records assembly-trend-card--compact" aria-busy={isFetching} aria-label={zh ? '生产趋势' : '생산 추이'}>
    <header className="assembly-daily-toolbar"><h3 className="assembly-daily-title">{zh ? '生产趋势' : '생산 추이'}</h3><div className="assembly-daily-metrics" role="group" aria-label={zh ? '趋势指标' : '추이 지표'}>
      {metrics.map(([value, label]) => <button key={value} type="button" aria-pressed={metric === value} onClick={() => setMetric(value)}>{label}</button>)}
    </div><div className="assembly-daily-summary">
      <span>{zh ? '计划' : '계획'} <b>{assemblyTrendValue(summary?.plan_qty)}</b></span>
      <span>{zh ? '实际' : '실적'} <b>{assemblyTrendValue(summary?.actual_qty)}</b></span>
      <span title={zh ? '各记录未达计划数量之和，超产不抵扣' : '각 기록의 계획 미달분 합계 · 초과 생산으로 상쇄하지 않음'}>{zh ? '未达' : '미달'} <b className="assembly-daily-shortfall">{assemblyTrendValue(summary?.shortfall)}</b></span>
      <span>{zh ? '达成率' : '달성률'} <b>{assemblyTrendValue(summary?.achievement_rate, 1, '%')}</b></span>
    </div><div className="assembly-daily-period" role="group" aria-label={zh ? '趋势期间' : '추이 기간'}>
      {([14, 30] as const).map(value => <button key={value} type="button" aria-pressed={days === value} onClick={() => setDays(value)}>{value}{zh ? '天' : '일'}</button>)}
    </div><span className="assembly-daily-help" tabIndex={0} aria-label={zh ? '生产趋势说明' : '생산 추이 안내'} aria-describedby={helpId}>
      <Info size={15} aria-hidden="true" /><span id={helpId} role="tooltip">{helpText}</span>
    </span></header>
    <div className="assembly-daily-chart">
      {!selectedDate ? <div className="assembly-daily-status" role="status">{zh ? '请选择有记录的日期。' : '생산 기록 날짜를 선택하세요.'}</div>
        : isPending ? <div className="assembly-daily-status" role="status">{zh ? '正在查询趋势…' : '생산 추이를 조회하고 있습니다…'}</div>
          : isError ? <div className="assembly-daily-status" role="alert"><span>{zh ? '无法加载生产趋势。' : '생산 추이를 불러오지 못했습니다.'}</span><button type="button" onClick={() => refetch()}>{zh ? '重试' : '다시 시도'}</button></div>
            : !points.length ? <div className="assembly-daily-status" role="status"><ChartNoAxesCombined size={24} /><span>{zh ? '该期间没有生产记录。' : '이 기간의 생산 기록이 없습니다.'}</span></div>
              : !hasMetricValues ? <div className="assembly-daily-status" role="status">{zh ? '没有可计算此指标的数据。' : '이 지표를 계산할 수 있는 데이터가 없습니다.'}</div>
              : metric === 'volume' ? <ResponsiveContainer width="100%" height="100%"><BarChart data={points} margin={{ top: 8, right: 12, left: 0, bottom: 0 }} barGap={1} accessibilityLayer>
                {common}<YAxis tick={axis} width={46} axisLine={false} tickLine={false} tickFormatter={value => value >= 1000 ? `${assemblyTrendValue(value / 1000, 1)}k` : assemblyTrendValue(value)} />
                <Bar dataKey="plan_qty" name={zh ? '计划' : '계획'} onClick={selectBar} fill="#aebec8" maxBarSize={13} radius={[2, 2, 0, 0]} isAnimationActive={false} />
                <Bar dataKey="actual_qty" name={zh ? '实际' : '실적'} onClick={selectBar} fill="var(--wj-accent-strong)" maxBarSize={13} radius={[2, 2, 0, 0]} isAnimationActive={false} />
              </BarChart></ResponsiveContainer>
                : <ResponsiveContainer width="100%" height="100%"><AreaChart data={points} margin={{ top: 8, right: 12, left: 0, bottom: 0 }} onClick={selectChart} accessibilityLayer style={{ color }}>
                  <defs><linearGradient id={gradientId} x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor={color} stopOpacity={.14} /><stop offset="100%" stopColor={color} stopOpacity={.01} /></linearGradient></defs>
                  {common}<YAxis tick={axis} width={46} axisLine={false} tickLine={false} domain={metric === 'achievement_rate' ? achievementDomain : [0, 'auto']} tickFormatter={value => `${assemblyTrendValue(value, metric === 'defect_rate' ? 1 : 0)}${metric === 'uph' ? '' : '%'}`} />
                  {metric === 'achievement_rate' ? <ReferenceLine y={100} stroke="var(--wj-success)" strokeOpacity={.7} strokeDasharray="5 5" label={{ value: zh ? '目标 100%' : '목표 100%', position: 'insideTopRight', fill: 'var(--wj-success)', fontSize: 11 }} /> : null}
                  <Area type="monotoneX" dataKey={metric} stroke={color} strokeWidth={2.2} strokeLinecap="round" strokeLinejoin="round" fill={`url(#${gradientId})`} fillOpacity={1} dot={<DateTarget onSelect={onSelectDate} zh={zh} single={points.length === 1} globalSearch={globalSearch} />} activeDot={<ActiveMarker />} connectNulls={false} isAnimationActive={false} />
                  <ReferenceLine x={selectedDate} stroke="var(--wj-border)" strokeDasharray="2 4" />
                </AreaChart></ResponsiveContainer>}
    </div>
    <footer className="assembly-daily-caption"><span className="assembly-daily-period-caption">{periodLabel}{periodLabel ? ' · ' : ''}{metric === 'uph' ? (zh ? '加权 UPH · 件/小时' : '가중 UPH · 개/시간') : (zh ? '仅记录日' : '기록일 기준')}</span>
      {metric === 'volume' ? <span className="assembly-daily-volume-legend"><i className="assembly-daily-legend-plan" />{zh ? '计划' : '계획'}<i className="assembly-daily-legend-actual" />{zh ? '实际' : '실적'}</span> : null}
      <span className="assembly-daily-date-hint">{dateHint}</span>
    </footer>
  </section>;
}
