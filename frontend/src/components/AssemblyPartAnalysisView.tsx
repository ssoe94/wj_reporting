import { useMemo } from 'react';
import { Dialog } from '@headlessui/react';
import { AlertCircle, BarChart3, ChevronDown, X } from 'lucide-react';
import {
  Bar, CartesianGrid, ComposedChart, Line, LineChart, ReferenceLine,
  ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts';
import type { TooltipProps } from 'recharts';
import { assemblyAnalysisChartRecords, type AssemblyAnalysisLimit, type AssemblyAnalysisResponse } from '@/domains/assembly/part-analysis';
import './assembly-part-analysis.css';

interface Props {
  partNo: string;
  lang: 'ko' | 'zh';
  includeSimilar: boolean;
  limit: AssemblyAnalysisLimit;
  onIncludeSimilarChange: (value: boolean) => void;
  onLimitChange: (value: AssemblyAnalysisLimit) => void;
  data?: AssemblyAnalysisResponse;
  status: 'loading' | 'error' | 'ready';
  onRetry: () => void;
  onClose: () => void;
}

const copy = {
  ko: {
    title: '품번 생산 분석', close: '분석 닫기',
    loading: '생산 기록을 불러오는 중입니다.', error: '생산 기록을 불러오지 못했습니다.', retry: '다시 시도',
    similar: '유사 품번도 함께 조회', prefix: '앞 9자리 기준', range: '분석 범위',
    records: '건', latest: '최근', combined: '선택한 품번의 합산 기록 기준',
    uph: '가중 UPH', workers: '평균 투입인원', achievement: '생산 달성률', defect: '불량률',
    uphUnit: '개/시간', people: '명', trend: '생산성 · 투입인원 추이',
    workersLegend: '투입인원', chronology: '오래된 기록 → 최신 기록', target: '계획 100%',
    details: '생산 기록 상세', date: '생산일', line: '라인', plan: '계획', actual: '실적',
    defects: '불량', empty: '조회할 생산 기록이 없습니다.',
    calculation: '계산 기준', formula: 'UPH = 실적 합계 ÷ 가동시간 합계(시간) · 달성률 = 실적 ÷ 계획 · 불량률 = 불량 ÷ (실적 + 불량). 분모가 없는 기록은 해당 지표에서 제외합니다.',
    average: '기록별 투입인원의 평균', volume: '계획수량 기준 가중', defectBasis: '실적 + 불량 기준',
  },
  zh: {
    title: '料号生产分析', close: '关闭分析',
    loading: '正在加载生产记录。', error: '未能加载生产记录。', retry: '重试',
    similar: '同时查询相似料号', prefix: '按前 9 位匹配', range: '分析范围',
    records: '条', latest: '最近', combined: '以所选料号的合计记录为准',
    uph: '加权 UPH', workers: '平均投入人数', achievement: '生产达成率', defect: '不良率',
    uphUnit: '件/小时', people: '人', trend: '生产效率 · 投入人数趋势',
    workersLegend: '投入人数', chronology: '较早记录 → 最新记录', target: '计划 100%',
    details: '生产记录明细', date: '生产日期', line: '产线', plan: '计划', actual: '实绩',
    defects: '不良', empty: '暂无可查询的生产记录。',
    calculation: '计算口径', formula: 'UPH = 实绩合计 ÷ 运行时间合计（小时）· 达成率 = 实绩 ÷ 计划 · 不良率 = 不良 ÷（实绩 + 不良）。缺少分母的记录不计入对应指标。',
    average: '各记录投入人数的平均值', volume: '按计划数量加权', defectBasis: '以实绩 + 不良为分母',
  },
} as const;

const number = (value: number | null, digits = 1) => value === null ? '—' : value.toLocaleString('en-US', { maximumFractionDigits: digits, minimumFractionDigits: digits });
const axisStyle = { fontSize: 11, fill: 'var(--wj-muted, #64748b)' };

function MetricTooltip({ active, payload, lang }: TooltipProps<number, string> & { lang: Props['lang'] }) {
  if (!active || !payload?.length) return null;
  const row = payload[0].payload as ReturnType<typeof assemblyAnalysisChartRecords>[number];
  const c = copy[lang];
  return (
    <div className="assembly-part-analysis-tooltip">
      <strong>{row.date} · {row.line_no}</strong>
      <span>{row.part_no}</span>
      {payload.map(entry => (
        <div key={String(entry.dataKey)}><span><i style={{ background: entry.color }} />{entry.name}</span><b>{number(typeof entry.value === 'number' ? entry.value : null, entry.dataKey === 'workers' ? 0 : entry.dataKey === 'defect' ? 2 : 1)}{entry.dataKey === 'achievement' || entry.dataKey === 'defect' ? '%' : ''}</b></div>
      ))}
      <small>{c.actual} {row.actual_qty.toLocaleString()} · {c.defects} {row.total_defect_qty.toLocaleString()}</small>
    </div>
  );
}

export default function AssemblyPartAnalysisView({
  partNo, lang, includeSimilar, limit, onIncludeSimilarChange, onLimitChange,
  data, status, onRetry, onClose,
}: Props) {
  const c = copy[lang];
  const selected = data?.results ?? [];
  const summary = data?.summary;
  const chart = useMemo(() => assemblyAnalysisChartRecords(data?.results ?? []), [data]);
  const counts = data?.parts ?? [];
  const firstDate = selected[selected.length - 1]?.date;
  const lastDate = selected[0]?.date;
  const stats = [
    { label: c.uph, value: summary?.uph ?? null, suffix: c.uphUnit, digits: 1, className: 'is-uph' },
    { label: c.workers, value: summary?.workers ?? null, suffix: c.people, digits: 1, className: '' },
    { label: c.achievement, value: summary?.achievement ?? null, suffix: '%', digits: 1, className: summary?.achievement !== null && summary?.achievement !== undefined && summary.achievement < 100 ? 'is-below' : 'is-good' },
    { label: c.defect, value: summary?.defect ?? null, suffix: '%', digits: 2, className: 'is-defect' },
  ];

  return (
    <Dialog open onClose={onClose} className="assembly-part-analysis-dialog">
      <div className="assembly-part-analysis-backdrop" aria-hidden="true" />
      <div className="assembly-part-analysis-position">
        <Dialog.Panel className="assembly-part-analysis-panel">
          <header className="assembly-part-analysis-header">
            <div>
              <div className="assembly-part-analysis-eyebrow"><BarChart3 size={15} /><span>{c.title}</span></div>
              <Dialog.Title>{partNo}</Dialog.Title>
              <p aria-live="polite">{status === 'ready' ? <>{c.latest} <b>{data?.count ?? 0}{c.records}</b>{firstDate ? <><span>·</span>{firstDate} — {lastDate}</> : null}</> : status === 'loading' ? c.loading : c.error}</p>
            </div>
            <button className="assembly-part-analysis-close" type="button" onClick={onClose} aria-label={c.close}><X size={20} /></button>
          </header>

          <div className="assembly-part-analysis-controls">
            <label className="assembly-part-analysis-similar"><input type="checkbox" checked={includeSimilar} onChange={event => onIncludeSimilarChange(event.target.checked)} /><span>{c.similar}</span><small>{c.prefix}</small></label>
            <fieldset className="assembly-part-analysis-range"><legend>{c.range}</legend>{([20, 50, 100] as const).map(value => <label key={value} className={limit === value ? 'is-selected' : ''}><input type="radio" name={`assembly-part-analysis-limit-${partNo}`} value={value} checked={limit === value} onChange={() => onLimitChange(value)} /><span>{value}{c.records}</span></label>)}</fieldset>
          </div>
          {includeSimilar && status === 'ready' && <div className="assembly-part-analysis-included"><span>{c.combined}</span>{counts.map(({ part_no: part, count }) => <span className="assembly-part-analysis-part-count" key={part}>{part}<b>{count}{c.records}</b></span>)}</div>}

          {status === 'loading' ? <div className="assembly-part-analysis-state" role="status"><BarChart3 size={28} aria-hidden="true" /><p>{c.loading}</p></div>
            : status === 'error' ? <div className="assembly-part-analysis-state is-error" role="alert"><AlertCircle size={28} aria-hidden="true" /><p>{c.error}</p><button type="button" onClick={onRetry}>{c.retry}</button></div>
            : selected.length ? <>
            <div className="assembly-part-analysis-stats">{stats.map(stat => <div className={stat.className} key={stat.label}><span>{stat.label}</span><strong>{number(stat.value, stat.digits)}<small>{stat.suffix}</small></strong></div>)}</div>
            <section className="assembly-part-analysis-trend" aria-label={c.trend}>
              <div className="assembly-part-analysis-section-heading"><h3>{c.trend}</h3><div className="assembly-part-analysis-legend"><span><i className="is-line" />UPH</span><span><i className="is-bar" />{c.workersLegend}</span></div></div>
              <div className="assembly-part-analysis-main-chart">
                <ResponsiveContainer width="100%" height="100%">
                  <ComposedChart data={chart} margin={{ top: 8, right: 2, left: 0, bottom: 0 }} accessibilityLayer>
                    <CartesianGrid stroke="var(--wj-border, #e2e8f0)" strokeDasharray="3 4" vertical={false} />
                    <XAxis dataKey="sequence" tick={axisStyle} axisLine={false} tickLine={false} minTickGap={35} />
                    <YAxis yAxisId="uph" tick={axisStyle} axisLine={false} tickLine={false} width={42} />
                    <YAxis yAxisId="workers" orientation="right" tick={axisStyle} axisLine={false} tickLine={false} width={28} allowDecimals={false} domain={[0, 'auto']} />
                    <Tooltip content={<MetricTooltip lang={lang} />} />
                    <Bar yAxisId="workers" dataKey="workers" name={c.workersLegend} fill="var(--wj-info, #274c91)" fillOpacity={0.22} maxBarSize={14} radius={[2, 2, 0, 0]} isAnimationActive={false} />
                    <Line yAxisId="uph" dataKey="uph" name="UPH" type="linear" stroke="var(--wj-info, #274c91)" strokeWidth={2} dot={false} activeDot={{ r: 4 }} connectNulls={false} isAnimationActive={false} />
                  </ComposedChart>
                </ResponsiveContainer>
              </div>
              <div className="assembly-part-analysis-chart-caption"><span>{c.uphUnit}</span><span>{c.chronology}</span><span>{c.people}</span></div>
            </section>

            <div className="assembly-part-analysis-rate-charts">
              <section aria-label={c.achievement}><div className="assembly-part-analysis-section-heading"><h3>{c.achievement}</h3><span className="assembly-part-analysis-target">{c.target}</span></div><div className="assembly-part-analysis-small-chart"><ResponsiveContainer width="100%" height="100%"><LineChart data={chart} margin={{ top: 6, right: 12, left: 0, bottom: 0 }} accessibilityLayer><CartesianGrid stroke="var(--wj-border, #e2e8f0)" strokeDasharray="3 4" vertical={false} /><XAxis dataKey="sequence" tick={axisStyle} axisLine={false} tickLine={false} minTickGap={45} /><YAxis tick={axisStyle} tickFormatter={value => `${value}%`} width={42} axisLine={false} tickLine={false} domain={['auto', 'auto']} /><ReferenceLine y={100} stroke="var(--wj-muted, #64748b)" strokeDasharray="4 4" /><Tooltip content={<MetricTooltip lang={lang} />} /><Line dataKey="achievement" name={c.achievement} type="linear" stroke="var(--wj-success, #176645)" strokeWidth={1.8} dot={false} connectNulls={false} isAnimationActive={false} /></LineChart></ResponsiveContainer></div></section>
              <section aria-label={c.defect}><div className="assembly-part-analysis-section-heading"><h3>{c.defect}</h3><span className="assembly-part-analysis-target">{c.defectBasis}</span></div><div className="assembly-part-analysis-small-chart"><ResponsiveContainer width="100%" height="100%"><LineChart data={chart} margin={{ top: 6, right: 12, left: 0, bottom: 0 }} accessibilityLayer><CartesianGrid stroke="var(--wj-border, #e2e8f0)" strokeDasharray="3 4" vertical={false} /><XAxis dataKey="sequence" tick={axisStyle} axisLine={false} tickLine={false} minTickGap={45} /><YAxis tick={axisStyle} tickFormatter={value => `${value}%`} width={42} axisLine={false} tickLine={false} /><Tooltip content={<MetricTooltip lang={lang} />} /><Line dataKey="defect" name={c.defect} type="linear" stroke="var(--wj-danger, #b42332)" strokeWidth={1.8} dot={false} connectNulls={false} isAnimationActive={false} /></LineChart></ResponsiveContainer></div></section>
            </div>

            <details className="assembly-part-analysis-details"><summary><span>{c.details}<small>{selected.length}{c.records}</small></span><ChevronDown size={16} /></summary><div className="assembly-part-analysis-table-scroll"><table><thead><tr>{[c.date, c.line, 'Part No.', c.plan, c.actual, c.workersLegend, 'UPH', c.achievement, c.defect].map(label => <th key={label}>{label}</th>)}</tr></thead><tbody>{selected.map(row => <tr key={row.id}><td>{row.date}</td><td>{row.line_no}</td><td>{row.part_no}</td><td>{row.plan_qty.toLocaleString()}</td><td>{row.actual_qty.toLocaleString()}</td><td>{row.workers}</td><td>{number(row.uph)}</td><td>{number(row.achievement_rate)}{row.achievement_rate === null ? '' : '%'}</td><td>{number(row.defect_rate, 2)}{row.defect_rate === null ? '' : '%'}</td></tr>)}</tbody></table></div></details>
          </> : <p className="assembly-part-analysis-empty">{c.empty}</p>}
          {status === 'ready' && <details className="assembly-part-analysis-formula"><summary>{c.calculation}</summary><p>{c.formula}</p></details>}
        </Dialog.Panel>
      </div>
    </Dialog>
  );
}
