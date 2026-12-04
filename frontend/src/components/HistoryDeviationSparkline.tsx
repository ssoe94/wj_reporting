import { Fragment, useId, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { RefreshCw } from 'lucide-react';
import { historyBarColor, historyDisplayTone, normalizeHistoryValue, type HistoryColorDirection, type HistoryValuePolicy } from './history-deviation-view';
import { buildHistoryDeviation, formatHistoryDelta } from '../domains/assembly/history-deviation';
import '../styles/assembly-record-sparkline.css';

export interface HistoryTooltipField {
  label: string;
  value: number | null;
  digits?: number;
  unit?: string;
}

export interface HistoryDeviationPoint {
  id: string | number;
  date: string;
  /** A line name, one machine name, or the pooled machine names for this day. */
  contextLabel: string;
  value: number | null;
  fields?: HistoryTooltipField[];
}

interface Props {
  partNo: string;
  /** Chronological history. Null points occupy their original slots. */
  points: readonly HistoryDeviationPoint[];
  /** One common scale selected from all histories on the displayed page. */
  scale: number;
  status?: 'loading' | 'error' | 'ready';
  lang: string;
  onOpen: () => void;
  onRetry?: () => void;
  metricLabel?: string;
  unit?: string;
  colorDirection?: HistoryColorDirection;
  valuePolicy?: HistoryValuePolicy;
  /** Translated period and legend for series measured per production day. */
  periodLabel?: string;
  directionLabel?: string;
}

const BASELINE = 17;
const HALF_HEIGHT = 15.5;
const number = (value: number | null, digits = 1) => value === null ? '—' : value.toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits });

