import { lazy, Suspense } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { Listbox, ListboxButton, ListboxOption, ListboxOptions } from '@headlessui/react';
import { Activity, ArrowUpRight, Check, ChevronDown } from 'lucide-react';
import { useLang } from '@/i18n';
import PermissionLink from '@/components/common/PermissionLink';
import { useShanghaiBusinessDate } from '@/shared/hooks/useShanghaiBusinessDate';
import { buildInjectionLink, resolveInjectionScope } from '@/domains/injection/workspace';
import type { InjectionScope } from '@/domains/injection/workspace';
import { getFieldStationPath } from '@/domains/analysis/model';
import { parseMachineName, INJECTION_MACHINE_OPTIONS } from '@/domains/injection/machine-name';
import { useInjectionProductionOverview } from '@/domains/injection/production-overview-api';
import { overviewTime } from '@/domains/injection/overview-format';
import '@/domains/injection/production-overview.css';

const ProductionConsole = lazy(() => import('@/components/production/ProductionConsole'));
const InjectionReportsPanel = lazy(() => import('./ReportsPanel'));
const InjectionSetupPanel = lazy(() => import('./SetupPanel'));
const InjectionEvidencePanel = lazy(() => import('@/domains/injection/InjectionEvidencePanel'));
const InjectionProductionOverview = lazy(() => import('@/domains/injection/InjectionProductionOverview'));

type Tab = 'overview' | 'field-records' | 'records' | 'console' | 'cycle-time';
function getTab(hash: string): Tab {
  if (['#records', '#new', '#summary', '#top'].includes(hash)) return 'records';
  if (['#cycle-time', '#setup', '#history'].includes(hash)) return 'cycle-time';
  if (hash === '#console') return 'console';
  if (hash === '#field-records') return 'field-records';
  return 'overview';
}

