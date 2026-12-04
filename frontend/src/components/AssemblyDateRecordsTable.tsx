import { useMemo, useState } from 'react';
import { useAssemblyReports } from '../hooks/useAssemblyReports';
import { useAssemblyRecordSparklines } from '../hooks/useAssemblyRecordSparklines';
import AssemblyRecordSparkline from './AssemblyRecordSparkline';
import { chooseHistoryScale } from '../domains/assembly/history-deviation';
import { assemblyTableProductivity } from '../domains/assembly/record-sparklines';
import type { AssemblyReport } from '../types/assembly';
import { Dialog } from '@headlessui/react';
import { Button } from './ui/button';
import AssemblyReportForm from './AssemblyReportForm';
import { api } from '../lib/api';
import { toast } from 'react-toastify';
import { useQueryClient } from '@tanstack/react-query';
import dayjs from 'dayjs';
import { useLang } from '../i18n';
import { Tag, Percent, Gauge, ChartNoAxesCombined, ChevronLeft, ChevronRight } from 'lucide-react';
import AssemblyPartAnalysisModal from './AssemblyPartAnalysisModal';
import { assemblyTotalDefects } from '../domains/assembly/record-query';

interface Props {
  date?: string; // Omitted for all-date search.
  search?: string;
  shortfallOnly?: boolean;
  queryPending?: boolean;
  onClearSearch?: () => void;
}

