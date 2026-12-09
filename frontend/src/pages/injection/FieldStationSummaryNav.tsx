import { fieldText, formatFieldTime } from '@/domains/field-monitoring/labels';
import type { Tx } from '@/domains/field-monitoring/labels';
import type { FieldOverviewStation } from '@/domains/field-monitoring/model';
import { stationDetailId, stationSummaryFacts } from '@/domains/field-monitoring/station-summary';
import './FieldStationSummaryNav.css';

function SummaryCard({ station, selected, statusAvailable, onSelect, tx }: {
  station: FieldOverviewStation;
  selected: boolean;
  statusAvailable: boolean;
  onSelect: (stationId: string) => void;
  tx: Tx;
}) {
  const facts = stationSummaryFacts(station, statusAvailable);
  const tone = facts.connection === 'online' ? 'success' : facts.connection === 'stale' || facts.connection === 'offline' ? 'warning' : 'neutral';
  const appStates = facts.runningApps === null ? tx('상태 미확인', '状态未确认') : [
    `${tx('실행', '运行')} ${facts.runningApps}`,
    facts.stoppedApps ? `${tx('중지', '停止')} ${facts.stoppedApps}` : '',
    facts.faultApps ? `${tx('오류', '故障')} ${facts.faultApps}` : '',
    facts.unknownApps ? `${tx('미확인', '未确认')} ${facts.unknownApps}` : '',
  ].filter(Boolean).join(' · ');
  const blocked = facts.outboxState === 'blocked' || facts.outboxState === 'storage_pressure';
  return <button type="button" className={`field-station-summary-card${selected ? ' is-selected' : ''}`}
    aria-pressed={selected} aria-controls={stationDetailId(station.station_id)}
    aria-label={`${station.display_name} · ${station.station_id} · ${facts.connection ? fieldText(facts.connection, tx) : tx('상태 미확인', '状态未确认')} · ${tx('앱', '程序')} ${facts.appCount} · ${appStates} · ${tx('장치 이상', '设备异常')} ${facts.deviceIssues ?? tx('미확인', '未确认')} · ${tx('미전송', '待发送')} ${facts.pending ?? tx('미확인', '未确认')} · ${tx('이 PC 상세로 이동', '前往此电脑详情')}`}
    onClick={() => onSelect(station.station_id)}>
    <span className="field-station-summary-name" title={station.display_name}>{station.display_name}</span>
    <span className="field-station-summary-identity">
      <span>{station.station_id}</span>
      <span className={`field-station-summary-connection field-station-summary-connection--${tone}`}>
        {facts.connection ? fieldText(facts.connection, tx) : tx('상태 미확인', '状态未确认')}
      </span>
    </span>
    <span className="field-station-summary-apps" title={tx('마지막 하트비트에 보고된 앱 상태 · 실제 생산 운전 여부와 다릅니다.', '最近一次心跳上报的程序状态，不代表实际生产运转。')}>
      {tx('앱', '程序')} {facts.appCount} · {appStates}
    </span>
    <span className="field-station-summary-facts">
      <span className={(facts.deviceIssues ?? 0) > 0 ? 'has-warning' : undefined}>{tx('장치 이상', '设备异常')} <strong>{facts.deviceIssues ?? '—'}</strong></span>
      <span className={blocked || (facts.pending ?? 0) > 0 ? 'has-warning' : undefined}>{tx('미전송', '待发送')} <strong>{facts.pending?.toLocaleString('en-US') ?? '—'}</strong>{blocked ? ` · ${fieldText(facts.outboxState!, tx)}` : ''}</span>
    </span>
    <span className="field-station-summary-time">
      {!station.enabled ? `${tx('사용 중지', '停用')} · ` : ''}
      {tx('PC 수신', '电脑接收')} {formatFieldTime(facts.lastHeartbeatAt)}
    </span>
  </button>;
}

export default function FieldStationSummaryNav({ stations, selectedStation, isLoading, isError, onSelect, tx }: {
  stations: FieldOverviewStation[];
  selectedStation: string;
  isLoading: boolean;
  isError: boolean;
  onSelect: (stationId: string) => void;
  tx: Tx;
}) {
  return <section className="field-station-summary-nav" aria-label={tx('전체 PC 상태 요약과 상세 이동', '全部电脑状态摘要与详情导航')}>
    <div className="field-station-summary-heading">
      <h2>{tx('전체 PC', '全部电脑')}{(!isLoading && (!isError || stations.length > 0)) && <> <span>{stations.length}{tx('대', '台')}</span></>}</h2>
      <p>{tx('연결·앱 실행 상태 · 카드를 누르면 상세로 이동합니다.', '连接与程序运行状态 · 点击卡片前往详情。')}</p>
    </div>
    {isLoading && !stations.length && <p className="field-station-summary-notice" role="status">{tx('전체 PC 상태를 불러오는 중입니다.', '正在加载全部电脑状态。')}</p>}
    {isError && <p className="field-station-summary-notice" role="status">{stations.length
      ? tx('최근 조회 목록입니다. 현재 상태를 확인하지 못했습니다.', '显示最近查询的列表，当前状态未能确认。')
      : tx('전체 PC 목록과 현재 상태를 불러오지 못했습니다.', '无法加载全部电脑列表和当前状态。')}</p>}
    {!isLoading && !isError && !stations.length && <p className="field-station-summary-notice">{tx('등록된 PC가 없습니다.', '暂无已登记电脑。')}</p>}
    {!!stations.length && <div className="field-station-summary-grid">
      {stations.map(station => <SummaryCard key={station.station_id} station={station}
        selected={selectedStation === station.station_id} statusAvailable={!isError && !isLoading} onSelect={onSelect} tx={tx} />)}
    </div>}
  </section>;
}
