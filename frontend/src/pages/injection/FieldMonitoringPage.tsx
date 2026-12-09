import { useEffect, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { useAuth } from '@/contexts/AuthContext';
import { useLang } from '@/i18n';
import { useShanghaiBusinessDate } from '@/shared/hooks/useShanghaiBusinessDate';
import { fieldDailySummary, fieldExceptions, fieldOverview } from '@/domains/field-monitoring/api';
import { dailySummaryRecordFilters } from '@/domains/field-monitoring/daily-summary';
import type { FieldDailyRow } from '@/domains/field-monitoring/daily-summary';
import { exceptionRecordFilters, filterFieldOverviewStations, summarizeFieldOverviewStations } from '@/domains/field-monitoring/model';
import type { FieldException, FieldFilters } from '@/domains/field-monitoring/model';
import { stationDetailId } from '@/domains/field-monitoring/station-summary';
import FieldStationAdmin from './FieldStationAdmin';
import FieldDailySummaryView from './FieldDailySummaryView';
import FieldStationSummaryNav from './FieldStationSummaryNav';
import {
  FieldExceptionsView, FieldLoadError, FieldNotice, FieldOverviewSummaryView, FieldOverviewView, FieldRecordsView, FieldStationSelect, panelClass, selectClass,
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
  const [stationJump, setStationJump] = useState<{ stationId: string } | null>(null);
  const recordsTab = useRef<HTMLButtonElement>(null);
  const businessDate = selectedDay || currentDay;
  const scope = { business_date: businessDate, ...(station && { station }) };
  const scopeVisible = tab === 'overview' || tab === 'exceptions';
  const dailyScope = { day: businessDate, ...(station && { station }), ...(process && { process }), ...(line && { line }) };
  const daily = useQuery({
    queryKey: ['field-monitoring', authSessionId, 'daily-summary', dailyScope],
    queryFn: ({ signal }) => fieldDailySummary(dailyScope, { authSessionId, signal }),
    enabled: tab === 'overview',
    retry: false,
    refetchInterval: tab === 'overview' ? 60_000 : false,
    refetchOnWindowFocus: tab === 'overview',
    refetchOnReconnect: tab === 'overview',
  });
  const overview = useQuery({
    queryKey: ['field-monitoring', authSessionId, 'overview', businessDate],
    queryFn: ({ signal }) => fieldOverview({ business_date: businessDate }, { authSessionId, signal }),
    enabled: tab !== 'stations',
    retry: false,
    refetchInterval: tab === 'overview' ? 60_000 : false,
    refetchOnWindowFocus: tab === 'overview',
    refetchOnReconnect: tab === 'overview',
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
  const overviewSummary = overview.data ? summarizeFieldOverviewStations(filteredStations) : undefined;
  const stationOptions = overview.data ? overviewStations
    : [...new Map((daily.data?.rows ?? []).map(row => [row.station_id, row])).values()];
  const tabs: { id: Tab; label: string }[] = [
    { id: 'overview', label: tx('현황', '状态总览') },
    { id: 'exceptions', label: tx('예외', '异常') },
    { id: 'records', label: tx('기록 검색', '记录查询') },
  ];
  if (superuser) tabs.push({ id: 'stations', label: tx('현장 PC 관리', '现场电脑管理') });

  useEffect(() => {
    if (!stationJump || tab !== 'overview' || daily.isFetching || station !== stationJump.stationId) return;
    const target = document.getElementById(stationDetailId(stationJump.stationId));
    if (!target) return;
    target.focus({ preventScroll: true });
    target.scrollIntoView({ block: 'start', behavior: 'auto' });
    setStationJump(null);
  }, [stationJump, tab, daily.data, daily.isFetching, overview.data, station]);

  function selectStationSummary(stationId: string) {
    setStation(stationId);
    setProcess('');
    setLine('');
    setRecordFilters(null);
    setTab('overview');
    setStationJump({ stationId });
  }

  function changeTab(next: Tab) {
    if (tab === next) return;
    setStationJump(null);
    if (next === 'overview' && tab !== 'stations' && overview.data) void overview.refetch();
    if (next === 'records' && recordFilters === null) {
      setRecordFilters({ from: businessDate, to: businessDate, station });
    }
    setTab(next);
  }

  function dailySearch(row: FieldDailyRow) {
    setStationJump(null);
    setRecordFilters(dailySummaryRecordFilters(daily.data?.business_date ?? businessDate, row));
    setRecordFormRevision(value => value + 1);
    setTab('records');
    recordsTab.current?.focus();
  }

  function exceptionSearch(row: FieldException) {
    setStationJump(null);
    setRecordFilters(exceptionRecordFilters(businessDate, row.station_id, row.filters));
    setRecordFormRevision(value => value + 1);
    setTab('records');
    recordsTab.current?.focus();
  }

  return <div className={`mx-auto grid w-full min-w-0 gap-3 px-4 py-4 text-[var(--wj-text)] md:px-6 ${tab === 'overview' ? 'max-w-[1680px]' : 'max-w-[1440px]'}`}>
    <header>
      <h1 className="text-2xl font-semibold">{t('nav_injection_field_monitoring')}</h1>
      <p className="mt-1 text-sm leading-6 text-[var(--wj-muted)]">
        {tx('접속 표시는 하트비트 수신 상태입니다. 실제 작업은 장치 입력과 기록으로 확인하고, 판정의 정확성은 기준 샘플로 검증합니다.', '连接状态来自心跳记录。实际作业以设备输入和记录为准，判定准确性通过标准样件验证。')}
      </p>
    </header>
    <nav aria-label={tx('현장 모니터링 화면', '现场监控视图')} className="flex flex-wrap gap-1.5">
      {tabs.map(item => <Button key={item.id} type="button" ref={item.id === 'records' ? recordsTab : undefined}
        variant={tab === item.id ? 'primary' : 'secondary'} aria-pressed={tab === item.id}
        onClick={() => changeTab(item.id)}>{item.label}</Button>)}
    </nav>
    {tab === 'overview' && <FieldStationSummaryNav stations={overviewStations} selectedStation={station}
      isLoading={overview.isPending} isError={overview.isError} onSelect={selectStationSummary} tx={tx} />}
    {scopeVisible && <div className={`${panelClass} grid grid-cols-1 items-end gap-3 p-3 ${tab === 'overview' ? 'sm:grid-cols-2 xl:grid-cols-[auto_minmax(0,18rem)_auto_auto_auto]' : 'sm:grid-cols-[auto_minmax(0,18rem)_auto]'} sm:justify-start`}>
      <label className="block min-w-0 text-sm">
        <span className="mb-1 block font-medium">{tx('업무일 (상하이 08:00)', '业务日 (上海 08:00)')}</span>
        <Input className="min-h-10" type="date" value={businessDate} onChange={event => { setSelectedDay(event.target.value); setRecordFilters(null); setStationJump(null); }} />
      </label>
      <FieldStationSelect stations={stationOptions} value={station} onChange={value => { setStation(value); setRecordFilters(null); setStationJump(null); }} tx={tx} />
      {tab === 'overview' && <>
        <label className="block min-w-0 text-sm">
          <span className="mb-1 block font-medium">{tx('공정', '工序')}</span>
          <select className={selectClass} value={process} onChange={event => { setProcess(event.target.value); setLine(''); setStationJump(null); }}>
            <option value="">{tx('전체 공정', '全部工序')}</option>
            <option value="injection">{tx('사출', '注塑')}</option>
            <option value="assembly">{tx('조립', '组装')}</option>
          </select>
        </label>
        <label className="block min-w-0 text-sm">
          <span className="mb-1 block font-medium">{tx('조립 라인', '组装线')}</span>
          <select className={selectClass} value={line} disabled={process === 'injection'} onChange={event => { setLine(event.target.value); setStationJump(null); }}>
            <option value="">{tx('전체 라인', '全部线别')}</option>
            {['A', 'B', 'C', 'D'].map(value => <option key={value} value={value}>{value}</option>)}
          </select>
        </label>
      </>}
      <div><Button type="button" variant="secondary" disabled={tab === 'overview' ? daily.isFetching || overview.isFetching : exceptions.isFetching} onClick={() => {
        if (tab === 'overview') void Promise.all([overview.refetch(), daily.refetch()]);
        else void exceptions.refetch();
      }}>{tx('새로고침', '刷新')}</Button></div>
    </div>}
    {tab !== 'stations' && overview.isError && <FieldLoadError tx={tx} retry={() => void overview.refetch()}
      message={tx('접속·장치 상태를 불러오지 못했습니다.', '无法加载连接与设备状态。')} />}
    {tab === 'overview' && overviewSummary && <FieldOverviewSummaryView summary={overviewSummary} tx={tx} />}
    {tab === 'overview' && (overview.isPending || daily.isPending) && <FieldNotice>{tx('현황과 하루 실적을 불러오는 중입니다.', '正在加载状态与当日实绩。')}</FieldNotice>}
    {tab === 'overview' && daily.isError && <FieldLoadError tx={tx} retry={() => void daily.refetch()}
      message={tx('하루 실적을 불러오지 못했습니다.', '无法加载当日实绩。')} />}
    {tab === 'overview' && daily.data && <FieldDailySummaryView data={daily.data} stations={filteredStations}
      statusAvailable={Boolean(overview.data) && !overview.isError} onSearch={dailySearch} tx={tx} />}
    {tab === 'overview' && daily.isError && !daily.data && overviewSummary &&
      <FieldOverviewView stations={filteredStations} summary={overviewSummary} showSummary={false} tx={tx} />}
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
