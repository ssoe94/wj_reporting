import { useLayoutEffect, useRef, useState } from 'react';
import { ArrowLeft, ChevronRight } from 'lucide-react';
import { Button } from '@/components/ui/button';
import type { FieldDailyRow, FieldDailySummary } from '@/domains/field-monitoring/daily-summary';
import { fieldText, formatFieldTime } from '@/domains/field-monitoring/labels';
import type { Tx } from '@/domains/field-monitoring/labels';
import { summarizeFieldOverviewStations } from '@/domains/field-monitoring/model';
import type { FieldOverviewStation } from '@/domains/field-monitoring/model';
import { stationDetailId, stationSummaryFacts } from '@/domains/field-monitoring/station-summary';
import FieldDailySummaryView from './FieldDailySummaryView';
import { FieldNotice, StationOverviewCard } from './FieldMonitoringViews';
import { receptionCounts, stationTiles } from './FieldStationTiles';
import type { StationTile } from './FieldStationTiles';
import './FieldStationSummaryNav.css';

function ReceptionSummary({ stations, tx }: { stations: FieldOverviewStation[]; tx: Tx }) {
  const counts = receptionCounts(stations);
  const summary = summarizeFieldOverviewStations(stations);
  const items = [
    [tx('검사 채널', '检验通道'), summary.registered_pc_count, 'total'],
    [tx('수신 중', '接收中'), counts.online, 'online'],
    [tx('수신 지연', '接收延迟'), counts.stale, 'stale'],
    [tx('수신 끊김', '接收中断'), counts.offline, 'offline'],
    [tx('수신 이력 없음', '无接收记录'), counts.never, 'never'],
    [tx('예외·경고', '异常与告警'), summary.exception_count, 'warnings'],
  ] as const;
  return <dl className="field-station-counts" aria-label={tx('검사 채널 수신 현황', '检验通道接收概况')}>
    {items.map(([label, value, tone]) => <div key={tone}>
      <dt>{label}</dt><dd data-tone={value > 0 ? tone : undefined}>{value.toLocaleString('en-US')}</dd>
    </div>)}
  </dl>;
}

function AppFigures({ row, tx }: { row: FieldDailyRow; tx: Tx }) {
  return <span className="field-station-app">
    <span>{fieldText(row.app, tx)}</span>
    {row.record_count > 0 ? <span className="field-station-figures">
      <span>{tx('처리', '处理')} <strong>{row.processed.toLocaleString('en-US')}</strong></span>
      <span data-tone={row.ng > 0 ? 'ng' : undefined}>NG <strong>{row.ng.toLocaleString('en-US')}</strong></span>
      <span>{tx('불량률', '不良率')} <strong>{row.defect_rate === null ? '—' : `${row.defect_rate.toLocaleString('en-US', { maximumFractionDigits: 2 })}%`}</strong></span>
    </span> : <span className="field-station-no-data">{tx('업무일 기록 없음', '本业务日无记录')}</span>}
  </span>;
}

function SummaryCard({ tile, dailyAvailable, onSelect, tx }: {
  tile: StationTile;
  dailyAvailable: boolean;
  onSelect: () => void;
  tx: Tx;
}) {
  const { label, heartbeat, rows } = tile;
  const connection = heartbeat?.connection;
  const status = {
    online: tx('수신 중', '接收中'), stale: tx('수신 지연', '接收延迟'),
    offline: tx('수신 끊김', '接收中断'), never: tx('수신 이력 없음', '无接收记录'),
  };
  const live = heartbeat?.connection === 'online' ? stationSummaryFacts(heartbeat) : null;
  const received = formatFieldTime(heartbeat?.last_heartbeat_at);
  const issues = [
    live?.faultApps ? `${tx('앱 오류', '程序故障')} ${live.faultApps}` : '',
    live?.stoppedApps ? `${tx('앱 중지', '程序停止')} ${live.stoppedApps}` : '',
    live?.deviceIssues ? `${tx('장치 이상', '设备异常')} ${live.deviceIssues}` : '',
    live?.pending ? `${tx('미전송', '待发送')} ${live.pending.toLocaleString('en-US')}` : '',
    live?.outboxState && ['blocked', 'storage_pressure', 'backoff'].includes(live.outboxState) ? fieldText(live.outboxState, tx) : '',
  ].filter(Boolean);
  return <button type="button" className="field-station-summary-card" id={`${stationDetailId(label.station_id)}-tile`}
    onClick={onSelect}>
    <span className="field-station-header">
      <span className="field-station-name" title={label.display_name}>{label.display_name}</span>
      <span className="field-station-status" data-tone={connection}>
        {connection ? status[connection] : tx('상태 미확인', '状态未确认')}
      </span>
    </span>
    <span className="field-station-id">{label.station_id}{!label.enabled && ` · ${tx('사용 중지', '停用')}`}</span>
    {rows.map(row => <AppFigures row={row} tx={tx} key={row.app} />)}
    {!rows.length && <span className="field-station-app">
      {heartbeat?.apps.map(app => fieldText(app, tx)).join(' · ')}
      <span className="field-station-no-data">{dailyAvailable ? tx('표시할 실적 없음', '暂无可显示实绩') : tx('실적 미확인', '实绩未确认')}</span>
    </span>}
    {issues.length > 0 && <span data-tone="warnings">{issues.join(' · ')}</span>}
    <span className="field-station-footer">
      <span title={received}>{tx('최근 수신', '最近接收')} {received.length === 19 ? received.slice(5) : received}</span>
      <span className="field-station-open">{tx('상세', '详情')} <ChevronRight aria-hidden="true" size={16} /></span>
    </span>
  </button>;
}

