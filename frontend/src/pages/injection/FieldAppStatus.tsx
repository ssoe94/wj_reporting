import { clockMinutes, fieldDeviceText, fieldText, formatFieldTime } from '@/domains/field-monitoring/labels';
import type { Tx } from '@/domains/field-monitoring/labels';
import type { FieldOverviewStation } from '@/domains/field-monitoring/model';

function stateTone(state: string) {
  if (state === 'connected' || state === 'running') return 'success';
  if (state === 'fault' || state === 'error') return 'danger';
  if (state === 'disconnected' || state === 'stopped') return 'warning';
  return 'neutral';
}

/** The most recent heartbeat may be stale; production-day totals remain in the summary row. */
export default function FieldAppStatus({ app, station, statusAvailable = true, tx }: {
  app: string;
  station?: FieldOverviewStation;
  statusAvailable?: boolean;
  tx: Tx;
}) {
  const observed = statusAvailable && station?.last_heartbeat_at ? station : undefined;
  const live = observed?.connection === 'online';
  const status = observed?.app_status.find(item => item.app === app);
  const devices = observed?.devices.filter(item => item.app === app) ?? [];
  const outbox = observed?.outbox;
  const unknown = tx('미확인', '未确认');

  return <div className="field-app-current" aria-label={tx('최근 수신한 앱·PC·장치 상태', '最近接收的程序、电脑与设备状态')}>
    {observed && !live && <p className="mb-1 text-[var(--wj-warning)]">
      {tx('마지막 보고', '最后报告')} {formatFieldTime(observed.last_heartbeat_at)} · {tx('현재 앱·장치 상태는 미확인입니다.', '当前程序与设备状态未确认。')}
    </p>}
    <div className="field-app-current-line">
      <div className="field-app-status-line">
        <span className="field-app-current-label">{live ? tx('현재 앱', '当前程序') : tx('마지막 앱 상태', '上次程序状态')}</span>
        {status ? <>
          <span className={`field-app-state field-app-state--${live ? stateTone(status.state) : 'neutral'}`}>{fieldText(status.state, tx)}</span>
          <span>{fieldText(status.mode, tx)}</span>
          <span className="field-app-version">{status.version ? `v${status.version}` : tx('버전 미확인', '版本未确认')}</span>
          <span className="field-app-current-time"><span>{tx('마지막 작업', '最后作业')}</span> {formatFieldTime(status.last_work_at)}</span>
        </> : <span className="field-daily-muted">{statusAvailable ? tx('상태 미수신', '尚未收到状态') : tx('현재 상태 미확인', '当前状态未确认')}</span>}
      </div>
      <div className="field-app-outbox">
        <span className="field-app-current-label">{tx('PC 미전송', '电脑待发送')}</span>
        <strong>{outbox?.pending_count == null ? unknown : outbox.pending_count.toLocaleString('en-US')}</strong>
        {outbox && <span className={['blocked', 'storage_pressure'].includes(outbox.state) ? 'field-daily-warning' : 'field-daily-muted'}>{fieldText(outbox.state, tx)}</span>}
        {(outbox?.oldest_occurred_at || (outbox?.pending_count ?? 0) > 0) && <span className="field-app-current-time">
          <span>{tx('가장 오래된 기록', '最早记录')}</span> {outbox?.oldest_occurred_at ? formatFieldTime(outbox.oldest_occurred_at) : unknown}
        </span>}
      </div>
    </div>
    <div className="field-app-device-line">
      <span className="field-app-current-label">{tx('장치 · 마지막 입력', '设备 · 最后输入')}</span>
      {devices.length ? <ul className="field-app-devices">
        {devices.map(device => <li key={device.device}>
          <span className={`field-app-state field-app-state--${live ? stateTone(device.state) : 'neutral'}`}>
            <span className="field-app-state-dot" aria-hidden="true" />
            <span title={device.device}>{fieldDeviceText(device.device, tx)}</span>
            <span>{fieldText(device.state, tx)}</span>
          </span>
          <span className="field-app-device-time">{device.last_input_at ? formatFieldTime(device.last_input_at) : unknown}</span>
        </li>)}
      </ul> : <span className="field-daily-muted">{statusAvailable ? tx('장치 상태 미수신', '尚未收到设备状态') : unknown}</span>}
    </div>
    {!!observed?.warnings.length && <div className="field-app-warning-line">
      <span className="field-app-current-label">{tx('PC 경고', '电脑告警')}</span>
      <ul className="field-app-warnings">
        {observed.warnings.map(code => <li key={code}>
          {fieldText(code, tx)}
          {code === 'clock_offset' && observed.clock_offset_seconds !== null
            ? ` ${clockMinutes(observed.clock_offset_seconds)} ${tx('분', '分钟')}` : ''}
        </li>)}
      </ul>
    </div>}
  </div>;
}
