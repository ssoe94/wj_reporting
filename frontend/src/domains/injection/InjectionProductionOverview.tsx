import { useEffect, useMemo, useRef, useState } from 'react';
import { BarChart3, ClipboardList, RefreshCw, Search, X } from 'lucide-react';
import { useLang } from '@/i18n';
import HistoryDeviationSparkline from '@/components/HistoryDeviationSparkline';
import { normalizeHistoryValue } from '@/components/history-deviation-view';
import { buildHistoryDeviation, chooseHistoryScale, formatHistoryDelta } from '@/domains/assembly/history-deviation';
import { injectionDowntimeReasonLabels } from '@/domains/production/downtime-reasons';
import { parseMachineName, compareMachineNames } from './machine-name';
import type { InjectionOverviewRow, InjectionOverviewRowStatus, InjectionProductionOverview as OverviewData } from './production-overview';
import { overviewNumber as number } from './overview-format';
import InjectionProductionKpis from './InjectionProductionKpis';
import InjectionProductionTrend from './InjectionProductionTrend';

export default function InjectionProductionOverview({ data, onDateChange, onRefresh, refreshing }: {
  data: OverviewData; onDateChange: (date: string) => void; onRefresh: () => void; refreshing: boolean;
}) {
  const { lang } = useLang();
  const tx = (ko: string, zh: string) => lang === 'zh' ? zh : ko;
  const [search, setSearch] = useState('');
  const [attentionOnly, setAttentionOnly] = useState(false);
  const [detail, setDetail] = useState<InjectionOverviewRow | null>(null);
  const dialogRef = useRef<HTMLDialogElement>(null);
  const [compactColumns, setCompactColumns] = useState(() => window.matchMedia('(max-width: 1600px)').matches);
  useEffect(() => {
    const query = window.matchMedia('(max-width: 1600px)');
    const update = () => setCompactColumns(query.matches);
    query.addEventListener('change', update);
    return () => query.removeEventListener('change', update);
  }, []);
  useEffect(() => {
    if (detail && !dialogRef.current?.open) dialogRef.current?.showModal();
    if (!detail) dialogRef.current?.close();
  }, [detail]);
  const groups = useMemo(() => {
    const term = search.trim().toLocaleLowerCase();
    return [...data.machines].sort((a, b) => compareMachineNames(a.machine_name, b.machine_name))
      .map(machine => ({ ...machine, visible: machine.rows.filter(row => (!attentionOnly || row.status === 'delayed' || row.status === 'shortfall')
        && (!term || `${row.part_no} ${row.model_name ?? ''}`.toLocaleLowerCase().includes(term))).sort((a, b) => a.sequence - b.sequence || a.plan_id - b.plan_id) }))
      .filter(machine => machine.visible.length > 0 || (!term && !attentionOnly && !machine.rows.length));
  }, [data.machines, search, attentionOnly]);
  const visibleRows = groups.flatMap(group => group.visible);
  const visibleParts = [...new Set(visibleRows.map(row => row.part_no))];
  const scale = chooseHistoryScale(visibleParts.map(part => (data.part_histories[part] ?? []).map(point => normalizeHistoryValue(point.ct, 'positive'))));
  const pendingHistories = new Set(data.history_pending ?? []);
  const detailHistory = detail ? data.part_histories[detail.part_no] ?? [] : [];
  const detailPending = detail !== null && pendingHistories.has(detail.part_no);
  const detailDeviation = buildHistoryDeviation(detailHistory.map(point => normalizeHistoryValue(point.ct, 'positive')), scale);
  const statusText: Record<InjectionOverviewRowStatus, string> = {
    complete: tx('완료', '完成'), running: tx('진행', '进行'), waiting: tx('대기', '等待'),
    delayed: tx('지연', '落后'), shortfall: tx('미달', '未达'), unavailable: tx('—', '—'),
  };
  const machineText = { running: tx('가동', '开机'), stopped: tx('정지', '停机'), no_plan: tx('계획 없음', '无计划') };
  const issueLabel = data.scope.is_closed ? tx('미달', '未达') : tx('지연', '进度落后');
  const reasonLabel = (code: string) => injectionDowntimeReasonLabels[code as keyof typeof injectionDowntimeReasonLabels]?.[lang] ?? code;
  const historyPeriod = tx('최근 120일 중 최근 10회', '最近120天内最近10次');
  const historyPendingLabel = tx('이력 준비 중', '历史记录准备中');
  const standardTitle = (source: InjectionOverviewRow['standard_source']) => {
    if (source === 'machine_part_registered') return tx('등록값(승인 전)', '登记值（待审批）');
    if (source === 'part_fallback_approved' || source === 'part_fallback') return tx('동일 Part의 다른 설비 승인 기준', '同品号其他设备的已审批基准');
    if (source === 'machine_part_approved' || source === 'machine_part') return tx('동일 설비 · Part 승인 기준', '同设备、品号的已审批基准');
    return undefined;
  };
  return <div className="ipo-overview">
    <InjectionProductionKpis data={data} attentionOnly={attentionOnly} onAttentionToggle={() => setAttentionOnly(!attentionOnly)} />
    <InjectionProductionTrend points={data.trend} onDateChange={onDateChange} />
    <section className="ipo-records" aria-label={tx('설비별 Part 생산계획', '设备品号生产计划')}>
      <div className="ipo-records-tools"><h2><ClipboardList size={19} />{tx('설비 × Part 생산 현황', '设备 × 品号生产现况')} <small>{groups.length}{tx('대', '台')} · {visibleRows.length}{tx('계획', '计划')}</small></h2>
        <div className="ipo-search"><Search size={15} /><input aria-label={tx('Part No. 또는 모델 검색', '搜索品号或型号')} placeholder={tx('Part No. · 모델 검색', '搜索品号、型号')} value={search} onChange={event => setSearch(event.target.value)} />{search && <button type="button" aria-label={tx('검색 지우기', '清除搜索')} onClick={() => setSearch('')}><X size={14} /></button>}</div>
        <button type="button" className="ipo-refresh" onClick={onRefresh} disabled={refreshing} title={tx('자료 새로고침', '刷新数据')} aria-label={tx('자료 새로고침', '刷新数据')}><RefreshCw size={15} /></button></div>
      <div className="ipo-table-caption"><span>{tx('생산계획의 설비 · 순번 순', '按生产计划设备、顺序排列')}{attentionOnly && <button type="button" onClick={() => setAttentionOnly(false)}>{issueLabel} Part{tx('만', '')} <X size={12} /></button>}</span><small>{tx('실측 C/T', '实测C/T')} · {historyPeriod} · {tx('전체 평균 대비', '整体均值偏差')} ±{scale}%</small></div>
      <table className="ipo-table"><colgroup><col className="c-seq" /><col className="c-part" /><col className="c-model" /><col className="c-cavity" /><col className="c-plan" /><col className="c-actual" /><col className="c-rate" /><col className="c-ctref" /><col className="c-ctactual" /><col className="c-status" /><col className="c-history" /></colgroup>
        <thead><tr><th>{tx('순번', '顺序')}</th><th className="part-heading">Part No.</th><th className="model-column">{tx('모델', '型号')}</th><th className="cavity-column">Cavity</th><th>{tx('계획', '计划')}</th><th>{tx('관측 실적', '观测实绩')}</th><th>{tx('달성률', '达成率')}</th><th>{tx('기준 C/T', '基准C/T')}</th><th>{tx('실측 C/T', '实测C/T')}</th><th>{tx('상태', '状态')}</th><th className="history-heading">{tx('최근 10회 C/T', '最近10次C/T')} <small>{tx('전체 평균 대비', '整体均值偏差')} ±{scale}%</small></th></tr></thead>
        {groups.map(group => <tbody key={group.machine_no}>
          <tr className="ipo-machine-group"><th colSpan={compactColumns ? 9 : 11}><div><span><span className={`ipo-dot ${group.observed_qty === null ? 'no_plan' : group.state}`} /><b>{parseMachineName(group.machine_name, lang).label}</b><span className={`ipo-machine-state ${group.observed_qty === null ? 'no_plan' : group.state}`}>{group.observed_qty === null ? tx('MES 데이터 없음', '无MES数据') : machineText[group.state]}</span>
            <span className="ipo-runtime" title={tx(`미수집 ${number(group.missing_minutes, lang)}분 제외`, `排除未采集${number(group.missing_minutes, lang)}分钟`)}>{tx('가동률', '开机率')} <b>{number(group.utilization, lang, 1)}{group.utilization === null ? '' : '%'}</b> · {tx('비가동', '停机')} {number(group.idle_minutes === null ? null : group.idle_minutes / 60, lang, 1)}{group.idle_minutes === null ? '' : 'h'}<span className="ipo-reasons">{group.top_reasons.map(reason => `${reasonLabel(reason.code)} ${number(reason.minutes, lang)}${tx('분', '分钟')}`).join(' · ')}</span></span></span>
            <span className="ipo-machine-totals">{tx('계획', '计划')} <b>{number(group.planned_qty, lang)}</b><i>/</i>{tx('관측', '观测')} <b>{number(group.observed_qty, lang)}</b><i>/</i>{tx('달성', '达成')} <b>{number(group.achievement, lang, 1)}{group.achievement === null ? '' : '%'}</b></span></div></th></tr>
          {group.visible.map(row => <tr className="ipo-plan-row" key={row.plan_id}>
            <td data-label={tx('순번', '顺序')} className="sequence-cell">{row.sequence}</td>
            <td data-label="Part No." className="part-cell"><button type="button" onClick={() => setDetail(row)} title={tx(`${parseMachineName(group.machine_name, lang).label} · ${row.part_no} 분석`, `${parseMachineName(group.machine_name, lang).label} · ${row.part_no}分析`)}>{row.part_no || '—'}<BarChart3 size={13} /></button><span className="ipo-part-secondary">{row.model_name || '—'} · {number(row.cavity, lang)} Cavity</span></td>
            <td data-label={tx('모델', '型号')} className="model-column" title={row.model_name ?? ''}>{row.model_name || '—'}</td><td data-label="Cavity" className="cavity-column">{number(row.cavity, lang)}</td>
            <td data-label={tx('계획', '计划')}>{number(row.planned_qty, lang)}</td><td data-label={tx('관측 실적', '观测实绩')} className="actual-cell">{number(row.observed_qty, lang)}</td>
            <td data-label={tx('달성률', '达成率')}><div className={`ipo-achievement ${row.status === 'shortfall' || row.status === 'delayed' ? 'warn' : ''}`}><span><i style={{ width: `${Math.max(0, Math.min(100, row.achievement ?? 0))}%` }} /></span><b>{number(row.achievement, lang, 1)}{row.achievement === null ? '' : '%'}</b></div></td>
            <td data-label={tx('기준 C/T', '基准C/T')} title={standardTitle(row.standard_source)}><span>{number(row.standard_ct, lang, 1)}<span className="ipo-unit">{row.standard_ct === null ? '' : 's'}</span></span></td>
            <td data-label={tx('실측 C/T', '实测C/T')} className="ct-cell"><span>{number(row.actual_ct, lang, 1)}<span className="ipo-unit">{row.actual_ct === null ? '' : 's'}</span></span><small title={tx('기준 C/T 대비', '与基准C/T相比')} className={row.ct_delta_pct !== null && row.ct_delta_pct >= 5 ? 'warn' : row.ct_delta_pct !== null && row.ct_delta_pct <= -5 ? 'good' : ''}>{row.ct_delta_pct === null ? '' : formatHistoryDelta(row.ct_delta_pct)}</small></td>
            <td data-label={tx('상태', '状态')} className="status-cell"><span className={`ipo-status ${row.status}`}>{statusText[row.status]}</span></td>
            <td className="history-cell" data-label={tx('최근 10회 C/T', '最近10次C/T')}>{pendingHistories.has(row.part_no) ? <button type="button" className="assembly-row-spark" aria-haspopup="dialog" aria-label={`${row.part_no} · ${historyPendingLabel}`} onClick={() => setDetail(row)}><span className="assembly-spark-pending">{historyPendingLabel}</span></button> : <HistoryDeviationSparkline partNo={row.part_no} points={(data.part_histories[row.part_no] ?? []).map(point => ({ id: point.date, date: point.date, contextLabel: tx('동일 Part · 설비 통합', '同品号 · 汇总各设备'), value: point.ct }))} scale={scale} lang={lang} onOpen={() => setDetail(row)} metricLabel={tx('실측 C/T', '实测C/T')} unit="s" colorDirection="lower-is-better" valuePolicy="positive" periodLabel={historyPeriod} directionLabel={tx('위: 느려짐 · 아래: 빨라짐', '上：变慢 · 下：变快')} />}</td>
          </tr>)}
          {!group.rows.length && <tr className="ipo-unplanned"><td colSpan={compactColumns ? 9 : 11}>{tx('등록된 생산계획이 없습니다.', '暂无已登记的生产计划。')}</td></tr>}
        </tbody>)}
      </table>
      {!groups.length && <p className="ipo-no-results">{tx('조건에 맞는 생산계획이 없습니다.', '没有符合条件的生产计划。')}{(search || attentionOnly) && <button type="button" onClick={() => { setSearch(''); setAttentionOnly(false); }}>{tx('필터 초기화', '重置筛选')}</button>}</p>}
      <div className="ipo-records-foot"><span>{visibleRows.length}{tx('개 계획', '个计划')} · {groups.length}{tx('대', '台')}</span><span>{tx('중앙선 = 실측 C/T 전체 평균 · 위: 느려짐 / 아래: 빨라짐 · 과거 → 최신 · Δ = 최근값 / 전체 평균 − 1', '中线 = 实测C/T整体均值 · 上：变慢 / 下：变快 · 早期 → 最新 · Δ = 最近值 / 整体均值 − 1')}</span></div>
    </section>
    <dialog ref={dialogRef} className="ipo-detail" aria-labelledby="ipo-detail-title" onCancel={() => setDetail(null)} onClick={event => { if (event.target === event.currentTarget) setDetail(null); }}><header><div><small>{tx('Part 생산 이력', '品号生产记录')}</small><h2 id="ipo-detail-title">{detail?.part_no}</h2></div><button type="button" aria-label={tx('분석 닫기', '关闭分析')} onClick={() => setDetail(null)}><X size={20} /></button></header>
      {detailPending ? <p>{data.scope.date} · {historyPeriod}</p> : <p>{data.scope.date} {tx('이전 120일 중 최근', '之前120天内最近')} {detailHistory.length}{tx('개 생산일 · 설비 통합 · 실측 C/T 전체 평균', '个生产日 · 汇总各设备 · 实测C/T整体均值')} {number(detailDeviation.average, lang, 1)}{detailDeviation.average === null ? '' : 's'}</p>}
      {detailPending ? <p className="ipo-detail-empty">{historyPendingLabel}</p> : detailHistory.length ? <table><thead><tr><th>{tx('생산일', '生产日')}</th><th>{tx('실측 C/T', '实测C/T')}</th><th>{tx('전체 평균 대비', '整体均值偏差')}</th></tr></thead><tbody>{detailHistory.map((point, index) => { const deviation = detailDeviation.points[index].deviation; return <tr key={point.date}><td>{point.date}</td><td>{number(normalizeHistoryValue(point.ct, 'positive'), lang, 1)}{normalizeHistoryValue(point.ct, 'positive') === null ? '' : 's'}</td><td className={deviation === null || Math.abs(deviation) < .05 ? 'neutral' : deviation > 0 ? 'warn' : 'good'}>{formatHistoryDelta(deviation)}</td></tr>; })}</tbody></table> : <p className="ipo-detail-empty">{tx('선택일 이전 120일 안에 생산 이력이 없습니다.', '所选日期之前120天内暂无生产记录。')}</p>}
    </dialog>
  </div>;
}
