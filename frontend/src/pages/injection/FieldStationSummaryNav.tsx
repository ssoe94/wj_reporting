import { useLayoutEffect, useRef, useState } from 'react';
import { ArrowLeft, CircleMinus, Clock3, Wifi, WifiOff } from 'lucide-react';
import { Button } from '@/components/ui/button';
import type { FieldDailySearch, FieldDailySummary } from '@/domains/field-monitoring/daily-summary';
import { fieldStationName, fieldText, formatFieldTime } from '@/domains/field-monitoring/labels';
import type { Tx } from '@/domains/field-monitoring/labels';
import { summarizeFieldOverviewStations } from '@/domains/field-monitoring/model';
import type { FieldOverviewStation } from '@/domains/field-monitoring/model';
import { stationDetailId, stationSummaryFacts } from '@/domains/field-monitoring/station-summary';
import { boardNumber, hourlyPoints, observationLabel, observedHours, quantityLabel, stationFigures, uvQuantities } from '@/domains/field-monitoring/station-board';
import FieldStationTrend, { TrendLine } from './FieldStationTrend';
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
    {items.map(([label, value, tone]) => <div key={tone} data-state={tone}>
      <dt>{label}</dt><dd data-tone={value > 0 ? tone : undefined}>{value.toLocaleString('en-US')}</dd>
    </div>)}
  </dl>;
}

function Measure({ label, value, maximum }: { label: string; value: number | null; maximum: number }) {
  return <span className="field-board-measure">
    <span>{label}</span>
    <span aria-hidden="true" className={value === null ? undefined : 'field-board-track'}>
      {value !== null && <span style={{ width: (value / maximum * 100) + '%' }} />}
    </span>
    <strong>{boardNumber(value)}</strong>
  </span>;
}

function AppFigures({ figures, warning, lastWork, tx }: {
  figures: ReturnType<typeof stationFigures>[number]; warning?: string; lastWork?: string | null; tx: Tx;
}) {
  const { row, count, ok, ng, scans, reread, average, duplicates, observed, comparison } = figures;
  const scan = comparison?.extras.scan_count ? comparison : comparison?.observation;
  const referenceScan = scan && scan === comparison?.observation;
  const otherObservation = !observed && row.observation;
  const excluded = row.non_production_count - (row.observation?.processed ?? 0);
  const exceptions = [
    excluded > 0 && tx('생산 외 ', '非生产记录 ') + boardNumber(excluded),
    row.clock_suspect_count > 0 && tx('시각 오류 ', '时钟异常 ') + boardNumber(row.clock_suspect_count),
    row.conflicted_count > 0 && tx('판정 충돌 ', '判定冲突 ') + boardNumber(row.conflicted_count),
  ].filter(Boolean);
  const uv = uvQuantities(row, tx);
  const notes = [
    !observed && row.extras.held_count > 0 && tx('판정 보류 ', '暂缓判定 ') + boardNumber(row.extras.held_count),
    duplicates > 0 && tx('중복 스캔 ', '重复扫描 ') + boardNumber(duplicates),
    !uv && row.unknown_quantity_count > 0 && tx('수량 미확인 ', '数量未确认 ') + boardNumber(row.unknown_quantity_count),
    ...(uv?.notes ?? []),
  ].filter(Boolean);
  const maximum = Math.max(count ?? 0, scans ?? 0, 1);
  const rate = (observed ?? row).defect_rate;
  const hours = (observed ? observedHours(row) : row.hours).filter(hour => hour.elapsed);
  const chartTitle = tx('시간대별 UPH', '每小时 UPH');
  return <>
    {count === null && scans === null && !uv?.trays ? <span className="field-board-empty">
      <span>{row.unknown_quantity_count ? tx('처리 수량 미확인', '处理数量未确认')
        : row.record_count ? tx('생산 집계 대상 없음', '没有可计入生产的记录') : tx('선택한 업무일에 기록이 없습니다.', '所选业务日暂无记录。')}</span>
      {lastWork && <span className="field-board-note">{tx('최근 작업', '最近作业')} {formatFieldTime(lastWork)}</span>}
    </span> : <span className="field-board-numbers">
      {observed && <span className="field-board-note" data-tone="warnings">{tx('모드 미확인 · 생산 실적 제외', '模式未确认 · 不计入生产实绩')}</span>}
      {uv ? <span className="field-board-results field-board-uv">
        <span>{tx('트레이', '托盘')}<strong>{boardNumber(uv.trays)}</strong></span>
        <span>{quantityLabel(row.app, tx)}<strong>{boardNumber(count)}</strong></span>
      </span> : <Measure label={observed ? observationLabel(row.app, tx) : quantityLabel(row.app, tx)} value={count} maximum={maximum} />}
      {(row.app === 'barcode' || reread || comparison) && <Measure
        label={reread ? tx('재인식 확인', '复扫确认') : referenceScan ? tx('참고 인식', '参考识别') : tx('바코드 인식', '条码识别')} value={scans} maximum={maximum} />}
      <span className="field-board-results">
        <span>{uv ? tx('OK(개)', 'OK(件)') : 'OK'}<strong>{boardNumber(ok)}</strong></span>
        <span>{uv ? tx('NG(개)', 'NG(件)') : 'NG'}<strong data-tone={ng ? 'ng' : undefined}>{boardNumber(ng)}</strong></span>
        <span>{tx('불량률', '不良率')}<strong>{count === null || rate === null ? '—' : rate.toFixed(2) + '%'}</strong></span>
      </span>
      {scan && <span className="field-board-note">
        {referenceScan ? tx('참고 스캔', '参考扫码') : tx('전체 스캔', '扫描总数')} {boardNumber(scan.processed)} · NG {boardNumber(scan.ng)}
      </span>}
      {otherObservation && <span className="field-board-note">
        {observationLabel(row.app, tx)} {boardNumber(otherObservation.processed)} · OK {boardNumber(otherObservation.ok)} · NG {boardNumber(otherObservation.ng)}
      </span>}
      {notes.length > 0 && <span className="field-board-note">{notes.join(' · ')}</span>}
    </span>}
    {exceptions.length > 0 && <span className="field-board-note field-board-warning">{exceptions.join(' · ')}</span>}
    {warning && <span className="field-board-note field-board-warning" data-tone="warnings">{warning}</span>}
    <span className="field-board-hourly">
      <span>{tx('일평균 UPH', '日均 UPH')}<strong>{boardNumber(average)}</strong></span>
      {hours.some(h => h.processed !== null) ? <span>
        <TrendLine values={hourlyPoints({ ...row, hours })} labels={hours.map(h => h.label)} title={chartTitle} compact />
        <span className="field-board-axis">
          <span>{hours[0].label}</span><span>{chartTitle}</span><span>{hours.length > 1 && hours[hours.length - 1].label}</span>
        </span>
      </span> : <span className="field-board-note">{tx('처리 기록 없음', '无处理记录')}</span>}
    </span>
  </>;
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
  const Icon = connection === 'online' ? Wifi : connection === 'stale' ? Clock3 : connection === 'offline' ? WifiOff : CircleMinus;
  const figures = stationFigures(rows);
  const subtitle = figures.length === 1 ? fieldText(figures[0].row.app, tx) : label.station_id;
  const today = formatFieldTime(new Date().toISOString()).slice(0, 10);
  const last = received.startsWith(today) ? received.slice(11) : received;
  return <button type="button" className="field-station-summary-card" id={`${stationDetailId(label.station_id)}-tile`}
    data-state={connection} onClick={onSelect}>
    <span className="field-station-header">
      <span className="field-station-name" title={label.station_id}>{fieldStationName(label.display_name, tx)}</span>
      <span className="field-station-status" data-tone={connection}>
        <Icon aria-hidden="true" size={16} />{connection ? status[connection] : tx('상태 미확인', '状态未确认')}
      </span>
      <span className="field-station-meta">
        <span>{subtitle}{!label.enabled && ' · ' + tx('사용 중지', '停用')}</span>
        {heartbeat?.last_heartbeat_at && <span title={received}>{last} {tx('수신', '接收')}</span>}
      </span>
    </span>
    {!figures.length && issues.length > 0 && <span className="field-board-note" data-tone="warnings">{issues.join(' · ')}</span>}
    {figures.map((figure, index) => <span className="field-board-stream" key={figure.row.app}>
      {figures.length > 1 && <strong>{fieldText(figure.row.app, tx)}</strong>}
      <AppFigures figures={figure} lastWork={heartbeat?.app_status.find(item => item.app === figure.row.app)?.last_work_at}
        warning={index === 0 ? issues.join(' · ') : ''} tx={tx} />
    </span>)}
    {!figures.length && <span className="field-board-empty">{dailyAvailable ? tx('표시할 실적 없음', '暂无可显示实绩') : tx('실적 미확인', '实绩未确认')}</span>}
  </button>;
}

