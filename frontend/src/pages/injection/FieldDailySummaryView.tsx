import { dailyComparisonSegments } from '@/domains/field-monitoring/daily-summary';
import type { FieldDailyRow, FieldDailySearch, FieldDailySummary, FieldObservation } from '@/domains/field-monitoring/daily-summary';
import { fieldStationName, fieldText, formatFieldTime } from '@/domains/field-monitoring/labels';
import type { Tx } from '@/domains/field-monitoring/labels';
import type { FieldOverviewStation } from '@/domains/field-monitoring/model';
import { firstStationRowIndexes, stationDetailId } from '@/domains/field-monitoring/station-summary';
import { hasProductionRecords, hasQuantity, observationLabel, observedHours, quantityLabel, uvQuantities } from '@/domains/field-monitoring/station-board';
import { FieldBadge, FieldNotice } from './FieldMonitoringViews';
import FieldAppStatus from './FieldAppStatus';
import './FieldDailySummaryView.css';

const number = (value: number | null, digits = 0) => value === null ? '—'
  : value.toLocaleString('en-US', { maximumFractionDigits: digits });

function HourlyChart({ row, tx }: { row: FieldDailyRow; tx: Tx }) {
  const scale = Math.max(1, ...row.hours.flatMap(hour => [hour.processed ?? 0, hour.previous ?? 0]));
  const description = row.hours.map(hour => `${hour.label}: ${number(hour.processed)} / ${number(hour.previous)}`).join('; ');
  return <div className="field-daily-chart">
    <div className="field-daily-chart-caption">
      <span>UPH <span className="field-daily-muted">08:00 → 08:00</span></span>
      <span className="field-daily-muted">{tx('최대 눈금', '刻度上限')} {number(scale)}</span>
    </div>
    <svg viewBox="0 0 480 112" role="img" aria-label={tx('시간대별 처리 수 / 전날', '每小时处理数 / 前一天') + ': ' + description}>
      <line x1="0" y1="88" x2="480" y2="88" className="field-daily-gridline" />
      <line x1="0" y1="53" x2="480" y2="53" className="field-daily-gridline field-daily-gridline-mid" />
      {row.hours.map((hour, index) => {
        const height = hour.processed ? Math.max(2, hour.processed / scale * 70) : 0;
        const title = `${hour.label}–${String((hour.hour + 1) % 24).padStart(2, '0')}:00 · ${tx('처리', '处理')} ${number(hour.processed)} · ${tx('전날', '前一天')} ${number(hour.previous)}`
          + (hour.disconnected ? ` · ${tx('중단·끊김 관측', '观测到停止或断开')}` : '')
          + (!hour.elapsed ? ` · ${tx('아직 오지 않은 시간', '尚未到达的时段')}` : '');
        return <g key={hour.hour}>
          <title>{title}</title>
          {hour.disconnected && <rect x={index * 20 + 1} y="12" width="18" height="76" className="field-daily-gap" />}
          {height > 0 && <rect x={index * 20 + 3} y={88 - height} width="14" height={height} rx="2" className="field-daily-bar" />}
          {!hour.elapsed && <line x1={index * 20 + 7} y1="84" x2={index * 20 + 13} y2="84" className="field-daily-future" />}
          <rect x={index * 20} y="0" width="20" height="92" fill="transparent" />
          {(index % 4 === 0 || index === 23) && <text x={index * 20 + 10} y="106" textAnchor="middle" className="field-daily-axis">{String(hour.hour).padStart(2, '0')}</text>}
        </g>;
      })}
      {dailyComparisonSegments(row.hours, scale).map((path, index) =>
        <path key={index} d={path} className="field-daily-comparison" />)}
      {row.hours.map((hour, index) => hour.previous !== null && <circle key={hour.hour}
        cx={index * 20 + 10} cy={88 - hour.previous / scale * 70} r="2" className="field-daily-comparison-point" />)}
    </svg>
    {row.record_count === 0 && <span className="field-daily-chart-empty">{tx('기록 없음', '无记录')}</span>}
  </div>;
}

function Metric({ label, value, note, warning = false }: {
  label: string; value: string; note?: string; warning?: boolean;
}) {
  return <div className="field-daily-metric">
    <dt>{label}</dt><dd className={warning ? 'field-daily-warning' : undefined}>{value}</dd>
    {note && <dd className="field-daily-metric-note">{note}</dd>}
  </div>;
}

