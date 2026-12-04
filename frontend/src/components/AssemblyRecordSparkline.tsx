import { useId, useMemo, useState } from 'react';
import { createPortal } from 'react-dom';
import { Area, AreaChart, ReferenceLine, ResponsiveContainer, Tooltip, YAxis, type TooltipProps } from 'recharts';
import { ArrowDown, ArrowUp, RefreshCw } from 'lucide-react';
import { assemblySparklineDisplay, type AssemblyRecordSparkline as History, type AssemblySparklinePoint } from '../domains/assembly/record-sparklines';
import '../styles/assembly-record-sparkline.css';

interface Props {
  partNo: string;
  history?: History;
  status: 'loading' | 'error' | 'ready';
  lang: string;
  onOpen: () => void;
  onRetry: () => void;
}

const number = (value: number | null, digits = 1) => value === null ? '—' : value.toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits });

function SparklineTooltip({ active, payload, position, zh, count, validCount }: TooltipProps<number, string> & {
  position: { x: number; y: number }; zh: boolean; count: number; validCount: number;
}) {
  if (!active || !payload?.length) return null;
  const point = payload[0].payload as AssemblySparklinePoint;
  return createPortal(<div className="assembly-spark-tooltip" style={{ left: position.x, top: position.y }} role="tooltip">
    <strong>{point.date} · {point.line_no}</strong>
    <span>UPH <b>{number(point.uph)}</b><i>/</i>{zh ? '人数' : '인원'} <b>{number(point.workers, 0)}</b></span>
    <small>{zh ? `${count} 条记录中 ${validCount} 条可计算 UPH` : `최근 ${count}건 중 UPH 계산 가능 ${validCount}건`}</small>
  </div>, document.body);
}

function LatestMark({ cx, cy, index, last }: { cx?: number; cy?: number; index?: number; last: number }) {
  if (cx == null || cy == null || index !== last) return <g/>;
  return <rect x={cx - 2.8} y={cy - 2.8} width={5.6} height={5.6} rx={1} transform={`rotate(45 ${cx} ${cy})`} fill="var(--wj-accent-strong)" stroke="var(--wj-surface-solid)" strokeWidth={1}/>;
}

function ActiveMark({ cx, cy }: { cx?: number; cy?: number }) {
  if (cx == null || cy == null) return <g/>;
  return <rect x={cx - 3} y={cy - 3} width={6} height={6} rx={1} transform={`rotate(45 ${cx} ${cy})`} fill="var(--wj-accent-strong)" stroke="var(--wj-surface-solid)" strokeWidth={1}/>;
}

export default function AssemblyRecordSparkline({ partNo, history, status, lang, onOpen, onRetry }: Props) {
  const zh = lang === 'zh';
  const unique = useId().replace(/:/g, '');
  const strokeId = `assembly-spark-stroke-${unique}`;
  const fillId = `assembly-spark-fill-${unique}`;
  const [position, setPosition] = useState({ x: 0, y: 0 });
  const display = useMemo(() => history ? assemblySparklineDisplay(history) : null, [history]);
  const placeTooltip = (element: HTMLElement) => {
    const box = element.getBoundingClientRect();
    setPosition({ x: Math.max(8, Math.min(box.left, window.innerWidth - 238)), y: Math.max(8, box.top - 92) });
  };
  const coverage = history ? (zh ? `从左到右：早期 → 最新。${history.count} 条记录中 ${history.valid_count} 条可计算 UPH` : `왼쪽부터 과거 → 최신. 최근 ${history.count}건 중 UPH 계산 가능 ${history.valid_count}건`) : '';
  if (status === 'error') return <button type="button" className="assembly-row-spark assembly-row-spark--status" onClick={event => { event.stopPropagation(); onRetry(); }} title={zh ? '重试本页 UPH 趋势' : '현재 페이지 UPH 추이 다시 조회'}><RefreshCw size={13}/><span>{zh ? '重试' : '다시 시도'}</span></button>;
  return <button type="button" className="assembly-row-spark" aria-label={`${partNo} ${zh ? '最近10次 UPH 分析' : '최근 10회 UPH 분석'}`} aria-busy={status === 'loading'} title={coverage} onClick={event => { event.stopPropagation(); onOpen(); }} onKeyDown={event => event.stopPropagation()} onMouseEnter={event => placeTooltip(event.currentTarget)} onFocus={event => placeTooltip(event.currentTarget)}>
    {status === 'loading' ? <span className="assembly-spark-pending">{zh ? '加载中…' : '조회 중…'}</span> : !display?.points.length ? <span className="assembly-spark-empty">{history?.count ? (zh ? 'UPH 无有效记录' : 'UPH 유효 기록 없음') : (zh ? '无记录' : '기록 없음')}</span> : <>
      <span className="assembly-row-spark-chart" aria-hidden="true"><ResponsiveContainer width="100%" height="100%"><AreaChart data={display.points} margin={{ top: 5, right: 5, bottom: 4, left: 3 }}>
        <defs><linearGradient id={strokeId} x1="0" y1="0" x2="1" y2="0"><stop offset="0%" stopColor="var(--wj-accent-strong)" stopOpacity={.36}/><stop offset="100%" stopColor="var(--wj-accent-strong)"/></linearGradient><linearGradient id={fillId} x1="0" y1="0" x2="1" y2="0"><stop offset="0%" stopColor="var(--wj-accent-strong)" stopOpacity={.015}/><stop offset="100%" stopColor="var(--wj-accent-strong)" stopOpacity={.18}/></linearGradient></defs>
        <YAxis hide domain={display.domain}/>{display.average !== null && <ReferenceLine y={display.average} stroke="var(--wj-muted)" strokeOpacity={.4} strokeDasharray="2 3"/>}
        <Tooltip content={<SparklineTooltip zh={zh} position={position} count={history?.count ?? 0} validCount={history?.valid_count ?? 0}/>} cursor={false}/>
        <Area type="monotoneX" dataKey="uph" stroke={`url(#${strokeId})`} strokeWidth={1.8} fill={`url(#${fillId})`} fillOpacity={1} dot={<LatestMark last={display.points.length - 1}/>} activeDot={<ActiveMark/>} isAnimationActive={false}/>
      </AreaChart></ResponsiveContainer></span>
      <span className={`assembly-row-spark-change ${display.delta !== null && display.delta < -5 ? 'is-down' : ''}`} title={zh ? '与此前最多9次的平均 UPH 比较' : '직전 최대 9회 평균 UPH 대비'}>{history && history.count < 10 ? <small>{history.count}{zh ? '次' : '회'}</small> : display.delta === null ? '—' : <>{Math.abs(display.delta) >= .5 && (display.delta < 0 ? <ArrowDown size={11}/> : <ArrowUp size={11}/>)}<b>{number(Math.abs(display.delta), 0)}%</b></>}</span>
    </>}
  </button>;
}
