import { ChevronRight } from 'lucide-react';
import { useLang } from '@/i18n';
import type { InjectionOverviewMetric, InjectionProductionOverview } from './production-overview';
import { overviewNumber as number, overviewSigned as signed } from './overview-format';

export default function InjectionProductionKpis({ data, attentionOnly, onAttentionToggle }: {
  data: InjectionProductionOverview; attentionOnly: boolean; onAttentionToggle: () => void;
}) {
  const { lang } = useLang();
  const tx = (ko: string, zh: string) => lang === 'zh' ? zh : ko;
  const kpi = data.page_kpis;
  const closed = data.scope.is_closed;
  const issueLabel = closed ? tx('미달', '未达') : tx('지연', '进度落后');
  const comparisonTitle = (metric: InjectionOverviewMetric) => tx(`직전 7가동일 중 유효 ${metric.valid_day_count}일의 일별 지표 평균`, `前7个开机日中有效${metric.valid_day_count}日的每日指标平均值`);
  const comparison = (metric: InjectionOverviewMetric, deltaUnit: string, digits = 1) => <small title={comparisonTitle(metric)}><b className={`ipo-delta ${metric.delta === null || Math.abs(metric.delta) < .05 ? 'neutral' : metric.delta > 0 ? 'good' : 'warn'}`}>{signed(metric.delta, lang)}{metric.delta === null ? '' : deltaUnit}</b> · {tx('직전 평균', '此前平均')} {number(metric.comparison, lang, digits)}{metric.comparison === null || digits === 0 ? '' : '%'}</small>;
  const paceLabel = { ahead: tx('앞섬', '领先'), behind: tx('뒤처짐', '落后'), on_track: tx('진도 내', '进度正常'), no_plan: tx('계획 없음', '无计划') }[kpi.pace_status];
  const paceTone = kpi.pace_status === 'behind' ? 'warn' : kpi.pace_status === 'ahead' ? 'good' : 'neutral';
  return <section className="ipo-kpis" aria-label={tx('선택 업무일 KPI', '所选业务日指标')}>
    <div title={closed ? comparisonTitle(kpi.achievement) : tx('업무일 경과 시간 진도와 비교 · 5%p 초과 차이는 앞섬/뒤처짐', '与业务日时间进度比较 · 超过5个百分点为领先或落后')}><span>{tx('계획 달성률', '计划达成率')}</span><strong>{number(kpi.achievement.value, lang, 1)}<em>{kpi.achievement.value === null ? '' : '%'}</em></strong>
      {closed ? comparison(kpi.achievement, '%p') : <small>{tx('시간 진도', '时间进度')} {number(data.scope.time_progress_rate, lang, 1)}{data.scope.time_progress_rate === null ? '' : '%'} · <b className={paceTone}>{paceLabel}{kpi.gap_to_time_rate_pp === null ? '' : ` ${number(Math.abs(kpi.gap_to_time_rate_pp), lang, 1)}%p`}</b></small>}</div>
    <div title={closed ? comparisonTitle(kpi.observed_qty) : tx('관측 수량 = MES shots × Cavity · 계획 순번 배분. 시간 기준 수량은 경과 진도에 따른 기대량.', '观测数量 = MES模次 × 穴数，按计划顺序分配。时间基准数量为按时间进度的预期数量。')}><span>{tx('관측 생산량', '观测产量')}</span><strong>{number(kpi.observed_qty.value, lang)}<em>{kpi.observed_qty.value === null ? '' : 'ea'}</em></strong>
      {closed ? comparison(kpi.observed_qty, '%', 0) : <small>{tx('시간 기준', '时间基准')} {number(kpi.expected_qty_by_time, lang)} · <b className={kpi.gap_to_time_qty === null ? 'neutral' : kpi.gap_to_time_qty < 0 ? 'warn' : 'good'}>{signed(kpi.gap_to_time_qty, lang, 0)}{kpi.gap_to_time_qty === null ? '' : ' ea'}</b></small>}{kpi.mes_missing_machines > 0 && <small className="ipo-mes-missing">{tx(`MES 없음 ${kpi.mes_missing_machines}대`, `${kpi.mes_missing_machines}台无MES数据`)}</small>}</div>
    <div title={tx('실측 C/T가 기준보다 5% 이상 느린 고유 Part 수. 기준 또는 실측이 없는 행 제외.', '实测C/T比基准慢5%以上的唯一品号数；排除无基准或实测值的行。')}><span>{tx('C/T 느림 Part', 'C/T偏慢品号')}</span><strong className="warn">{number(kpi.ct_slow_parts.value, lang)}<em>{kpi.ct_slow_parts.value === null ? '' : tx('개', '个')}</em></strong><small>{tx('기준=최근 20회 평균', '基准=最近20次平均')}</small></div>
    <div title={`${comparisonTitle(kpi.ct_efficiency)} · ${tx('기준은 선택일 이전 120일 중 최근 20생산일의 총 관측초 / 총 인정샷 (5생산일 이상). 효율은 유효 관측의 기준 C/T × 인정샷 합 / 관측초 합.', '基准为所选日期之前120天内最近20个生产日的总观测秒数 / 总有效模次（至少5个生产日）。效率为有效观测的基准C/T×有效模次之和 / 观测秒数之和。')}`}><span>{tx('C/T 효율', 'C/T效率')}</span><strong>{number(kpi.ct_efficiency.value, lang, 1)}<em>{kpi.ct_efficiency.value === null ? '' : '%'}</em></strong>{comparison(kpi.ct_efficiency, '%p')}</div>
    <div title={tx(`계획 설비의 유효 수집 시간 가중 · 미수집 ${number(kpi.missing_minutes, lang)}분 제외`, `按计划设备的有效采集时间加权 · 排除未采集${number(kpi.missing_minutes, lang)}分钟`)}><span>{tx('설비 가동률', '设备开机率')}</span><strong>{number(kpi.utilization.value, lang, 1)}<em>{kpi.utilization.value === null ? '' : '%'}</em></strong><small>{tx('가동', '开机')} {kpi.running_machines}/{kpi.planned_machines}{tx('대', '台')} · {tx('비가동 합', '停机合计')} {number(kpi.idle_minutes === null ? null : kpi.idle_minutes / 60, lang, 1)}{kpi.idle_minutes === null ? '' : 'h'}</small></div>
    <button type="button" className={attentionOnly ? 'is-active' : ''} aria-pressed={attentionOnly} onClick={onAttentionToggle} title={closed ? tx('계획보다 관측 실적이 적은 행만 표시', '仅显示观测实绩低于计划的行') : tx('순번별 시간 기대 진도보다 5%p 초과 뒤처진 행만 표시. 후순위 대기 제외.', '仅显示比顺序分配的时间预期进度落后超过5个百分点的行；不含后续等待行。')}><span>{issueLabel} Part<ChevronRight size={14} /></span><strong>{number(kpi.attention_parts.value, lang)}<em>{kpi.attention_parts.value === null ? '' : tx('개', '个')}</em></strong><small>{attentionOnly ? tx('필터 해제', '清除筛选') : tx(`표에서 ${issueLabel} 품번만 보기`, `仅显示${issueLabel}品号`)}</small></button>
  </section>;
}