function ExtraMetrics({ row, observation, tx }: { row: FieldDailyRow; observation?: FieldObservation; tx: Tx }) {
  if (observation) return row.app === 'barcode' ? <dl className="field-daily-extras">
    <div><dt>{tx('중복 스캔', '重复扫描')}</dt><dd>{number(observation.duplicate_count)}</dd></div>
    <div><dt>{tx('제품군 불일치', '产品组不符')}</dt><dd>{number(observation.part_mismatch_count)}</dd></div>
  </dl> : null;
  const extra = row.extras;
  const blank = !hasProductionRecords(row);
  const value = (count: number) => blank ? '—' : number(count);
  const items: [string, string, string?][] = row.app === 'weigh_label' ? [
    [tx('라벨 발행', '标签发送'), value(extra.labels_issued), tx('인쇄 요청 전송 수락 수 · 실물 인쇄 확인 아님', '打印请求受理数，不代表实物打印确认')],
    [tx('재리딩 확인(건)', '复扫确认(次)'), value(extra.reread_confirmed)],
    [tx('발행 후 미확인(job)', '发送后未确认(job)'), value(extra.reread_unconfirmed)],
    [tx('누락 추정', '疑似漏扫'), value(extra.scan_missing_estimate), tx('미확인 중 전송 수락 후 30분 초과', '未确认中发送受理后已超过 30 分钟')],
    [tx('중량 이탈', '重量超限'), value(extra.weight_deviations)],
    [tx('재리딩 불일치', '复扫不符'), value(extra.reread_unmatched)],
    [tx('중복 스캔', '重复扫码'), value(extra.duplicate_count)],
    ...(extra.untracked_dispatches > 0 ? [[tx('연결 정보 없음', '无关联信息'), value(extra.untracked_dispatches)] as [string, string]] : []),
  ] : row.app === 'barcode' ? [
    [tx('스캔', '扫码'), value(extra.scan_count)],
    [tx('중복', '重复'), value(extra.duplicate_count)],
    [tx('제품군 불일치', '产品组不符'), value(extra.part_mismatch_count), tx('현재 앱이 전송하는 제품군 불일치 기준', '按当前程序上报的产品组不符统计')],
  ] : [
    [tx('처리 시간 p95', '处理时间 p95'), extra.p95_ms === null ? tx('미수집', '未采集') : `${number(extra.p95_ms, 1)} ms`],
    [tx('판단 보류', '判定暂缓'), value(extra.held_count)],
  ];
  if (row.app === 'vision_uv') items.push([tx('오류 / 정보', '错误 / 信息'), `${value(row.error_events)} / ${value(row.info_events)}`]);
  return <dl className="field-daily-extras">
    {items.map(([label, count, title]) => <div key={label} title={title}><dt>{label}</dt><dd>{count}</dd></div>)}
  </dl>;
}