export default function FieldStationSummaryNav({ stations, statusAvailable, daily, isLoading, onSearch, tx }: {
  stations: FieldOverviewStation[];
  statusAvailable: boolean;
  daily?: FieldDailySummary;
  isLoading: boolean;
  onSearch: (row: FieldDailyRow) => void;
  tx: Tx;
}) {
  const [detail, setDetail] = useState('');
  const back = useRef<HTMLButtonElement>(null);
  const returnTarget = useRef('');
  const tiles = stationTiles(stations, daily?.rows ?? [], statusAvailable);
  const selected = tiles.find(tile => tile.label.station_id === detail);
  useLayoutEffect(() => {
    if (detail) {
      back.current?.focus();
      returnTarget.current = `${stationDetailId(detail)}-tile`;
    } else if (returnTarget.current) {
      document.getElementById(returnTarget.current)?.focus();
      returnTarget.current = '';
    }
  }, [detail]);

  if (detail) return <section className="field-station-summary-nav" onKeyDown={event => {
    if (event.key === 'Escape') setDetail('');
  }}>
    <div className="field-station-heading">
      <Button type="button" variant="secondary" ref={back} onClick={() => setDetail('')}>
        <ArrowLeft aria-hidden="true" size={16} /> {tx('목록', '返回列表')}
      </Button>
      <h2>{selected?.label.display_name ?? detail}</h2>
      <span className="field-station-status" data-tone={selected?.heartbeat?.connection}>
        PC · {selected?.heartbeat ? fieldText(selected.heartbeat.connection, tx) : tx('상태 미확인', '状态未确认')}
      </span>
    </div>
    {daily && selected?.rows.length ? <FieldDailySummaryView data={{ ...daily, rows: selected.rows }}
      stations={stations} statusAvailable={statusAvailable} onSearch={onSearch} tx={tx} />
      : selected?.heartbeat ? <StationOverviewCard station={selected.heartbeat} tx={tx} />
        : !isLoading && <FieldNotice>{tx('표시할 상세 정보가 없습니다.', '暂无可显示的详情。')}</FieldNotice>}
  </section>;

  return <section className="field-station-summary-nav" aria-label={tx('채널별 검사 요약', '各通道检验概览')}>
    {statusAvailable && <ReceptionSummary stations={stations} tx={tx} />}
    {!!tiles.length && <>
      <div className="field-station-summary-grid">
        {tiles.map(tile => <SummaryCard key={tile.label.station_id} tile={tile} dailyAvailable={Boolean(daily)}
          onSelect={() => setDetail(tile.label.station_id)} tx={tx} />)}
      </div>
      <div className="field-station-caption">
        <span>{tx('한 PC에 여러 검사 채널이 있을 수 있습니다. 수신 상태는 각 채널의 마지막 보고 시각 기준입니다.', '同一台电脑可有多个检验通道。接收状态以各通道最近上报时间为准。')}</span>
        {daily && <span>{tx('실적 집계', '实绩统计')} {formatFieldTime(daily.generated_at)}</span>}
      </div>
    </>}
    {!tiles.length && !isLoading && statusAvailable && <FieldNotice>{tx('조건에 맞는 현장 PC가 없습니다.', '没有符合条件的现场电脑。')}</FieldNotice>}
  </section>;
}
