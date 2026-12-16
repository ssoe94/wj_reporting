import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { fieldDailyTrend } from '@/domains/field-monitoring/api';
import type { FieldDailyRow } from '@/domains/field-monitoring/daily-summary';
import { fieldText, type Tx } from '@/domains/field-monitoring/labels';
import { boardNumber, observationLabel, quantityLabel, trendPoints, trendSources } from '@/domains/field-monitoring/station-board';
import { FieldLoadError, FieldNotice } from './FieldMonitoringViews';
import './FieldStationTrend.css';

type Series = { values: (number | null)[]; labels: string[]; title: string };

export function TrendLine({ values, labels, title, compact = false }: Series & { compact?: boolean }) {
  const { path, area, points } = trendPoints(values);
  const description = points.map(p => labels[p.index] + ' ' + boardNumber(p.value)).join(', ');
  return <svg className="field-trend-line" role="img" aria-label={title + ' · ' + (description || '—')}>
    <svg viewBox="0 0 100 100" preserveAspectRatio="none">
      <path d="M0 10H100 M0 51H100 M0 92H100" stroke="currentColor" strokeDasharray="3 4"
        opacity=".22" vectorEffect="non-scaling-stroke" />
      {compact && area && <path d={area} fill="currentColor" opacity=".08" />}
      {path && <path d={path} stroke="currentColor" strokeWidth="2.25" strokeLinejoin="round"
        fill="none" vectorEffect="non-scaling-stroke" />}
    </svg>
    {points.map(({ x, y, value, index }, i) =>
      <circle key={index} cx={x + '%'} cy={y + '%'} r={compact && i < points.length - 1 ? 1.8 : 3.5} fill="currentColor">
        <title>{labels[index]} · {boardNumber(value)}</title>
      </circle>)}
  </svg>;
}

function WeeklySeries({ title, labels, values }: Series) {
  return <figure className="field-week-plot">
    <figcaption>{title}</figcaption>
    <TrendLine values={values} labels={labels} title={title} />
    <div className="field-week-values" aria-hidden="true">
      {labels.map((label, index) => <span key={label}><small>{label}</small><b>{boardNumber(values[index])}</b></span>)}
    </div>
  </figure>;
}

export default function FieldStationTrend({ station, day, authSessionId, rows, tx }: {
  station: string; day: string; authSessionId: string | null; rows: FieldDailyRow[]; tx: Tx;
}) {
  const [selected, setSelected] = useState('');
  const query = useQuery({
    queryKey: ['field-monitoring', authSessionId, 'daily-trend', station, day],
    queryFn: ({ signal }) => fieldDailyTrend(day, station, { authSessionId, signal }),
    retry: false,
    staleTime: 60_000,
    refetchInterval: 300_000,
  });
  if (query.isError || query.isPaused) return <FieldLoadError tx={tx} retry={() => void query.refetch()}
    message={tx('7일 추세를 불러오지 못했습니다.', '无法加载七天趋势。')} />;
  if (!query.data) return <FieldNotice>{tx('최근 7일 추세를 불러오는 중입니다.', '正在加载最近七天趋势。')}</FieldNotice>;

  const days = query.data.days;
  const apps = [...new Set(days.flatMap(d => d.rows.map(row => row.app)))];
  if (!apps.length) return <FieldNotice>{tx('최근 7일간 기록이 없습니다.', '最近七天没有记录。')}</FieldNotice>;
  const choices = apps.flatMap(app => {
    const series = days.map(d => {
      const current = d.day === day ? rows.find(row => row.app === app) : undefined;
      return current ?? d.rows.find(row => row.app === app);
    });
    return trendSources(series).map(source => ({
      ...source, app, key: app + (source.observed ? '-observed' : ''),
      label: source.observed ? observationLabel(app, tx) + tx(' · 모드 미확인', ' · 模式未确认') : fieldText(app, tx),
    }));
  });
  const active = choices.find(item => item.key === selected) ?? choices.find(item => item.app !== 'barcode') ?? choices[0];
  const labels = days.map(d => d.day.slice(5).replace('-', '/'));
  return <section className="field-week">
    <div className="field-week-heading">
      <h3>{tx('최근 7일 추세', '最近七天趋势')}</h3>
      {choices.length > 1 ? <select aria-label={tx('추세를 볼 검사 앱', '趋势检验程序')} value={active.key}
        onChange={event => setSelected(event.target.value)}>
        {choices.map(item => <option key={item.key} value={item.key}>{item.label}</option>)}
      </select> : <span>{active.label}</span>}
      <span>{tx('선택한 업무일까지 · — 기록 없음', '截至所选业务日 · — 无记录')}</span>
    </div>
    <div className="field-week-plots">
      <WeeklySeries labels={labels} title={active.observed ? observationLabel(active.app, tx) : quantityLabel(active.app, tx)}
        values={active.values.map(row => row?.processed ?? null)} />
      <WeeklySeries labels={labels} title={tx('일평균 UPH', '日均 UPH')} values={active.values.map(row => row?.average_uph ?? null)} />
    </div>
  </section>;
}