function DailyRow({ row, observation, station, statusAvailable, anchorId, onSearch, tx }: {
  observation?: FieldObservation;
  row: FieldDailyRow;
  station?: FieldOverviewStation;
  statusAvailable: boolean;
  anchorId?: string;
  onSearch: FieldDailySearch;
  tx: Tx;
}) {
  const metrics = observation ?? row;
  const empty = !observation && !hasProductionRecords(row);
  const scope = observation ? 'observed' : empty && row.record_count ? 'all' : 'production';
  const basis = observation ? tx('모드 미확인 · 생산 실적 제외', '模式未确认 · 不计入生产实绩')
    : scope === 'all' ? tx('전체 기록', '全部记录') : tx('생산 모드', '生产模式');
  const stationName = fieldStationName(row.display_name, tx);
  const value = (count: number) => empty ? '—' : number(count);
  const uv = uvQuantities(row, tx);
  const productValue = uv && !hasQuantity(row) ? () => '—' : value;
  const binding = row.production_process === 'injection'
    ? `${tx('사출', '注塑')} ${row.injection_machine_number ?? '—'}${tx('호기', '号机')}`
    : row.production_process === 'assembly' ? `${tx('조립', '组装')} ${row.assembly_line ?? '—'} ${tx('라인', '线')}` : '';
  const status = row.connection === 'online' ? tx('수신 중', '接收中')
    : row.connection === 'stale' ? tx('수신 지연', '接收延迟')
      : row.connection === 'offline' ? tx('끊김', '已断开') : tx('수신 이력 없음', '无接收记录');
  const exclusions: string[] = [];
  if (row.clock_suspect_count) exclusions.push(`${tx('시계 이상 제외', '时钟异常排除')} ${number(row.clock_suspect_count)}`);
  const other = row.non_production_count - (row.observation?.processed ?? 0);
  if (other > 0) exclusions.push(`${tx('기타 생산 외 기록', '其他非生产记录')} ${number(other)}`);
  if (uv) exclusions.push(...uv.notes);
  else if (row.unknown_quantity_count) exclusions.push(`${tx('수량 미상', '数量未知')} ${number(row.unknown_quantity_count)}`);
  if (row.conflicted_count) exclusions.push(`${tx('판정 충돌 제외', '判定冲突排除')} ${number(row.conflicted_count)}`);
  return <article className="field-daily-row" id={anchorId} tabIndex={anchorId ? -1 : undefined} onClick={() => onSearch(row, scope)}>
    <div className="field-daily-identity">
      <h2><button type="button" className="field-daily-title"
        aria-label={`${stationName} · ${fieldText(row.app, tx)} · ${basis} · ${tx('이 앱의 당일 기록 보기', '查看该程序当日记录')}`}>
        {observation ? observationLabel(row.app, tx) : fieldText(row.app, tx)}
      </button></h2>
      <p className={observation ? 'field-daily-warning' : 'field-daily-muted'}>{basis}</p>
      <p className="field-daily-station">{stationName}</p>
      <p className="field-daily-muted">{[row.station_id, binding].filter(Boolean).join(' · ')}</p>
      <div className="field-daily-badges">
        <FieldBadge tone={row.connection === 'online' ? 'success' : row.connection === 'never' ? 'neutral' : 'warning'}>{tx('앱', '程序')} · {status}</FieldBadge>
        {!row.enabled && <FieldBadge>{tx('사용 중지', '停用')}</FieldBadge>}
      </div>
      <p className="field-daily-time" title={tx('현재 마지막 수신 시각 · 상하이', '当前最后接收时间 · 上海')}>{formatFieldTime(row.last_received_at)}</p>
      {!observation && <p className="field-daily-parts" title={row.part_numbers.join(', ')}><span className="field-daily-muted">{tx('품번', '料号')}</span> {row.part_numbers.join(' · ') || '—'}</p>}
    </div>
    <HourlyChart row={observation ? { ...row, hours: observedHours(row) } : row} tx={tx} />
    <div className="field-daily-numbers">
      <dl className="field-daily-metrics">
        {uv && <Metric label={tx('트레이', '托盘')} value={empty ? '—' : number(uv.trays)} />}
        <Metric label={observation ? observationLabel(row.app, tx) : uv ? quantityLabel(row.app, tx) : tx('처리 수', '处理数')} value={productValue(metrics.processed)} />
        <Metric label={tx('불량률', '不良率')} value={metrics.defect_rate === null ? '—' : `${number(metrics.defect_rate, 2)}%`} warning={metrics.ng > 0} />
        {!observation && <Metric label={tx('작업 수', '作业数')} value={row.job_count === null ? tx('미확인', '未确认') : value(row.job_count)}
          note={row.job_basis === 'part_segments' ? tx('품번 구간', '料号区段') : row.job_basis === 'job_id' ? 'job_id' : tx('품번 전환', '料号切换')} />}
        <Metric label={tx('가동 시간', '运行时数')} value={empty ? '—' : `${number(metrics.active_hours)} h`} />
        <Metric label={uv ? tx('OK / NG(개)', 'OK / NG(件)') : 'OK / NG'} value={`${productValue(metrics.ok)} / ${productValue(metrics.ng)}`} warning={metrics.ng > 0} />
        <Metric label={tx('평균 UPH', '平均 UPH')} value={number(metrics.average_uph, 1)} />
        <Metric label={tx('최고 UPH', '最高 UPH')} value={number(metrics.peak_uph)} />
        {!uv && <Metric label={tx('오류 / 정보', '错误 / 信息')} value={`${value(metrics.error_events)} / ${value(metrics.info_events)}`} />}
      </dl>
      <ExtraMetrics row={row} observation={observation} tx={tx} />
    </div>
    <FieldAppStatus app={row.app} station={station} statusAvailable={statusAvailable} tx={tx} />
    {exclusions.length > 0 && (!observation || !row.processed) && <p className="field-daily-exclusions">{exclusions.join(' · ')}</p>}
    <span className="field-daily-open" aria-hidden="true">{tx('기록 보기', '查看记录')} ↗</span>
  </article>;
}

