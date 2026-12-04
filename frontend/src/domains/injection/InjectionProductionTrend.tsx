import { useId, useState } from 'react';
import { Bar, CartesianGrid, Cell, ComposedChart, Line, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { useLang } from '@/i18n';
import type { InjectionOverviewTrendPoint } from './production-overview';
import { overviewNumber as number } from './overview-format';
import { segmentInjectionTrend } from './trend-segments';

function TrendTooltip({ active, payload }: { active?: boolean; payload?: Array<{ payload: InjectionOverviewTrendPoint }> }) {
  const { lang } = useLang();
  const tx = (ko: string, zh: string) => lang === 'zh' ? zh : ko;
  const point = payload?.[0]?.payload;
  if (!active || !point) return null;
  return <div className="ipo-trend-tooltip"><strong>{point.date}<small>{point.is_closed ? tx('마감', '已结束') : tx('진행 중', '进行中')}</small></strong>
    <dl><dt>{tx('계획', '计划')}</dt><dd>{number(point.planned_qty, lang)} ea</dd><dt>{tx('관측 실적', '观测实绩')}</dt><dd>{number(point.observed_qty, lang)} ea</dd>
      <dt>{tx('달성률', '达成率')}</dt><dd>{number(point.achievement, lang, 1)}{point.achievement === null ? '' : '%'}</dd><dt>{tx('설비 가동률', '设备开机率')}</dt><dd>{number(point.utilization, lang, 1)}{point.utilization === null ? '' : '%'}</dd></dl>
  </div>;
}

export default function InjectionProductionTrend({ points, onDateChange }: { points: InjectionOverviewTrendPoint[]; onDateChange: (date: string) => void }) {
  const { lang } = useLang();
  const tx = (ko: string, zh: string) => lang === 'zh' ? zh : ko;
  const id = `injection-trend-${useId().replace(/:/g, '')}`;
  const trend = segmentInjectionTrend(points);
  const [chartWidth, setChartWidth] = useState(0);
  const staggerDates = chartWidth > 0 && chartWidth < trend.length * 36 + 87;
  return <section className="ipo-trend" aria-label={tx('최근 14 업무일 생산 추이', '最近14个业务日生产趋势')}>
    <div className="ipo-trend-head"><h2>{tx('생산 추이', '生产趋势')} <small>{tx('최근 14 업무일', '最近14个业务日')}</small></h2>
      <div className="ipo-chart-key"><span className="plan">{tx('계획', '计划')}</span><span className="actual">{tx('관측 실적', '观测实绩')}</span><span className="achievement">{tx('달성률', '达成率')}</span><span className="utilization">{tx('설비 가동률', '设备开机率')}</span></div>
      <span className="ipo-trend-range">{points[0]?.date} — {points.at(-1)?.date}</span></div>
    {trend.length ? <div className="ipo-chart"><ResponsiveContainer width="100%" height="100%" onResize={width => setChartWidth(width)}><ComposedChart data={trend} margin={{ top: 12, right: 3, bottom: 0, left: 0 }} barGap={2} onClick={state => { const date = state?.activePayload?.[0]?.payload?.date; if (typeof date === 'string') onDateChange(date); }}>
      <defs>{['plan', 'actual'].map(kind => <pattern key={kind} id={`${id}-${kind}`} width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(35)"><rect width="6" height="6" fill={kind === 'actual' ? 'var(--wj-accent-strong)' : 'var(--wj-muted)'} fillOpacity={.04} /><line x1="0" y1="0" x2="0" y2="6" stroke={kind === 'actual' ? 'var(--wj-accent-strong)' : 'var(--wj-muted)'} strokeWidth={1.5} strokeOpacity={.55} /></pattern>)}</defs>
      <CartesianGrid vertical={false} stroke="var(--wj-border)" strokeDasharray="3 5" />
      <XAxis dataKey="date" height={staggerDates ? 51 : 38} axisLine={false} tickLine={false} interval={0} tick={({ x, y, payload }) => {
        const index = trend.findIndex(item => item.date === payload.value);
        const point = trend[index];
        const ongoing = point?.is_closed === false;
        return <text x={x} y={(y ?? 0) + 11 + (staggerDates ? index % 2 * 13 : 0)} textAnchor="middle" fill={ongoing ? 'var(--wj-accent-strong)' : 'var(--wj-muted)'} fontSize={11} role="button" tabIndex={0} aria-label={`${payload.value} ${tx('업무일 조회', '查看业务日')}`} style={{ cursor: 'pointer' }} onClick={() => onDateChange(payload.value)} onKeyDown={event => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); onDateChange(payload.value); } }}><tspan x={x}>{String(payload.value).slice(5).replace('-', '.')}</tspan>{ongoing && <tspan x={x} dy={13} fontSize={10} fontWeight={600}>{tx('진행 중', '进行中')}</tspan>}</text>;
      }} />
      <YAxis yAxisId="quantity" width={45} tickCount={3} tickFormatter={value => `${Number(value) / 1000}k`} tick={{ fill: 'var(--wj-muted)', fontSize: 11 }} axisLine={false} tickLine={false} />
      <YAxis yAxisId="rate" orientation="right" width={42} domain={[0, 100]} allowDataOverflow ticks={[0, 50, 100]} tickFormatter={value => `${value}%`} tick={{ fill: 'var(--wj-muted)', fontSize: 11 }} axisLine={false} tickLine={false} />
      <Tooltip content={<TrendTooltip />} />
      <ReferenceLine yAxisId="rate" y={100} stroke="var(--wj-success)" strokeDasharray="5 5" strokeOpacity={.45} />
      <Bar yAxisId="quantity" dataKey="planned_qty" radius={[2, 2, 0, 0]} maxBarSize={22} isAnimationActive={false}>{trend.map(point => <Cell key={point.date} fill={point.is_closed ? 'var(--wj-muted)' : `url(#${id}-plan)`} fillOpacity={point.is_closed ? .21 : 1} stroke={point.is_closed ? 'none' : 'var(--wj-muted)'} strokeOpacity={.3} />)}</Bar>
      <Bar yAxisId="quantity" dataKey="observed_qty" radius={[2, 2, 0, 0]} maxBarSize={22} isAnimationActive={false}>{trend.map(point => <Cell key={point.date} fill={point.is_closed ? 'var(--wj-accent-strong)' : `url(#${id}-actual)`} fillOpacity={point.is_closed ? .7 : 1} stroke={point.is_closed ? 'none' : 'var(--wj-accent-strong)'} strokeOpacity={.5} />)}</Bar>
      <Line yAxisId="rate" type="linear" dataKey="closedAchievement" stroke="var(--wj-success)" strokeWidth={2} dot={false} activeDot={false} connectNulls={false} isAnimationActive={false} />
      <Line yAxisId="rate" type="linear" dataKey="closedUtilization" stroke="var(--wj-muted)" strokeWidth={1.5} strokeDasharray="6 3" dot={false} activeDot={false} connectNulls={false} isAnimationActive={false} />
      <Line yAxisId="rate" type="linear" dataKey="ongoingAchievement" stroke="var(--wj-success)" strokeWidth={2} strokeDasharray="4 4" strokeOpacity={.65} dot={false} activeDot={false} connectNulls={false} isAnimationActive={false} />
      <Line yAxisId="rate" type="linear" dataKey="ongoingUtilization" stroke="var(--wj-muted)" strokeWidth={1.5} strokeDasharray="3 5" strokeOpacity={.65} dot={false} activeDot={false} connectNulls={false} isAnimationActive={false} />
    </ComposedChart></ResponsiveContainer></div> : <p className="ipo-chart ipo-empty-trend">{tx('표시할 업무일 기록이 없습니다.', '没有可显示的业务日记录。')}</p>}
    <div className="ipo-trend-caption">{tx('빗금·점선 구간 = 진행 중 · 날짜 클릭으로 업무일 조회', '斜纹、虚线区间 = 进行中 · 点击日期查看业务日')}<span>{tx('달성률·가동률: 오른쪽 0–100%', '达成率、开机率：右轴0–100%')}</span></div>
  </section>;
}
