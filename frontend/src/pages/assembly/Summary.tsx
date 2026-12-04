import { ChevronRight } from 'lucide-react';
import { useAssemblyReportsSummary } from '../../hooks/useAssemblyReports';
import { useLang } from '../../i18n';
import '../../styles/assembly-summary.css';

const number = (value: number | null | undefined, digits = 1) => value == null ? '—'
  : value.toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits });
function Delta({ value, suffix, title }: { value: number | null; suffix: string; title: string }) {
  return <small className={`assembly-kpi-delta${value !== null && value < 0 ? ' is-negative' : ''}`} title={title}>
    {value === null ? 'Δ —' : `${value >= 0 ? '+' : ''}${number(value)}${suffix}`}
  </small>;
}

export default function AssemblySummaryPage({ date, active, onShortfall }: {
  date: string | null; active: boolean; onShortfall: () => void;
}) {
  const { lang } = useLang();
  const zh = lang === 'zh';
  const { data: kpis, isPending, isError, refetch } = useAssemblyReportsSummary(date);
  if (isError) return <div className="assembly-kpis-status" role="alert">
    <span>{zh ? '无法加载所选日期指标。' : '선택일 지표를 불러오지 못했습니다.'}</span>
    <button type="button" onClick={() => { void refetch(); }}>{zh ? '重试' : '다시 시도'}</button>
  </div>;
  if (!kpis) return <div className="assembly-kpis-status" role="status" aria-busy={Boolean(date) && isPending}>
    {date ? (zh ? '正在查询所选日期指标…' : '선택일 지표를 조회하고 있습니다…') : (zh ? '请选择生产日期。' : '생산 날짜를 선택하세요.')}
  </div>;
  const basis = (days: number) => zh ? `相比此前 ${days} 个记录日的日均值` : `직전 ${days}기록일 일별 평균 대비`;
  const achievementBasis = basis(kpis.achievement.comparisonDays);
  const upphBasis = basis(kpis.upph.comparisonDays);
  const labels = { processing: zh ? '加工' : '가공', injection: zh ? '注塑' : '사출', outsourcing: zh ? '外协' : '외주' };
  const defectDetail = [...kpis.defects.categories.map(category => `${labels[category.key]} ${number(category.quantity, 0)} (${number(category.share)}%)`),
    `${zh ? '来料小计（注塑+外协）' : '입고 소계(사출+외주)'} ${number(kpis.defects.incoming.quantity, 0)} (${number(kpis.defects.incoming.share)}%)`].join('\n');
  const major = kpis.defects.major;
  return <section className="assembly-kpis" aria-label={zh ? '所选日期关键指标' : '선택일 핵심 지표'}>
    <div className="assembly-kpi" title={`${achievementBasis}\n${kpis.comparisonDates.join(', ')}\n${zh ? '此前均值' : '직전 평균'} ${number(kpis.achievement.previousMean)}%`}>
      <span>{zh ? '达成率' : '달성률'}<small>{kpis.achievement.comparisonDays ? (zh ? `前${kpis.achievement.comparisonDays}记录日比` : `직전 ${kpis.achievement.comparisonDays}기록일 대비`) : (zh ? '记录日均值比' : '기록일 평균 대비')}</small></span>
      <div><strong>{number(kpis.achievement.value)}<em>%</em></strong><Delta value={kpis.achievement.deltaPp} suffix="%p" title={achievementBasis}/></div>
    </div>
    <button type="button" className="assembly-kpi assembly-kpi--filter" aria-pressed={active} onClick={onShortfall} disabled={!active && kpis.shortfall.count === 0}
      title={zh ? '同一完整品号当日计划与实际之和比较，点击筛选表格' : '동일 품번의 당일 계획·실적 합계 비교 · 클릭하여 표 필터'}>
      <span>{zh ? '未达品号' : '미달 품번'}<ChevronRight size={13}/></span>
      <div><strong>{number(kpis.shortfall.count, 0)}<em>{zh ? '个' : '개'}</em></strong><small>{zh ? '未达' : '미달'} {number(kpis.shortfall.quantity, 0)}{zh ? '件' : '개'}</small></div>
    </button>
    <div className="assembly-kpi assembly-kpi--defect" tabIndex={0} title={defectDetail}>
      <span>{zh ? '不良率' : '불량률'}<small>{zh ? '类型占比' : '유형 비중'}</small></span>
      <div><strong>{number(kpis.defects.rate, 2)}<em>%</em></strong><div className="assembly-defect-mix" aria-label={defectDetail}>
        <div>{kpis.defects.categories.map(category => <i key={category.key} className={`is-${category.key}`} style={{ width: `${category.share ?? 0}%` }}/>)}</div>
        <span className="assembly-defect-major">{major ? <>{zh ? '主要' : '주요'} {labels[major.key]} <b>{number(major.share, 0)}%</b></> : '—'}</span>
      </div></div>
    </div>
    <div className="assembly-kpi" title={`${upphBasis}\n${zh ? '总实际数量 ÷ 总人时；此前日均值' : '총 실적 ÷ 총 인시 · 직전 일평균'} ${number(kpis.upph.previousMean)}`}>
      <span>{zh ? '平均 UPPH' : '평균 UPPH'}</span><div><strong>{number(kpis.upph.value)}</strong><Delta value={kpis.upph.deltaPercent} suffix="%" title={upphBasis}/></div>
    </div>
    <div className="assembly-kpi" title={`${kpis.lines.values.join(', ')}\n${zh ? '人数为每条记录平均投入，不是去重总人数。' : '인원은 기록당 평균 투입인원입니다.'}`}>
      <span>{zh ? '产线 / 平均人数' : '라인 / 평균 투입'}</span><div><strong>{kpis.lines.count}<em>{zh ? '条' : '개'}</em><i>/</i>{number(kpis.staffing.averagePerRecord)}<em>{zh ? '人' : '명'}</em></strong></div>
    </div>
  </section>;
}