function DefinitionHelp({ tx }: { tx: Tx }) {
  return <details className="field-daily-help">
    <summary>{tx('숫자 정의와 표시 기준', '数值定义与显示规则')}</summary>
    <ul>
      <li>{tx('업무일: 상하이 08:00부터 다음 날 08:00 전까지, occurred_at 기준. clock_suspect 이벤트는 집계에서 빼고 건수만 따로 표시합니다. 생산 실적은 생산 모드만 집계합니다. 모드 미확인 스캔과 카메라별 판정은 참고용으로 분리합니다.', '业务日：上海 08:00 至次日 08:00 之前，以 occurred_at 为准。clock_suspect 事件不计入统计，单独显示数量；生产实绩仅统计生产模式。模式未确认的扫码及各相机判定单独列为参考。')}</li>
      <li>{tx('불량률 = NG ÷ (OK + NG). error·info는 분모에서 빼고 별도 이벤트 수로 표시합니다.', '不良率 = NG ÷ (OK + NG)。error 和 info 不计入分母，另列事件数。')}</li>
      <li>{tx('UPH = 그 시간대 처리 수(한 시간 칸). 평균 UPH = 처리 수 ÷ 가동 시간(처리가 1건 이상 있던 시간 칸 수). 실제 장비 운전 시간과는 다릅니다.', 'UPH = 该小时内处理数。平均 UPH = 处理数 ÷ 运行时数（处理数大于 0 的小时格数量），不等于设备实际运转时长。')}</li>
      <li>{tx('작업 수 = 실제 처리 기록을 발생 시각 순으로 묶은 연속 품번 구간 수입니다. 첫 품번도 1개 구간이며 A·A·B·A는 3개입니다. 업무일마다 상하이 08:00에 다시 세고, 품번이 없는 처리 기록이 있으면 미확인으로 표시합니다. 현재 모든 앱에 이 기준을 적용하며, 라벨 발행·재리딩 추적용 job_id는 작업 수에 사용하지 않습니다.', '作业数 = 将实际处理记录按发生时间排序后的连续料号区段数。首次料号也算 1 个区段，A·A·B·A 为 3 个。每个业务日上海 08:00 重新计数，若处理记录中有缺失料号，则显示未确认。当前所有程序均采用此口径，标签发送与复扫追踪的 job_id 不用于作业计数。')}</li>
      <li>{tx('전날 같은 시간의 기록이 없으면 비교선을 비웁니다. 빈 막대는 처리 기록 없음이며 통신 단절을 뜻하지 않습니다. 붉은 구간은 명시된 중단·장치 끊김 또는 현재 수신 지연 관측입니다. 과거 하트비트 전체 이력은 보관되지 않습니다.', '前一天同一小时没有记录时，比较线留空。空白柱表示没有处理记录，不代表通信断开。红色区段表示已记录的停止、设备断开或当前接收延迟；系统不保留完整历史心跳。')}</li>
      <li>{tx('계량 수량 미상은 제품 수와 불량률에서 제외합니다. 라벨 발행은 인쇄 요청 전송 수락이며 실물 인쇄 확인은 아닙니다. 재리딩 확인은 당일 정상 스캔 건수(외부·로컬 포함)입니다. 발행 후 미확인은 당일 발행분 중 업무일 종료 또는 조회 시점까지 정상 로컬 재리딩이 없는 job 수이며, 30분 넘은 미확인을 누락 추정으로 표시합니다. job 연결 정보가 없는 발행은 별도 건수로 표시합니다.', '称重数量未知时，不计入产品数和不良率。标签发送指打印请求受理，并非实物打印确认。复扫确认是当日正常扫码次数（含外部与本机标签）。发送后未确认是当日发送标签截至业务日结束或查询时点仍无本机正常复扫的 job 数，超过 30 分钟的列为疑似漏扫。没有 job 关联信息的发送另列次数。')}</li>
      <li>{tx('같은 라벨의 중복 스캔은 별도로 세며 재리딩 확인·불일치에 포함하지 않습니다. 중복 스캔으로 제품 수·불량률·작업 수가 늘어나지 않습니다.', '同一标签的重复扫码单独计数，不计入复扫确认或不符。重复扫码不会增加产品数、不良率或作业数。')}</li>
      <li>{tx('현재 비전 앱은 처리 시간을 보내지 않아 p95는 미수집입니다. 바코드 앱의 불일치는 현재 전송되는 제품군 불일치 기준입니다.', '当前视觉程序未上报处理时间，因此 p95 显示未采集。条码不符按当前上报的产品组不符统计。')}</li>
    </ul>
    <table>
      <thead><tr><th>{tx('앱', '程序')}</th><th>{tx('1개 처리 기준', '处理单位')}</th></tr></thead>
      <tbody>
        <tr><td>{tx('계량·라벨', '称重与标签')}</td><td>weigh.result · detail.quantity {tx('제품 수', '产品数')}</td></tr>
        <tr><td>{tx('백커버·Stand 비전', '后盖与支架视觉')}</td><td>vision.cycle · 1 {tx('사이클', '周期')}</td></tr>
        <tr><td>{tx('UV 비전', 'UV 视觉')}</td><td>{tx('검사 1건을 1트레이로 셉니다. 제품 수에는 판정 대기 제품을 포함하고 빈자리와 수량 미확인 트레이는 제외합니다. OK·NG와 UPH는 제품 기준입니다.', '每次检验计 1 盘。产品数包含待判定产品，不计空位和数量未确认的托盘。OK、NG 和 UPH 按产品统计。')}</td></tr>
        <tr><td>{tx('촬영', '拍摄')}</td><td>capture.pair / capture.single · 1 {tx('기록', '记录')}</td></tr>
        <tr><td>{tx('바코드', '条码')}</td><td>scan.recorded · 1 {tx('스캔', '次扫码')}</td></tr>
      </tbody>
    </table>
  </details>;
}

