import { useRef, useState } from 'react';
import { RefreshCw, SlidersHorizontal } from 'lucide-react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { useAuth } from '@/contexts/AuthContext';
import { useLang } from '@/i18n';
import { useShanghaiBusinessDate } from '@/shared/hooks/useShanghaiBusinessDate';
import { fieldDailySummary, fieldExceptions, fieldOverview } from '@/domains/field-monitoring/api';
import { dailySummaryRecordFilters, type RecordScope } from '@/domains/field-monitoring/daily-summary';
import type { FieldDailyRow } from '@/domains/field-monitoring/daily-summary';
import { exceptionRecordFilters, filterFieldOverviewStations } from '@/domains/field-monitoring/model';
import type { FieldException, FieldFilters } from '@/domains/field-monitoring/model';
import { formatFieldTime } from '@/domains/field-monitoring/labels';
import FieldStationAdmin from './FieldStationAdmin';
import FieldStationSummaryNav from './FieldStationSummaryNav';
import {
  FieldExceptionsView, FieldLoadError, FieldNotice, FieldRecordsView, FieldStationSelect, panelClass, selectClass,
} from './FieldMonitoringViews';

type Tab = 'overview' | 'exceptions' | 'records' | 'stations';

function FieldMonitoringWorkspace({ authSessionId, superuser }: {
  authSessionId: string | null;
  superuser: boolean;
}) {
  const { lang, t } = useLang();
  const tx = (ko: string, zh: string) => lang === 'zh' ? zh : ko;
  const currentDay = useShanghaiBusinessDate();
  const [selectedDay, setSelectedDay] = useState('');
  const [station, setStation] = useState('');
  const [process, setProcess] = useState('');
  const [line, setLine] = useState('');
  const [tab, setTab] = useState<Tab>('overview');
  const [recordFilters, setRecordFilters] = useState<FieldFilters | null>(null);
  const [recordFormRevision, setRecordFormRevision] = useState(0);
  const [filtersOpen, setFiltersOpen] = useState(false);
  const filterCount = [station, process, line].filter(Boolean).length;
  const recordsTab = useRef<HTMLButtonElement>(null);
  const businessDate = selectedDay || currentDay;
  const scope = { business_date: businessDate, ...(station && { station }) };
  const scopeVisible = tab === 'overview' || tab === 'exceptions';
  const dailyScope = { day: businessDate, ...(station && { station }), ...(process && { process }), ...(line && { line }) };
  const queryClient = useQueryClient();
  const daily = useQuery({
    queryKey: ['field-monitoring', authSessionId, 'daily-summary', dailyScope],
    queryFn: ({ signal }) => fieldDailySummary(dailyScope, { authSessionId, signal }),
    enabled: tab === 'overview',
    retry: false,
    refetchInterval: tab === 'overview' ? 60_000 : false,
    refetchOnWindowFocus: tab === 'overview' ? 'always' : false,
    refetchOnReconnect: tab === 'overview' ? 'always' : false,
  });
  const overview = useQuery({
    queryKey: ['field-monitoring', authSessionId, 'overview', businessDate],
    queryFn: ({ signal }) => fieldOverview({ business_date: businessDate }, { authSessionId, signal }),
    enabled: tab !== 'stations',
    retry: false,
    refetchInterval: tab === 'overview' ? 30_000 : false,
    refetchOnWindowFocus: tab === 'overview' ? 'always' : false,
    refetchOnReconnect: tab === 'overview' ? 'always' : false,
  });
  const exceptions = useQuery({
    queryKey: ['field-monitoring', authSessionId, 'exceptions', scope],
    queryFn: ({ signal }) => fieldExceptions(scope, { authSessionId, signal }),
    enabled: tab === 'exceptions',
    retry: false,
    refetchInterval: tab === 'exceptions' ? 60_000 : false,
  });
  const overviewStations = overview.data?.stations ?? [];
  const filteredStations = filterFieldOverviewStations(overviewStations, { station, process, line });
  const statusAvailable = Boolean(overview.data) && !overview.isError && !overview.isPaused;
  const dailyAvailable = !daily.isError && !daily.isPaused;
  const updating = tab === 'overview' ? daily.isFetching || overview.isFetching : exceptions.isFetching;
  const stationOptions = overview.data ? overviewStations
    : [...new Map((daily.data?.rows ?? []).map(row => [row.station_id, row])).values()];
  const tabs: { id: Tab; label: string }[] = [
    { id: 'overview', label: tx('현황', '状态总览') },
    { id: 'exceptions', label: tx('예외', '异常') },
    { id: 'records', label: tx('기록 검색', '记录查询') },
  ];
  if (superuser) tabs.push({ id: 'stations', label: tx('현장 PC 관리', '现场电脑管理') });

  function changeTab(next: Tab) {
    if (tab === next) return;
    if (next === 'overview' && tab !== 'stations' && overview.data) void overview.refetch();
    if (next === 'records' && recordFilters === null) {
      setRecordFilters({ from: businessDate, to: businessDate, station });
    }
    setTab(next);
  }

  function clearFilters() {
    setStation('');
    setProcess('');
    setLine('');
    setRecordFilters(null);
  }

  function dailySearch(row: FieldDailyRow, scope?: RecordScope) {
    setRecordFilters(dailySummaryRecordFilters(daily.data?.business_date ?? businessDate, row, scope));
    setRecordFormRevision(value => value + 1);
    setTab('records');
    recordsTab.current?.focus();
  }

  function exceptionSearch(row: FieldException) {
    setRecordFilters(exceptionRecordFilters(businessDate, row.station_id, row.filters));
    setRecordFormRevision(value => value + 1);
    setTab('records');
    recordsTab.current?.focus();
  }

  return <div className={`mx-auto grid w-full min-w-0 gap-3 px-4 py-4 text-[var(--wj-text)] md:px-6 ${tab === 'overview' ? 'max-w-[1680px]' : 'max-w-[1440px]'}`}>
    <header className="field-monitor-heading">
      <h1 className="text-2xl font-semibold">{t('nav_quality_field_monitoring')}</h1>
      <nav aria-label={tx('현장 검사 모니터링 화면', '现场检验监控视图')} className="flex flex-wrap gap-1.5">
        {tabs.map(item => <Button key={item.id} type="button" ref={item.id === 'records' ? recordsTab : undefined}
          variant={tab === item.id ? 'primary' : 'secondary'} aria-pressed={tab === item.id}
          onClick={() => changeTab(item.id)}>{item.label}</Button>)}
      </nav>
    </header>
    {scopeVisible && <div className="field-monitor-filters">
      <label className="field-monitor-date">
        <span>{tx('업무일 (상하이 08:00)', '业务日 (上海 08:00)')}</span>
        <Input className="min-h-10" type="date" value={businessDate}
          onChange={event => { setSelectedDay(event.target.value); setRecordFilters(null); }} />
      </label>
      {selectedDay && <Button type="button" variant="secondary"
        onClick={() => { setSelectedDay(''); setRecordFilters(null); }}>{tx('현재 업무일', '当前业务日')}</Button>}
      {tab === 'overview'
        ? <Button type="button" variant="secondary" aria-expanded={filtersOpen} aria-controls="field-monitor-scope"
          onClick={() => setFiltersOpen(value => !value)}>
          <SlidersHorizontal aria-hidden="true" size={16} /> {tx('필터', '筛选')}{filterCount > 0 && ` (${filterCount})`}
        </Button>
        : <FieldStationSelect stations={stationOptions} value={station}
          onChange={value => { setStation(value); setRecordFilters(null); }} tx={tx} />}
      <Button type="button" variant="secondary" disabled={updating} onClick={() => {
        if (tab === 'overview') void Promise.all([
          overview.refetch(), daily.refetch(),
          queryClient.invalidateQueries({ queryKey: ['field-monitoring', authSessionId, 'daily-trend'] }),
        ]);
        else void exceptions.refetch();
      }}><RefreshCw aria-hidden="true" size={16} /> {tx('새로고침', '刷新')}</Button>
      {tab === 'overview' && statusAvailable && <span className="field-monitor-time">
        {tx('상태 조회', '状态更新')} {formatFieldTime(new Date(overview.dataUpdatedAt).toISOString()).slice(11)}
        {' · '}{tx('30초마다 갱신', '每 30 秒刷新')}
      </span>}
    </div>}
    {tab === 'overview' && <div id="field-monitor-scope" hidden={!filtersOpen}>
      {filtersOpen && <div className={`${panelClass} grid grid-cols-1 items-end gap-3 p-3 sm:grid-cols-2 xl:grid-cols-[minmax(0,18rem)_auto_auto_auto] sm:justify-start`}>
        <FieldStationSelect stations={stationOptions} value={station}
          onChange={value => { setStation(value); setRecordFilters(null); }} tx={tx} />
        <label className="block min-w-0 text-sm">
          <span className="mb-1 block font-medium">{tx('공정', '工序')}</span>
          <select className={selectClass} value={process} onChange={event => { setProcess(event.target.value); setLine(''); }}>
            <option value="">{tx('전체 공정', '全部工序')}</option>
            <option value="injection">{tx('사출', '注塑')}</option>
            <option value="assembly">{tx('조립', '组装')}</option>
          </select>
        </label>
        <label className="block min-w-0 text-sm">
          <span className="mb-1 block font-medium">{tx('조립 라인', '组装线')}</span>
          <select className={selectClass} value={line} disabled={process === 'injection'} onChange={event => setLine(event.target.value)}>
            <option value="">{tx('전체 라인', '全部线别')}</option>
            {['A', 'B', 'C', 'D'].map(value => <option key={value} value={value}>{value}</option>)}
          </select>
        </label>
        <Button type="button" variant="secondary" disabled={!filterCount} onClick={clearFilters}>{tx('필터 초기화', '清除筛选')}</Button>
      </div>}
    </div>}
    {tab !== 'stations' && (overview.isError || overview.isPaused) && <FieldLoadError tx={tx} retry={() => void overview.refetch()}
      message={tx('현재 PC·장치 상태를 확인할 수 없습니다.', '无法确认当前电脑与设备状态。')} />}
    {tab === 'overview' && (overview.isLoading || daily.isLoading) && <FieldNotice>{tx('현황과 하루 실적을 불러오는 중입니다.', '正在加载状态与当日实绩。')}</FieldNotice>}
    {tab === 'overview' && !dailyAvailable && <FieldLoadError tx={tx} retry={() => void daily.refetch()}
      message={tx('하루 실적을 불러오지 못했습니다.', '无法加载当日实绩。')} />}
    {tab === 'overview' && <FieldStationSummaryNav key={JSON.stringify([station, process, line])} stations={filteredStations}
      authSessionId={authSessionId} businessDate={businessDate} statusAvailable={statusAvailable} daily={dailyAvailable ? daily.data : undefined}
      isLoading={overview.isLoading || daily.isLoading} onSearch={dailySearch} tx={tx} />}
    {tab === 'exceptions' && exceptions.isPending && <FieldNotice>{tx('예외를 불러오는 중입니다.', '正在加载异常。')}</FieldNotice>}
    {tab === 'exceptions' && exceptions.isError && <FieldLoadError tx={tx} retry={() => void exceptions.refetch()} />}
    {tab === 'exceptions' && exceptions.data && <FieldExceptionsView rows={exceptions.data} onSearch={exceptionSearch} tx={tx} />}
    {tab === 'records' && <FieldRecordsView
      key={recordFormRevision}
      tx={tx}
      authSessionId={authSessionId}
      stations={overviewStations}
      applied={recordFilters ?? { from: businessDate, to: businessDate, station }}
      onApply={setRecordFilters}
    />}
    {tab === 'stations' && superuser && <FieldStationAdmin tx={tx} authSessionId={authSessionId} />}
  </div>;
}

export default function FieldMonitoringPage() {
  const { authSessionId, user } = useAuth();
  return <FieldMonitoringWorkspace key={authSessionId} authSessionId={authSessionId} superuser={user?.is_superuser === true} />;
}