/** Shared variant D; Assembly retains its existing class names and visual contract. */
export default function HistoryDeviationSparkline({
  partNo, points: history, scale, status = 'ready', lang, onOpen, onRetry,
  metricLabel = 'UPH', unit = '', colorDirection = 'higher-is-better',
  valuePolicy = 'nonnegative', periodLabel, directionLabel,
}: Props) {
  const zh = lang === 'zh';
  const tooltipId = `assembly-spark-tooltip-${useId().replace(/:/g, '')}`;
  const buttonRef = useRef<HTMLButtonElement>(null);
  const tooltipRef = useRef<HTMLDivElement>(null);
  const [activeIndex, setActiveIndex] = useState<number | null>(null);
  const [position, setPosition] = useState({ x: 8, y: 8 });
  const points = useMemo(() => history.slice(-10).map(point => ({
    ...point, value: normalizeHistoryValue(point.value, valuePolicy),
  })), [history, valuePolicy]);
  const display = useMemo(() => buildHistoryDeviation(points.map(point => point.value), scale), [points, scale]);
  const active = status === 'ready' && activeIndex !== null ? points[activeIndex] : undefined;
  const activeDeviation = activeIndex === null ? undefined : display.points[activeIndex];
  // Short histories keep the same ten slots and end at the latest (rightmost) slot.
  const slotWidth = 10;
  const barWidth = slotWidth * .58;
  const x = (index: number) => (10 - points.length + index + .5) * slotWidth;
  const y = (deviation: number) => BASELINE - deviation / display.scale * HALF_HEIGHT;
  const countText = `${points.length}${zh ? '次' : '회'}`;
  const deltaText = formatHistoryDelta(display.delta);
  const period = periodLabel ?? (zh ? '最近10次' : '최근 10회');
  const meanLabel = zh ? `${period}有效记录的整体均值` : `${period} 유효 ${metricLabel} 전체 평균`;
  const basis = zh ? `中线＝${meanLabel}；整体均值偏差±${display.scale}%；早期 → 最新` : `중앙선=${meanLabel} · 전체 평균 대비 ±${display.scale}% · 과거 → 최신`;
  const formatValue = (value: number | null) => `${number(value)}${value !== null && unit ? ` ${unit}` : ''}`;
  const tone = historyDisplayTone(display.tone, colorDirection);

  // Measure the actual tooltip after it renders: narrow viewports and wrapped labels
  // must keep both edges inside the window, even while the table scrolls sideways.
  useLayoutEffect(() => {
    if (!active) return;
    const place = () => {
      if (!buttonRef.current || !tooltipRef.current) return;
      const anchor = buttonRef.current.getBoundingClientRect();
      const tooltip = tooltipRef.current.getBoundingClientRect();
      const viewportWidth = document.documentElement.clientWidth;
      const viewportHeight = document.documentElement.clientHeight;
      const above = anchor.top - tooltip.height - 8;
      const top = above >= 8 ? above : Math.min(anchor.bottom + 8, viewportHeight - tooltip.height - 8);
      setPosition({ x: Math.max(8, Math.min(anchor.left, viewportWidth - tooltip.width - 8)), y: Math.max(8, top) });
    };
    place();
    window.addEventListener('resize', place);
    window.addEventListener('scroll', place, true);
    return () => {
      window.removeEventListener('resize', place);
      window.removeEventListener('scroll', place, true);
    };
  }, [active, lang, display.scale]);

  if (status === 'error') return <button type="button" className="assembly-row-spark assembly-row-spark--status" onClick={event => { event.stopPropagation(); onRetry?.(); }} title={zh ? `重试本页 ${metricLabel} 趋势` : `현재 페이지 ${metricLabel} 추이 다시 조회`}><RefreshCw size={13}/><span>{zh ? '重试' : '다시 시도'}</span></button>;
  return <>
    <button ref={buttonRef} type="button" className="assembly-row-spark"
      aria-label={`${partNo} ${zh ? `${period} ${metricLabel} 分析` : `${period} ${metricLabel} 분석`}`}
      aria-haspopup="dialog" aria-describedby={active ? tooltipId : undefined} aria-busy={status === 'loading'}
      onClick={event => { event.stopPropagation(); setActiveIndex(null); onOpen(); }}
      onPointerEnter={() => setActiveIndex(Math.max(0, points.length - 1))}
      onPointerLeave={event => { if (!event.currentTarget.matches(':focus-visible')) setActiveIndex(null); }}
      onFocus={() => setActiveIndex(Math.max(0, points.length - 1))}
      onBlur={() => setActiveIndex(null)}
      onKeyDown={event => {
        event.stopPropagation();
        if (event.key === 'Escape') { setActiveIndex(null); return; }
        if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key) || !points.length) return;
        event.preventDefault();
        const current = activeIndex ?? points.length - 1;
        setActiveIndex(event.key === 'Home' ? 0 : event.key === 'End' ? points.length - 1
          : Math.max(0, Math.min(points.length - 1, current + (event.key === 'ArrowRight' ? 1 : -1))));
      }}>
      {status === 'loading' ? <span className="assembly-spark-pending">{zh ? '加载中…' : '조회 중…'}</span> : !points.length ? <span className="assembly-spark-empty">{zh ? '无记录' : '기록 없음'}</span> : <>
        <span className="assembly-row-spark-chart" aria-hidden="true">
          <svg onPointerMove={event => {
            const box = event.currentTarget.getBoundingClientRect();
            if (!box.width) return;
            const pointer = (event.clientX - box.left) / box.width * 100;
            const index = points.reduce((nearest, _point, current) => Math.abs(x(current) - pointer) < Math.abs(x(nearest) - pointer) ? current : nearest, 0);
            setActiveIndex(index);
          }}>
            {[-display.scale, display.scale].map(bound => <line key={bound} className="assembly-deviation-guide" x1={0} x2="100%" y1={y(bound)} y2={y(bound)} stroke="var(--wj-muted)" strokeOpacity={.13} strokeWidth={.55} vectorEffect="non-scaling-stroke" />)}
            <line className="assembly-deviation-baseline" x1={0} x2="100%" y1={BASELINE} y2={BASELINE} stroke="var(--wj-muted)" strokeOpacity={.45} strokeWidth={.65} vectorEffect="non-scaling-stroke" />
            {display.points.map((point, index) => {
              if (point.deviation === null || point.clampedDeviation === null) return <circle key={points[index].id} className="assembly-deviation-missing" cx={`${x(index)}%`} cy={BASELINE} r={1.4} fill="var(--wj-muted)" />;
              const color = historyBarColor(point.deviation, colorDirection);
              const end = y(point.clampedDeviation);
              return <g key={points[index].id} opacity={points.length > 1 ? .5 + .5 * index / (points.length - 1) : 1}>
                <rect className="assembly-deviation-bar" x={`${x(index) - barWidth / 2}%`} width={`${barWidth}%`} y={Math.min(BASELINE, end)} height={Math.abs(BASELINE - end)} rx={2} fill={color} />
                {point.clipped && <line className="assembly-deviation-cap" x1={`${x(index) - barWidth / 2}%`} x2={`${x(index) + barWidth / 2}%`} y1={end} y2={end} stroke={color} strokeWidth={1.25} vectorEffect="non-scaling-stroke" />}
              </g>;
            })}
          </svg>
        </span>
        <span className="assembly-row-spark-change">
          {points.length < 10 && <small>{countText}</small>}
          <span className={`assembly-spark-delta is-${tone}`} title={zh ? `最新 ${metricLabel} 相比${meanLabel}` : `최신 ${metricLabel}의 ${meanLabel} 대비`}>{deltaText}</span>
        </span>
      </>}
    </button>
    {active && createPortal(<div ref={tooltipRef} id={tooltipId} className="assembly-spark-tooltip" role="tooltip" style={{ left: position.x, top: position.y }}>
      <strong><span>{active.date} · {active.contextLabel}</span><small>{activeIndex === points.length - 1 ? (zh ? '最新' : '최신') : `${activeIndex! + 1}/${points.length}`}</small></strong>
      <div>{metricLabel} <b>{formatValue(active.value)}</b>{active.fields?.map((field, index) => <Fragment key={`${field.label}-${index}`}><i>/</i>{field.label} <b>{number(field.value, field.digits ?? 1)}{field.value !== null && field.unit ? ` ${field.unit}` : ''}</b></Fragment>)}</div>
      <p>{zh ? '整体均值偏差' : '전체 평균 대비'} <b>{activeDeviation?.deviation == null ? '—' : `${activeDeviation.deviation > 0 ? '+' : ''}${number(activeDeviation.deviation)}%`}</b>{activeDeviation?.clipped && <span> · {zh ? `超出 ±${display.scale}%，端帽表示截断` : `±${display.scale}% 초과 · 끝의 캡은 범위 초과 표시`}</span>}</p>
      <dl><dt>{meanLabel}</dt><dd>{formatValue(display.average)}</dd></dl>
      <small>{basis}</small>{directionLabel && <small>{directionLabel}</small>}<small>{zh ? '左右键查看各次记录，回车打开分析' : '좌우 키로 회차 확인 · Enter로 분석 열기'}</small>
    </div>, document.body)}
  </>;
}