export default function FieldDailySummaryView({ data, stations = [], statusAvailable = true, onSearch, tx }: {
  data: FieldDailySummary;
  stations?: FieldOverviewStation[];
  statusAvailable?: boolean;
  onSearch: FieldDailySearch;
  tx: Tx;
}) {
  const byStation = new Map(stations.map(station => [station.station_id, station]));
  const firstRows = firstStationRowIndexes(data.rows);
  return <section className="field-daily" aria-label={tx('앱별 하루 요약', '各程序每日摘要')}>
    <div className="field-daily-toolbar">
      <p><strong>{data.rows.length}</strong> {tx('개 앱', '个程序')} <span className="field-daily-muted">· {tx('행을 눌러 기록 확인', '点击行查看记录')}</span></p>
      <div className="field-daily-legend">
        <span><i className="field-daily-legend-bar" />{data.business_date}</span>
        <span><i className="field-daily-legend-line" />{tx('전날', '前一天')} {data.comparison_date}</span>
        <span><i className="field-daily-legend-gap" />{tx('중단·끊김 관측', '停止或断开观测')}</span>
      </div>
    </div>
    {!data.rows.length && <FieldNotice>{tx('선택한 범위에 등록된 앱이 없습니다.', '所选范围内无已登记程序。')}</FieldNotice>}
    <div className="field-daily-list">{data.rows.flatMap((row, index) => {
      const entries = row.observation
        ? row.processed ? [undefined, row.observation] : [row.observation]
        : [undefined];
      return entries.map((observation, position) => <DailyRow
        key={`${row.station_id}/${row.app}/${observation ? 'observed' : 'production'}`}
        row={row} observation={observation}
        anchorId={!position && firstRows.get(row.station_id) === index ? stationDetailId(row.station_id) : undefined}
        station={byStation.get(row.station_id)} statusAvailable={statusAvailable} onSearch={onSearch} tx={tx} />);
    })}</div>
    <div className="field-daily-footer"><DefinitionHelp tx={tx} /><p>{tx('집계 시각', '统计时间')} {formatFieldTime(data.generated_at)}</p></div>
  </section>;
}
