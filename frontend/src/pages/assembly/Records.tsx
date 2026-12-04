
import { useEffect, useState } from 'react';
import { useLocation } from 'react-router-dom';
import { Popover } from '@headlessui/react';
import { toast } from 'react-toastify';
import { Button } from '../../components/ui/button';
import { useExportAssemblyReports, useAssemblyReportDates } from '../../hooks/useAssemblyReports';
import api from '../../lib/api';
import AssemblyProdCalendar from '../../components/AssemblyProdCalendar';
import AssemblyDateRecordsTable from '../../components/AssemblyDateRecordsTable';
import AssemblyTrendChart from '../../components/AssemblyTrendChart';
import AssemblySummaryPage from './Summary';
import { CalendarDays, CalendarSearch, ChevronDown, ChevronUp, DownloadCloud, FileUp, ListChecks, Search, X } from 'lucide-react';
import { useLang } from '../../i18n';
import { assemblyRecordFilters, assemblyRecordScopeKey } from '../../domains/assembly/record-query';
import '../../styles/assembly-records.css';

export default function AssemblyRecordsPage() {
  const [selectedDate, setSelectedDate] = useState<string | null>(null);
  const [searchInput, setSearchInput] = useState('');
  const [search, setSearch] = useState('');
  const [selectedOnly, setSelectedOnly] = useState(false);
  const [showOverview, setShowOverview] = useState(true);
  const [shortfallOnly, setShortfallOnly] = useState(false);
  const exportMutation = useExportAssemblyReports();
  const { data: reportDates = [], isLoading: isDatesLoading, isError: isDatesError, refetch: refetchDates } = useAssemblyReportDates();
  const { t, lang } = useLang();
  const location = useLocation();
  const filters = assemblyRecordFilters(selectedDate, search, selectedOnly, shortfallOnly);
  const queryPending = searchInput.trim() !== search;
  const searching = Boolean(searchInput.trim());
  const globalSearch = Boolean(search) && !selectedOnly && !shortfallOnly;

  useEffect(() => {
    const timer = window.setTimeout(() => setSearch(searchInput.trim()), 250);
    return () => window.clearTimeout(timer);
  }, [searchInput]);

  useEffect(() => { setShortfallOnly(false); }, [selectedDate]);

  const clearSearch = () => {
    setSearchInput('');
    setSearch('');
  };

  useEffect(() => {
    const params = new URLSearchParams(location.search);
    const d = params.get('date');
    if (d) {
      setSelectedDate(d);
    }
  }, [location.search]);

  useEffect(() => {
    if (!selectedDate && reportDates.length > 0) {
      setSelectedDate(reportDates[0]);
    }
  }, [reportDates, selectedDate]);

  useEffect(() => {
    if (selectedDate && reportDates.length > 0 && !reportDates.includes(selectedDate)) {
      setSelectedDate(reportDates[0]);
    }
  }, [reportDates, selectedDate]);

  const handleExport = async () => {
    try {
      await exportMutation.mutateAsync(filters);
      toast.success(t('csv_download_success'));
    } catch (_error) {
      toast.error(t('csv_export_fail'));
    }
  };

  // CSV 업로드 기능
  const handleCsvUpload = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    if (!file) return;

    const formData = new FormData();
    formData.append('file', file);

    try {
      const { data } = await api.post('/assembly/reports/bulk-import/', formData, {
        headers: { 'Content-Type': 'multipart/form-data' },
      });

      toast.success(t('csv_upload_success', { created: data.created, skipped: data.skipped, errors: data.errors }));
      // 데이터 새로고침을 위해 쿼리 무효화
      window.location.reload();
    } catch (err: any) {
      console.error('CSV upload error:', err);
      if (err.response?.data?.detail) {
        toast.error(`${t('csv_upload_fail')}: ${err.response.data.detail}`);
      } else if (err.response?.status) {
        toast.error(`${t('csv_upload_fail')}: HTTP ${err.response.status}`);
      } else {
        toast.error(`${t('csv_upload_fail')}: ${t('network_error')}`);
      }
    } finally {
      // 파일 입력 초기화
      event.target.value = '';
    }
  };


  return (
    <div className="assembly-records-section assembly-records-section--searchable">
      <div className="assembly-records-controls">
        <h1>{lang === 'zh' ? '加工生产' : '가공 생산'}<span>{lang === 'zh' ? '生产记录' : '생산 기록'}</span></h1>
        <div className="assembly-records-date-actions">
          <Popover className="assembly-records-date-picker">
            {({ close }) => <>
              <Popover.Button disabled={!reportDates.length} className="assembly-records-date-button">
                <CalendarDays size={15} aria-hidden="true" />
                {selectedDate || (lang === 'zh' ? '选择日期' : '날짜 선택')}<ChevronDown size={14} aria-hidden="true" />
              </Popover.Button>
              <Popover.Panel className="assembly-records-date-popover" focus>
                <AssemblyProdCalendar selected={selectedDate} availableDates={reportDates} onSelect={date => { setSelectedDate(date); close(); }} />
              </Popover.Panel>
            </>}
          </Popover>
          <button type="button" disabled={!reportDates.length || selectedDate === reportDates[0]} onClick={() => setSelectedDate(reportDates[0])}>{lang === 'zh' ? '最新记录' : '최신 기록'}</button>
          <button type="button" aria-expanded={showOverview} aria-controls="assembly-records-overview" onClick={() => setShowOverview(value => !value)}>
            {showOverview ? <ChevronUp size={15} aria-hidden="true" /> : <ChevronDown size={15} aria-hidden="true" />}
            {showOverview ? (lang === 'zh' ? '收起趋势' : '추이 접기') : (lang === 'zh' ? '展开趋势' : '추이 보기')}
          </button>
        </div>
      </div>
      {isDatesError && !reportDates.length ? <div className="assembly-records-date-error" role="alert"><span>{lang === 'zh' ? '无法加载生产记录日期。' : '생산 기록 날짜를 불러오지 못했습니다.'}</span><button type="button" onClick={() => refetchDates()}>{lang === 'zh' ? '重试' : '다시 시도'}</button></div> : null}
      <AssemblySummaryPage date={selectedDate} active={shortfallOnly} onShortfall={() => setShortfallOnly(value => !value)} />
      {showOverview ? <div className="assembly-records-overview" id="assembly-records-overview">
        <AssemblyTrendChart selectedDate={selectedDate} onSelectDate={setSelectedDate} globalSearch={globalSearch} />
      </div> : null}
      <div id="records" className="assembly-records-section__heading">
        <div className="assembly-records-section__intro">
          <span className="assembly-records-section__icon" aria-hidden="true">
            <ListChecks />
          </span>
          <div>
            <h2>{lang === 'zh' ? '生产记录查询' : '생산 기록 조회'}</h2>
          </div>
        </div>

        <form className="assembly-records-search" role="search" onSubmit={event => { event.preventDefault(); setSearch(searchInput.trim()); }}>
          <Search aria-hidden="true" />
          <input
            type="search"
            aria-label={lang === 'zh' ? '综合搜索生产记录' : '생산 기록 통합 검색'}
            placeholder={lang === 'zh' ? '品号、型号、产线、备注' : '품번, 모델, 라인, 비고 검색'}
            value={searchInput}
            maxLength={200}
            onChange={event => setSearchInput(event.target.value)}
            onKeyDown={event => { if (event.key === 'Escape') clearSearch(); }}
          />
          {searchInput ? <button type="button" onClick={clearSearch} aria-label={lang === 'zh' ? '清除搜索' : '검색어 지우기'}><X size={16} /></button> : null}
        </form>

        <div className="assembly-records-actions">
          <input
            id="csvFile"
            type="file"
            accept=".csv,text/csv"
            className="hidden"
            onChange={handleCsvUpload}
          />
          <Button
            size="sm"
            variant="ghost"
            onClick={() => document.getElementById('csvFile')?.click()}
          >
            <FileUp className="h-4 w-4" />
            {t('csv_upload')}
          </Button>
          <Button size="sm" className="gap-2" onClick={handleExport} disabled={exportMutation.isPending || queryPending || (!selectedDate && !search)}>
            <DownloadCloud className="h-4 w-4" />
            {exportMutation.isPending ? t('exporting') : t('csv_save')}
          </Button>
        </div>
      </div>

      <div className="assembly-records-layout">
        <section className="assembly-records-panel" aria-live="polite">
          <div className="assembly-records-panel__header">
            <div>
              <span>{globalSearch ? (lang === 'zh' ? '全部日期' : '전체 기간') : (lang === 'zh' ? '选择日期' : '선택 기준일')}</span>
              <h3>{globalSearch ? (lang === 'zh' ? '综合搜索结果' : '통합 검색 결과') : (selectedDate || '-')}</h3>
              {search ? <span className="assembly-records-search-term" title={search}>“{search}”</span> : null}
            </div>
            {shortfallOnly && <button type="button" className="assembly-records-filter-chip" onClick={() => setShortfallOnly(false)}>{lang === 'zh' ? '未达品号' : '미달 품번'}<X size={14}/></button>}
            {searching ? <label className="assembly-records-scope"><input type="checkbox" checked={selectedOnly || shortfallOnly} disabled={!selectedDate || shortfallOnly} onChange={event => setSelectedOnly(event.target.checked)} />{lang === 'zh' ? '仅所选日期' : '선택일만 검색'}</label> : <strong>{lang === 'zh' ? '点击品号查看分析' : '품번 클릭 · 생산 분석'}</strong>}
          </div>
          <div className="assembly-records-panel__body">
            {selectedDate || search ? (
              <AssemblyDateRecordsTable
                key={assemblyRecordScopeKey(filters)}
                date={filters.date}
                search={filters.search}
                shortfallOnly={filters.shortfall_only}
                queryPending={queryPending}
                onClearSearch={clearSearch}
              />
            ) : (
              <div className="assembly-records-empty">
                <CalendarSearch aria-hidden="true" />
                <strong>{isDatesLoading ? t('loading_dates') : t('select_date_guide')}</strong>
                <p>
                  {lang === 'zh'
                    ? '从日历中选择有记录的日期。'
                    : '달력에서 기록이 있는 날짜를 선택하세요.'}
                </p>
              </div>
            )}
          </div>
        </section>

      </div>
    </div>
  );
} 