export default function AssemblyDateRecordsTable({ date, search, shortfallOnly = false, queryPending = false, onClearSearch }: Props) {
  const { t, lang } = useLang();
  const [page, setPage] = useState(1);
  const showDate = !date;
  const { data: reportsData, isLoading, isFetching, isPlaceholderData, isError, refetch } = useAssemblyReports(
    { date, search, page, ...(shortfallOnly ? { shortfall_only: true } : {}) }, { keepPreviousData: false, enabled: !queryPending },
  );
  const [detail, setDetail] = useState<AssemblyReport | null>(null);
  const [editing, setEditing] = useState(false);
  const [loadingEdit, setLoadingEdit] = useState(false);
  const [editingData, setEditingData] = useState<AssemblyReport | null>(null);
  const [analysisRecord, setAnalysisRecord] = useState<{ partNo: string; id?: number } | null>(null);
  const queryClient = useQueryClient();

  const SkeletonTable = () => (
    <div className="assembly-records-status" role="status" aria-busy="true">
      <p>{lang === 'zh' ? '正在查询生产记录…' : '생산 기록을 조회하고 있습니다…'}</p>
    </div>
  );

  const safeNumber = (value: unknown): number => {
    if (typeof value === 'number' && Number.isFinite(value)) return value;
    if (typeof value === 'string') {
      const cleaned = value.replace(/%/g, '').trim();
      if (cleaned === '') return 0;
      const parsed = Number(cleaned);
      return Number.isFinite(parsed) ? parsed : 0;
    }
    return 0;
  };

  type EnrichedReport = AssemblyReport & { __totalDefectQty: number; __defectRate: number };

  const enrichedList = useMemo<Array<EnrichedReport>>(() => {
    // Preserve the server's deterministic ordering and page boundary.
    return (reportsData?.results ?? []).map(report => {
      const totalDefectQty = assemblyTotalDefects(report);
      const denominator = safeNumber(report.actual_qty) + totalDefectQty;
      const defectRate = report.defect_rate !== undefined && report.defect_rate !== null
        ? safeNumber(report.defect_rate)
        : denominator > 0 ? Math.round(totalDefectQty / denominator * 1000) / 10 : 0;
      return { ...report, __totalDefectQty: totalDefectQty, __defectRate: defectRate };
    });
  }, [reportsData]);

  const sparklineAnchors = useMemo(() => enrichedList.flatMap(report =>
    typeof report.id === 'number' && Number.isSafeInteger(report.id) && report.id > 0 && report.part_no.trim()
      ? [{ id: report.id, part_no: report.part_no, date: report.date }] : []
  ), [enrichedList]);
  const sparklines = useAssemblyRecordSparklines(sparklineAnchors, !queryPending && !isPlaceholderData && !isError);
  const sparklinesById = useMemo(() => new Map(sparklines.data?.results.map(history => [history.record_id, history]) ?? []), [sparklines.data]);

  const historyScale = useMemo(() => chooseHistoryScale(sparklineAnchors.map(anchor =>
    sparklinesById.get(anchor.id)?.points.map(point => point.uph) ?? []
  )), [sparklineAnchors, sparklinesById]);

  const getTotalDefectQty = assemblyTotalDefects;

  const getDefectRate = (report: AssemblyReport, totalDefectQty: number) => {
    const rateFromServer = safeNumber(report.defect_rate);
    if (report.defect_rate !== undefined && report.defect_rate !== null) return rateFromServer;
    const actualQty = safeNumber((report as any)?.actual_qty);
    const denominator = actualQty + totalDefectQty;
    if (denominator <= 0) return 0;
    return Math.round((totalDefectQty / denominator) * 1000) / 10; // 소수 첫째자리 반올림
  };

  const handleSave = async (data: Partial<AssemblyReport>) => {
    if (!detail) return;
    try {
      await api.patch(`/assembly/reports/${detail.id}/`, data);
      toast.success(t('update_success'));
      queryClient.invalidateQueries({ queryKey: ['assembly-reports'] });
      queryClient.invalidateQueries({ queryKey: ['assembly-reports-summary'] });
      queryClient.invalidateQueries({ queryKey: ['assembly-report-dates'] });
      queryClient.invalidateQueries({ queryKey: ['assembly-record-sparklines'] });
      queryClient.invalidateQueries({ queryKey: ['assembly-daily-performance'] });
      setEditing(false);
      setDetail(null);
    } catch {
      toast.error(t('update_fail'));
    }
  };

  const handleDelete = async () => {
    if (!detail) return;
    if (!confirm(t('confirm_delete'))) return;
    try {
      await api.delete(`/assembly/reports/${detail.id}/`);
      toast.success(t('delete_success'));
      if (page > 1 && enrichedList.length === 1) setPage(page - 1);
      queryClient.invalidateQueries({ queryKey: ['assembly-reports'] });
      queryClient.invalidateQueries({ queryKey: ['assembly-reports-summary'] });
      queryClient.invalidateQueries({ queryKey: ['assembly-report-dates'] });
      queryClient.invalidateQueries({ queryKey: ['assembly-record-sparklines'] });
      queryClient.invalidateQueries({ queryKey: ['assembly-daily-performance'] });
      setDetail(null);
    } catch {
      toast.error(t('delete_fail'));
    }
  };

  const formatDefectInfo = (report: AssemblyReport & { __totalDefectQty?: number }) => {
    const total = report.__totalDefectQty ?? getTotalDefectQty(report);
    if (total === 0) return '0';
    const parts = [] as string[];
    if (report.injection_defect > 0) parts.push(`${t('assembly_injection_defect')}: ${report.injection_defect}`);
    if (report.outsourcing_defect > 0) parts.push(`${t('assembly_outsourcing_defect')}: ${report.outsourcing_defect}`);
    if (report.processing_defect > 0) parts.push(`${t('assembly_processing_defect')}: ${report.processing_defect}`);
    return `${total} (${parts.join(', ')})`;
  };

  // Part No. 클릭 핸들러
  const handlePartNoClick = (report: AssemblyReport, event: React.MouseEvent) => {
    event.stopPropagation(); // Preserve the row's separate details action.
    if (report.part_no.trim()) setAnalysisRecord({ partNo: report.part_no, id: report.id });
  };

  if (queryPending || isLoading || isPlaceholderData) return <SkeletonTable />;
  if (isError) return <div className="assembly-records-status assembly-records-status--error" role="alert"><p>{lang === 'zh' ? '无法加载生产记录。' : '생산 기록을 불러오지 못했습니다.'}</p><Button variant="secondary" onClick={() => refetch()}>{lang === 'zh' ? '重试' : '다시 시도'}</Button>{page > 1 ? <Button variant="secondary" onClick={() => setPage(page - 1)}>{lang === 'zh' ? '上一页' : '이전 페이지'}</Button> : null}</div>;
  if (!enrichedList.length) return <div className="assembly-records-status" role="status"><p>{search ? (lang === 'zh' ? '没有匹配的生产记录。' : '일치하는 생산 기록이 없습니다.') : t('no_data')}</p>{search && onClearSearch ? <Button variant="secondary" onClick={onClearSearch}>{lang === 'zh' ? '清除搜索' : '검색 초기화'}</Button> : null}</div>;

  const count = reportsData?.count ?? enrichedList.length;
  const pageCount = Math.max(1, Math.ceil(count / 100));
  const paginated = count > enrichedList.length;


  const totalPlan = enrichedList.reduce((sum: number, r) => sum + (r.plan_qty || 0), 0);
  const totalActual = enrichedList.reduce((sum: number, r) => sum + (r.actual_qty || 0), 0);
  const totalDefect = enrichedList.reduce((sum: number, r) => sum + (r.__totalDefectQty || 0), 0);
  const achievementRate = totalPlan > 0 ? (totalActual / totalPlan) * 100 : 0;
  const totalDefectRate = totalActual + totalDefect > 0 ? (totalDefect / (totalActual + totalDefect)) * 100 : 0;
  const detailTotalDefectQty = detail ? getTotalDefectQty(detail) : 0;
  const detailDefectRate = detail ? getDefectRate(detail, detailTotalDefectQty) : 0;

  return (
    <>
      <div className="assembly-records-table-scroll" aria-busy={isFetching}>
      <table className="assembly-records-table assembly-records-table--history">
        <colgroup>{showDate && <col style={{ width: '10%' }}/>}{[6.5, 8, 15, 6, 6, 5, 7, 6, 6, 6, 6, 22.5].map((width, index) => <col key={index} style={{ width: `${width * (showDate ? .9 : 1)}%` }}/>)}</colgroup>
        <thead className="bg-[var(--wj-success)] text-[var(--wj-on-accent)]">
          <tr>
            {showDate ? <th className="assembly-records-heading-left">{lang === 'zh' ? '生产日期' : '생산일'}</th> : null}
            <th className="assembly-records-heading-center">{t('assembly_line_no')}</th>
            <th className="assembly-records-heading-left">{t('model')}</th>
            <th className="assembly-records-heading-left">{t('part_no')}</th>
            <th className="px-2 py-1">{t('assembly_plan_qty')}</th>
            <th className="px-2 py-1">{t('assembly_actual_qty')}</th>
            <th className="px-2 py-1">{t('assembly_defect_qty')}</th>
            <th className="px-2 py-1">{t('achievement_rate')}</th>
            <th className="px-2 py-1">{t('defect_rate')}</th>
            <th>{lang === 'zh' ? <>投入<wbr/>人数</> : <>투입<wbr/>인원</>}</th>
            <th className="px-2 py-1">{t('uph')}</th>
            <th title={lang === 'zh' ? '人均每小时产量 = UPH ÷ 投入人数' : '인당 시간당 생산량 = UPH ÷ 투입인원'}>UPPH</th>
            <th className="assembly-records-spark-heading"><span>{lang === 'zh' ? '最近10次 UPH' : '최근 10회 UPH'}<ChartNoAxesCombined size={13} aria-hidden="true"/></span><small>{lang === 'zh' ? `整体均值偏差 ±${historyScale}%` : `전체 평균 대비 ±${historyScale}%`}</small></th>
          </tr>
        </thead>
        <tbody>
          {enrichedList.map((r) => (
            <tr
              key={r.id}
              className="border-t border-[var(--wj-border)] last:border-b-0 hover:bg-[var(--wj-success-bg)] cursor-pointer"
              onClick={() => { setDetail(r); setEditing(false); }}
              tabIndex={0}
              onKeyDown={event => { if (event.target === event.currentTarget && (event.key === 'Enter' || event.key === ' ')) { event.preventDefault(); setDetail(r); setEditing(false); } }}
            >
              {showDate ? <td>{r.date}</td> : null}
              <td className="px-2 py-1 text-center">{r.line_no}</td>
              <td className="px-2 py-1 assembly-records-model" title={r.model}>{r.model}</td>
              <td className="px-2 py-1 text-center"><button type="button" className="assembly-records-part-button" onClick={event => handlePartNoClick(r, event)} aria-label={`${r.part_no} ${lang === 'zh' ? '生产分析' : '생산 분석'}`}><span>{r.part_no}</span><ChartNoAxesCombined size={14} aria-hidden="true" /></button></td>
              <td className="px-2 py-1 text-right">{r.plan_qty?.toLocaleString()}</td>
              <td className="px-2 py-1 text-right">{r.actual_qty?.toLocaleString()}</td>
              <td className="px-2 py-1 text-right" title={formatDefectInfo(r)}>
                {(r.__totalDefectQty || 0).toLocaleString()}
              </td>
              <td className="px-2 py-1 text-right">
                <span className={`${(r.achievement_rate || 0) >= 100 ? 'text-[var(--wj-success)]' : (r.achievement_rate || 0) >= 80 ? 'text-[var(--wj-warning)]' : 'text-[var(--wj-danger)]'}`}>
                  {r.achievement_rate}%
                </span>
              </td>
              <td className="px-2 py-1 text-right">
                <span className={`${(r.__defectRate || 0) <= 2 ? 'text-[var(--wj-success)]' : (r.__defectRate || 0) <= 5 ? 'text-[var(--wj-warning)]' : 'text-[var(--wj-danger)]'}`}>
                  {`${(r.__defectRate || 0).toFixed(1)}%`}
                </span>
              </td>
              <td className="px-2 py-1 text-right">{r.workers ?? '—'}</td>
              <td className="px-2 py-1 text-right assembly-records-productivity">{assemblyTableProductivity(r).uph?.toFixed(1) ?? '—'}</td>
              <td className="px-2 py-1 text-right assembly-records-productivity">{assemblyTableProductivity(r).upph?.toFixed(1) ?? '—'}</td>
              <td className="assembly-records-spark-cell"><AssemblyRecordSparkline scale={historyScale} partNo={r.part_no} history={sparklines.isError ? undefined : sparklinesById.get(r.id ?? 0)} status={sparklines.isError ? 'error' : sparklines.isPending && sparklineAnchors.length > 0 ? 'loading' : 'ready'} lang={lang} onOpen={() => setAnalysisRecord({ partNo: r.part_no, id: r.id })} onRetry={() => { void sparklines.refetch(); }}/></td>
            </tr>
          ))}
        </tbody>
        <tfoot className="bg-[var(--wj-success-bg)] font-semibold">
          <tr>
            <td className="px-2 py-1 text-center" colSpan={showDate ? 4 : 3}>{paginated ? (lang === 'zh' ? '本页合计' : '현재 페이지 합계') : t('sum')}</td>
            <td className="px-2 py-1 text-right">{totalPlan.toLocaleString()}</td>
            <td className="px-2 py-1 text-right">{totalActual.toLocaleString()}</td>
            <td className="px-2 py-1 text-right">{totalDefect.toLocaleString()}</td>
            <td className="px-2 py-1 text-right" colSpan={6}>
              {t('achievement_rate')}: {achievementRate.toFixed(1)}% / {t('defect_rate')}: {totalDefectRate.toFixed(1)}%
            </td>
          </tr>
        </tfoot>
      </table>
      </div>
      <div className="assembly-records-pagination">
        <span>{((page - 1) * 100 + 1).toLocaleString()}–{((page - 1) * 100 + enrichedList.length).toLocaleString()} / {count.toLocaleString()}{lang === 'zh' ? ' 条' : '건'}</span>
        <span className="assembly-records-spark-key">{lang === 'zh' ? '中线：最近10次整体均值 · 早期 → 最新 · Δ：最新值相对整体均值' : '중앙선: 최근 10회 전체 평균 · 과거 → 최신 · Δ: 최신값의 전체 평균 대비'}</span>
        <div><button type="button" disabled={!reportsData?.previous || isFetching} onClick={() => setPage(value => Math.max(1, value - 1))} aria-label={lang === 'zh' ? '上一页' : '이전 페이지'}><ChevronLeft size={17} /></button><span>{page} / {pageCount}</span><button type="button" disabled={!reportsData?.next || isFetching} onClick={() => setPage(value => value + 1)} aria-label={lang === 'zh' ? '下一页' : '다음 페이지'}><ChevronRight size={17} /></button></div>
      </div>

      {detail && (
        <Dialog open={!!detail} onClose={() => setDetail(null)} className="fixed inset-0 z-50 flex items-center justify-center">
          <div className="absolute inset-0 bg-black/40" aria-hidden="true" />
          <Dialog.Panel className="relative bg-[var(--wj-surface-solid)] rounded-lg w-full max-w-5xl p-4 space-y-3 max-h-[80vh] overflow-y-auto text-sm">
            {!editing ? (
              <>
                <Dialog.Title className="text-lg font-bold">
                  {dayjs(detail.date).format('YYYY.MM.DD')} – {detail.line_no} {t('line_unit')}
                </Dialog.Title>
                {/* Header chips */}
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="inline-flex items-center gap-2">
                    {(() => {
                      const s = (detail as any)?.supply_type || '';
                      const label = s === 'JIT' ? 'JIT' : (s === 'CSK' ? 'CSKD' : (s || 'N/A'));
                      return (
                        <span className="px-2 py-1 rounded-full bg-[var(--wj-bg-strong)] text-[var(--wj-accent-strong)] text-xs inline-flex items-center gap-1">
                          <Tag className="w-3 h-3" /> {t('supply_type')}: {label}
                        </span>
                      );
                    })()}
                    <span className="px-2 py-1 rounded-full bg-[var(--wj-surface-solid)] text-[var(--wj-text)] text-xs inline-flex items-center gap-1">
                      {t('report_date')}: {detail.date}
                    </span>
                  </div>
                  <div className="inline-flex items-center gap-2">
                    <span className="px-2 py-1 rounded-md bg-[var(--wj-success-bg)] text-[var(--wj-success)] text-xs inline-flex items-center gap-1">
                      <Percent className="w-3 h-3" /> {t('achievement_rate')}: {detail.achievement_rate}%
                    </span>
                    <span className="px-2 py-1 rounded-md bg-[var(--wj-warning-bg)] text-[var(--wj-warning)] text-xs inline-flex items-center gap-1">
                      <Percent className="w-3 h-3" /> {t('defect_rate')}: {detailDefectRate.toFixed(1)}%
                    </span>
                    <span className="px-2 py-1 rounded-md bg-[var(--wj-surface-muted)] text-[var(--wj-accent-strong)] text-xs inline-flex items-center gap-1">
                      <Gauge className="w-3 h-3" /> {t('uph')}: {assemblyTableProductivity(detail).uph?.toFixed(1) ?? '—'}
                    </span>
                  </div>
                </div>

                {/* Info cards */}
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4 mt-1">
                  <div className="rounded-lg shadow-sm">
                    <div className="px-3 py-2 font-semibold text-[var(--wj-accent-strong)] bg-[var(--wj-bg-strong)]">{t('basic_info')}</div>
                    <div className="grid grid-cols-2 gap-x-3 gap-y-1 px-3 py-2 text-sm">
                      <span className="text-[var(--wj-muted)]">{t('assembly_line_no')}</span><span>{detail.line_no}</span>
                      <span className="text-[var(--wj-muted)]">{t('model')}</span><span>{detail.model}</span>
                      <span className="text-[var(--wj-muted)]">{t('part_no')}</span>
                      <span>
                        <button
                          onClick={(e) => {
                            e.stopPropagation();
                            handlePartNoClick(detail, e);
                          }}
                          className="text-[var(--wj-accent-strong)] hover:text-[var(--wj-accent-strong)] hover:underline font-medium"
                          title={t('part_no_history_tooltip')}
                        >
                          {detail.part_no}
                        </button>
                      </span>
                      <span className="text-[var(--wj-muted)]">{t('supply_type')}</span><span>{(detail as any)?.supply_type || '-'}</span>
                      <span className="text-[var(--wj-muted)]">{t('header_note')}</span><span className="col-span-1">{detail.note || '-'}</span>
                    </div>
                  </div>
                  <div className="rounded-lg shadow-sm">
                    <div className="px-3 py-2 font-semibold text-[var(--wj-success)] bg-[var(--wj-success-bg)]">{t('production_summary')}</div>
                    <div className="grid grid-cols-2 gap-x-3 gap-y-1 px-3 py-2 text-sm">
                      <span className="text-[var(--wj-muted)]">{t('plan_qty_summary')}</span><span className="font-mono text-right">{detail.plan_qty?.toLocaleString()}</span>
                      <span className="text-[var(--wj-muted)]">{t('actual_qty_summary')}</span><span className="font-mono text-right">{detail.actual_qty?.toLocaleString()}</span>
                      <span className="text-[var(--wj-muted)]">{t('injection_defect_summary')}</span><span className="font-mono text-right">{detail.injection_defect?.toLocaleString()}</span>
                      <span className="text-[var(--wj-muted)]">{t('processing_defect_summary')}</span><span className="font-mono text-right">{detail.processing_defect?.toLocaleString()}</span>
                      <span className="text-[var(--wj-muted)]">{t('incoming_defect_summary')}</span><span className="font-mono text-right">{detail.incoming_defect_qty?.toLocaleString()}</span>
                      <span className="text-[var(--wj-muted)]">{t('total_defect_summary')}</span><span className="font-mono text-right">{detailTotalDefectQty.toLocaleString()}</span>
                      <span className="text-[var(--wj-muted)]">{t('total_time_summary')}</span><span className="font-mono text-right">{detail.total_time ? `${detail.total_time}${t('minutes_unit')}` : '-'}</span>
                      <span className="text-[var(--wj-muted)]">{t('operation_time_summary')}</span><span className="font-mono text-right">{detail.operation_time ? `${detail.operation_time}${t('minutes_unit')}` : '-'}</span>
                      <span className="text-[var(--wj-muted)]">{t('idle_time_summary')}</span><span className="font-mono text-right">{detail.idle_time ? `${detail.idle_time}${t('minutes_unit')}` : '-'}</span>
                      <span className="text-[var(--wj-muted)]">{t('workers_summary')}</span><span className="font-mono text-right">{detail.workers}{t('people_unit')}</span>
                      <span className="text-[var(--wj-muted)]">{t('achievement_rate_summary')}</span><span className="font-mono text-right">{detail.achievement_rate}%</span>
                      <span className="text-[var(--wj-muted)]">{t('defect_rate_summary')}</span><span className="font-mono text-right">{detailDefectRate.toFixed(1)}%</span>
                      <span className="text-[var(--wj-muted)]">{t('analysis_metric_uph')}</span><span className="font-mono text-right">{assemblyTableProductivity(detail).uph?.toFixed(1) ?? '—'}</span>
                      <span className="text-[var(--wj-muted)]">{t('analysis_metric_upph')}</span><span className="font-mono text-right">{assemblyTableProductivity(detail).upph?.toFixed(1) ?? '—'}</span>
                    </div>
                  </div>
                </div>

                {/* Defects detail tables - 2열 레이아웃: 왼쪽 사출불량, 오른쪽 가공/외주불량 */}
                <div className="mt-4 grid grid-cols-1 md:grid-cols-2 gap-4">
                  {/* 왼쪽 열: 사출불량 (전체 높이) */}
                  <div className="rounded-lg shadow-sm md:row-span-2">
                    <div className="px-3 py-2 font-semibold text-[var(--wj-warning)] bg-[var(--wj-warning-bg)]">{t('assembly_injection_defect')}</div>
                    <table className="w-full text-sm">
                      <tbody>
                        {(() => {
                          const inc = (detail as any)?.incoming_defects_detail || {};
                          const items = ['scratch', 'black_dot', 'eaten_meat', 'air_mark', 'deform', 'short_shot', 'broken_pillar', 'flow_mark', 'sink_mark', 'whitening', 'other'];
                          return items.map(k => (
                            <tr key={k} className="odd:bg-[var(--wj-surface-solid)]">
                              <td className="px-3 py-1 text-[var(--wj-text)]">{t(`def_${k}`)}</td>
                              <td className="px-3 py-1 text-right font-mono">{Number(inc[k] || 0)}</td>
                            </tr>
                          ));
                        })()}
                        <tr className="bg-[var(--wj-bg-strong)]">
                          <td className="px-3 py-1 font-semibold">{t('sum')}</td>
                          <td className="px-3 py-1 text-right font-mono font-semibold">{(() => {
                            const inc = (detail as any)?.incoming_defects_detail || {};
                            const items = ['scratch', 'black_dot', 'eaten_meat', 'air_mark', 'deform', 'short_shot', 'broken_pillar', 'flow_mark', 'sink_mark', 'whitening', 'other'];
                            return items.reduce((a, k) => a + (Number(inc[k] || 0)), 0);
                          })()}</td>
                        </tr>
                      </tbody>
                    </table>
                  </div>

                  {/* 오른쪽 열 상단: 가공불량 */}
                  <div className="rounded-lg shadow-sm">
                    <div className="px-3 py-2 font-semibold text-[var(--wj-accent-strong)] bg-[var(--wj-bg-strong)]">{t('processing_defect')}</div>
                    <table className="w-full text-sm">
                      <tbody>
                        {(() => {
                          const pr = (detail as any)?.processing_defects_dynamic || [];
                          if (pr.length === 0) {
                            return (
                              <tr>
                                <td className="px-3 py-2 text-center text-[var(--wj-muted)]" colSpan={2}>{t('no_data')}</td>
                              </tr>
                            );
                          }
                          return pr.map((item: any, idx: number) => {
                            const amount = safeNumber(item.quantity);
                            return (
                              <tr key={idx} className="odd:bg-[var(--wj-surface-solid)]">
                                <td className="px-3 py-1 text-[var(--wj-text)]">{item.type ?? item.defect_type ?? '-'}</td>
                                <td className="px-3 py-1 text-right font-mono">{amount.toLocaleString()}</td>
                              </tr>
                            );
                          });
                        })()}
                        {(detail as any)?.processing_defects_dynamic?.length > 0 && (
                          <tr className="bg-[var(--wj-bg-strong)]">
                            <td className="px-3 py-1 font-semibold">{t('sum')}</td>
                            <td className="px-3 py-1 text-right font-mono font-semibold">
                              {((detail as any)?.processing_defects_dynamic || []).reduce((sum: number, item: any) => sum + safeNumber(item.quantity), 0).toLocaleString()}
                            </td>
                          </tr>
                        )}
                      </tbody>
                    </table>
                  </div>

                  {/* 오른쪽 열 하단: 외주불량 */}
                  <div className="rounded-lg shadow-sm">
                    <div className="px-3 py-2 font-semibold text-[var(--wj-accent-strong)] bg-[var(--wj-surface-muted)]">{t('assembly_outsourcing_defect')}</div>
                    <table className="w-full text-sm">
                      <tbody>
                        {(() => {
                          const out = (detail as any)?.outsourcing_defects_dynamic || [];
                          if (out.length === 0) {
                            return (
                              <tr>
                                <td className="px-3 py-2 text-center text-[var(--wj-muted)]" colSpan={2}>{t('no_data')}</td>
                              </tr>
                            );
                          }
                          return out.map((item: any, idx: number) => {
                            const amount = safeNumber(item.quantity);
                            return (
                              <tr key={idx} className="odd:bg-[var(--wj-surface-solid)]">
                                <td className="px-3 py-1 text-[var(--wj-text)]">{item.type ?? item.defect_type ?? '-'}</td>
                                <td className="px-3 py-1 text-right font-mono">{amount.toLocaleString()}</td>
                              </tr>
                            );
                          });
                        })()}
                        {(detail as any)?.outsourcing_defects_dynamic?.length > 0 && (
                          <tr className="bg-[var(--wj-bg-strong)]">
                            <td className="px-3 py-1 font-semibold">{t('sum')}</td>
                            <td className="px-3 py-1 text-right font-mono font-semibold">
                              {((detail as any)?.outsourcing_defects_dynamic || []).reduce((sum: number, item: any) => sum + safeNumber(item.quantity), 0).toLocaleString()}
                            </td>
                          </tr>
                        )}
                      </tbody>
                    </table>
                  </div>
                </div>

                <div className="flex justify-end gap-2">
                  <Button variant="warning" className="font-semibold" onClick={async () => {
                    if (!detail) return;
                    try {
                      setLoadingEdit(true);
                      setEditing(true);
                      const { data } = await api.get(`/assembly/reports/${detail.id}/`);
                      const norm = (v: any, d: any) => (v === null || v === undefined || Number.isNaN(v) ? d : v);
                      setEditingData({
                        ...detail,
                        ...data,
                        plan_qty: norm(data.plan_qty, 0),
                        actual_qty: norm(data.actual_qty, 0),
                        input_qty: norm(data.input_qty, 0),
                        total_time: norm(data.total_time, 0),
                        idle_time: norm(data.idle_time, 0),
                        operation_time: norm(data.operation_time, 0),
                        injection_defect: norm(data.injection_defect, 0),
                        outsourcing_defect: norm(data.outsourcing_defect, 0),
                        processing_defect: norm(data.processing_defect, 0),
                        workers: norm(data.workers, 1),
                        note: data.note || '',
                        line_no: data.line_no || '',
                        model: data.model || '',
                        part_no: data.part_no || '',
                      });
                    } catch (_) {
                      setEditingData(detail);
                    } finally {
                      setLoadingEdit(false);
                    }
                  }}>{t('edit')}</Button>
                  <Button variant="danger" className="font-semibold" onClick={handleDelete}>{t('delete')}</Button>
                  <Button variant="secondary" className="font-semibold" onClick={() => setDetail(null)}>{t('close')}</Button>
                </div>
              </>
            ) : (
              <>
                <Dialog.Title className="text-lg font-bold">
                  {dayjs(detail.date).format('YYYY.MM.DD')} – {detail.line_no} {t('line_unit')} {t('edit')}
                </Dialog.Title>
                {loadingEdit && (
                  <div className="py-10 text-center text-[var(--wj-muted)] text-sm">Loading…</div>
                )}
                {!loadingEdit && (
                  <AssemblyReportForm
                    onSubmit={handleSave}
                    isLoading={false}
                    initialData={editingData || detail}
                    compact
                  />
                )}
                <div className="flex justify-end gap-2">
                  <Button variant="secondary" onClick={() => setEditing(false)}>{t('cancel')}</Button>
                </div>
              </>
            )}
          </Dialog.Panel>
        </Dialog>
      )}

      <AssemblyPartAnalysisModal partNo={analysisRecord?.partNo ?? null} anchorId={analysisRecord?.id} onClose={() => setAnalysisRecord(null)} />
    </>
  );
}