export default function FieldStationSummaryNav({ stations, statusAvailable, daily, isLoading, onSearch, tx, authSessionId, businessDate }: {
  authSessionId: string | null;
  businessDate: string;
  stations: FieldOverviewStation[];
  statusAvailable: boolean;
  daily?: FieldDailySummary;
  isLoading: boolean;
  onSearch: FieldDailySearch;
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
      <h2>{selected ? fieldStationName(selected.label.display_name, tx) : detail}</h2>
      <span className="field-station-status" data-tone={selected?.heartbeat?.connection}>
        PC · {selected?.heartbeat ? fieldText(selected.heartbeat.connection, tx) : tx('상태 미확인', '状态未确认')}
      </span>
    </div>
    <FieldStationTrend station={detail} day={businessDate} authSessionId={authSessionId} rows={selected?.rows ?? []} tx={tx} />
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
        <span>{tx('카드를 누르면 최근 7일 추세를 볼 수 있습니다. 연결은 현재 채널 기준입니다.', '点击卡片查看近七天趋势。连接状态为当前通道状态。')}</span>
        {daily && <span>{tx('실적 집계', '实绩统计')} {formatFieldTime(daily.generated_at)}</span>}
      </div>
      <p className="field-board-help">{tx('바코드 인식은 정상 스캔 수입니다. 참고 수치는 생산 실적에 합산하지 않습니다. 일평균 UPH는 처리 수량을 처리 기록이 있는 시간대 수로 나눈 값입니다.', '条码识别为成功扫描次数。参考数据不计入生产实绩。日均 UPH 为处理数量除以有处理记录的小时数。')}</p>
    </>}
    {!tiles.length && !isLoading && statusAvailable && <FieldNotice>{tx('조건에 맞는 현장 PC가 없습니다.', '没有符合条件的现场电脑。')}</FieldNotice>}
  </section>;
}