export default function InjectionDashboardPage() {
  const { lang } = useLang();
  const tx = (ko: string, zh: string) => lang === 'zh' ? zh : ko;
  const location = useLocation();
  const navigate = useNavigate();
  const currentDate = useShanghaiBusinessDate();
  const scope = resolveInjectionScope(location.search, currentDate);
  const tab = getTab(location.hash);
  const overview = useInjectionProductionOverview(scope, tab === 'overview');
  const changeScope = (next: InjectionScope) => navigate(buildInjectionLink('/injection/dashboard', next, location.hash || '#overview'));
  const changeDate = (date: string) => changeScope({ ...scope, date: resolveInjectionScope(new URLSearchParams({ date }).toString(), currentDate).date });
  const tabs = [
    { id: 'overview', label: tx('생산 현황', '生产现况') },
    { id: 'field-records', label: tx('현장 기록', '现场记录') },
    { id: 'records', label: tx('수기일보', '手工日报') },
    { id: 'console', label: tx('관리자 입력', '管理录入') },
    { id: 'cycle-time', label: tx('C/T 기준', 'C/T基准') },
  ] as const;
  const options = INJECTION_MACHINE_OPTIONS;
  const selectedMachine = options.find(machine => machine.machine_no === scope.machineNumber);
  const machineLabel = selectedMachine ? parseMachineName(selectedMachine.machine_name, lang).label : scope.machineNumber === null ? tx('전체 설비', '全部设备') : `${scope.machineNumber}${tx('호기', '号机')}`;
  return <div className="ipo-page">
    <header>
      <div className="ipo-title-row"><div><h1>{tx('사출 생산 현황', '注塑生产现况')}</h1>{tab === 'overview' && overview.data && <span className={`ipo-day-state ${overview.data.scope.is_closed ? 'closed' : 'ongoing'}`}>{overview.data.scope.is_closed ? tx('마감 업무일', '已结束业务日') : `${overviewTime(overview.data.scope.reference_time, lang)} · ${tx('진행 중', '进行中')}`}</span>}</div>
        <div className="ipo-header-actions"><div className="ipo-filters">
          <label>{tx('업무일', '业务日')}<input aria-label={tx('업무일', '业务日')} type="date" value={scope.date} max={currentDate} onChange={event => { if (event.target.value) changeDate(event.target.value); }} /></label>
          <div className="ipo-machine-filter"><span id="ipo-machine-filter-label">{tx('설비', '设备')}</span><Listbox value={scope.machineNumber ?? 0} onChange={value => changeScope({ ...scope, machineNumber: value || null })}><ListboxButton className="ipo-machine-select" aria-label={tx('설비', '设备')}><span>{machineLabel}</span><ChevronDown size={13} /></ListboxButton><ListboxOptions anchor="bottom end" modal={false} className="ipo-machine-options" aria-labelledby="ipo-machine-filter-label"><ListboxOption value={0} className="ipo-machine-option">{({ selected }) => <><span>{tx('전체 설비', '全部设备')}</span>{selected && <Check size={13} />}</>}</ListboxOption>{options.map(option => <ListboxOption key={option.machine_no} value={option.machine_no} className="ipo-machine-option">{({ selected }) => <><span>{parseMachineName(option.machine_name, lang).label}</span>{selected && <Check size={13} />}</>}</ListboxOption>)}</ListboxOptions></Listbox></div>
          <span className="ipo-business-time" title="Asia/Shanghai">{tx('08:00 → 익일 08:00', '08:00 → 次日08:00')}</span>
        </div><PermissionLink className="ipo-header-link" to={buildInjectionLink('/mes/monitoring', scope)}><Activity size={18} /><span className="sr-only">{tx('설비 모니터링', '设备监控')}</span></PermissionLink><PermissionLink className="ipo-header-link" to={getFieldStationPath(scope.machineNumber)}><ArrowUpRight size={18} /><span className="sr-only">{tx('현장 열기', '打开现场')}</span></PermissionLink></div>
      </div>
      <nav className="ipo-tabs" aria-label={tx('사출 업무 탭', '注塑业务选项')}>{tabs.map(({ id, label }) => <button key={id} type="button" aria-current={tab === id ? 'page' : undefined} onClick={() => navigate(buildInjectionLink('/injection/dashboard', scope, id))}>{label}</button>)}</nav>
      {tab === 'cycle-time' && <p className="mb-4 text-xs text-[var(--wj-muted)]">{tx('C/T 탭은 전체 설비의 현재 기준정보이며 선택일의 과거 상태가 아닙니다.', 'C/T页为全部设备的当前基准信息，并非所选日期的历史状态。')}</p>}
    </header>
    <Suspense fallback={<p role="status" className="ipo-request-notice">{tx('선택한 업무 화면을 불러오는 중입니다.', '正在加载所选业务页面。')}</p>}>
      {tab === 'overview' && <>
        {overview.isPending && <p role="status" className="ipo-request-notice">{tx('선택한 업무일의 생산 현황을 불러오는 중입니다.', '正在加载所选业务日的生产现况。')}</p>}
        {overview.isError && <div role="alert" className="ipo-request-notice"><span>{overview.data ? tx('새로고침에 실패했습니다. 이전에 받은 자료를 표시합니다.', '刷新失败，显示此前已接收的数据。') : tx('생산 현황을 불러오지 못했습니다.', '无法加载生产现况。')}</span><button type="button" onClick={() => void overview.refetch()}>{tx('다시 시도', '重试')}</button></div>}
        {overview.data && <InjectionProductionOverview key={`${scope.date}-${scope.machineNumber}`} data={overview.data} onDateChange={changeDate} onRefresh={() => void overview.refetch()} refreshing={overview.isFetching} />}
      </>}
      {tab === 'field-records' && <InjectionEvidencePanel scope={scope} currentDate={currentDate} />}
      {tab === 'records' && <InjectionReportsPanel businessDate={scope.date} machineNumber={scope.machineNumber} onBusinessDateChange={changeDate} />}
      {tab === 'console' && <ProductionConsole planType="injection" businessDate={scope.date} onBusinessDateChange={changeDate} stationFilter={scope.machineNumber === null ? null : `imm${String(scope.machineNumber).padStart(2, '0')}`} title={tx('계획별 실행 보완 입력', '按计划补录执行')} subtitle={tx('관리자가 저장하는 생산 실행 기록입니다. 현장 신고·수기일보와 별도이며 MES 추정 실적에 자동 합산되지 않습니다.', '管理人员保存的生产执行记录。与现场申报、手工日报分开，不自动合入 MES 估算实绩。')} />}
      {tab === 'cycle-time' && <InjectionSetupPanel />}
    </Suspense>
  </div>;
}
