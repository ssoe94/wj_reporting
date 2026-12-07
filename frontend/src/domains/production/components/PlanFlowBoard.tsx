import { useEffect, type ReactNode } from 'react';
import { Button } from '@/components/ui/button';
import { PLAN_FLOW_COPY, PLAN_FLOW_STAGES, extractFlowMachineNumber, flowAttention, flowNextTask, flowState, flowTrack,
  type FlowAttention, type FlowItem, type FlowState, type PlanFlowStage } from '../plan-flow-board';
import { planConfirmationTime, planPeriodTitle } from '../plan-workflow-service';
import type { LifecycleData } from '../plan-lifecycle';
import type { WorkflowRequest } from '../plan-workflow-api';
import type { AppLanguage } from '@/shared/i18n/language';
export type PlanFlowItem = FlowItem & { request?: WorkflowRequest; mesId: string | null; dispatchText: string; creationBlocker?: string };
export type PlanFlowFilter = 'all' | PlanFlowStage | `attention:${FlowAttention}`;
type Props = { language: AppLanguage; items: PlanFlowItem[]; pilots: string[]; lifecycle?: LifecycleData;
  selectedKey: string | null; filter: PlanFlowFilter; onFilter: (filter: PlanFlowFilter) => void;
  onSelect: (item: PlanFlowItem | null) => void; action: (item: PlanFlowItem, state: FlowState) => ReactNode;
  status: (item: PlanFlowItem, state: FlowState) => string; detail: (more: ReactNode) => ReactNode; lifecycleDetail: ReactNode;
  manual: ReactNode; actions: ReactNode; locked: boolean; latestUploadAt?: string | null };
const attentionNames: Record<FlowAttention, [string, string]> = {
  part: ['품번·계획 확인', '品号·计划核对'], materials: ['원료 미조회·BOM 없음', '未读原料·缺BOM'],
  backlog: ['이전 工单 미마감', '前序工单未关闭'], changes: ['계획 변경 대기', '计划变更待处理'],
  review: ['권한·결과 재조회', '权限·结果复查'],
};
export function PlanFlowBoard({ language, items, pilots, lifecycle, selectedKey, filter, onFilter, onSelect,
  action, status, detail, lifecycleDetail, manual, actions, locked, latestUploadAt }: Props) {
  const zh = language === 'zh';
  const entries = items.map(item => ({ item, state: flowState(item, pilots, lifecycle) }));
  const selected = entries.find(entry => entry.item.group.key === selectedKey);
  const next = flowNextTask(entries.map(entry => entry.state));
  const visible = entries.filter(entry => selected?.item === entry.item || filter === 'all'
    || (filter.startsWith('attention:') ? flowAttention(entry.item, entry.state, lifecycle).includes(filter.slice(10) as FlowAttention) : entry.state.stage === filter));
  const machines = [...new Set(visible.map(entry => entry.item.group.machine_name))].sort((a, b) =>
    (extractFlowMachineNumber(a) ?? Infinity) - (extractFlowMachineNumber(b) ?? Infinity) || a.localeCompare(b));
  useEffect(() => {
    if (!selectedKey) return;
    const close = (event: KeyboardEvent) => { if (event.key === 'Escape' && !locked) onSelect(null); };
    window.addEventListener('keydown', close); return () => window.removeEventListener('keydown', close);
  }, [selectedKey, locked, onSelect]);
  return <>
    <div className="plan-flow__stages" role="group" aria-label={zh ? '当前阶段筛选' : '현재 단계 필터'}>
      {PLAN_FLOW_STAGES.map((stage, index) => <button type="button" key={stage} data-stage={stage} aria-pressed={filter === stage}
        onClick={() => onFilter(filter === stage ? 'all' : stage)} disabled={locked}>
        <span><b>{index + 1} {PLAN_FLOW_COPY[stage].name[zh ? 1 : 0]}</b><strong>{entries.filter(entry => entry.state.stage === stage).length}</strong></span>
        <small>{PLAN_FLOW_COPY[stage].owner[zh ? 1 : 0]}</small>
      </button>)}
    </div>
    <div className="plan-flow__next"><span className="production-progress-chip" data-tone="info">{next ? PLAN_FLOW_COPY[next.stage].owner[zh ? 1 : 0].split(' · ')[0] : (zh ? '完成' : '완료')}</span>
      <strong title={next ? `${PLAN_FLOW_COPY[next.stage].name[zh ? 1 : 0]} ${next.count}` : ''}>{next
        ? `${PLAN_FLOW_COPY[next.stage].name[zh ? 1 : 0]} ${next.count}${zh ? '项' : '건'}${next.pilotCount ? (zh ? ` · 试点 ${next.pilotCount}项优先 (08:00 开工)` : ` · 시범 ${next.pilotCount}건 먼저 (08:00 开工)`) : ''}`
        : (zh ? '当前没有待办' : '현재 남은 작업 없음')}</strong><div className="plan-flow__next-actions">{actions}</div></div>
    <div className="plan-flow__attention">
      <div><b>{zh ? '需确认' : '확인 필요'}</b>{(Object.keys(attentionNames) as FlowAttention[]).map(kind => {
        const count = entries.filter(entry => flowAttention(entry.item, entry.state, lifecycle).includes(kind)).length;
        return !!count && <button type="button" className="production-progress-chip" data-tone={kind === 'part' || kind === 'review' ? 'danger' : 'warning'} key={kind}
          aria-pressed={filter === `attention:${kind}`} disabled={locked} onClick={() => onFilter(filter === `attention:${kind}` ? 'all' : `attention:${kind}`)}>{attentionNames[kind][zh ? 1 : 0]} {count}</button>;
      })}{filter !== 'all' && <Button size="sm" variant="ghost" disabled={locked} onClick={() => onFilter('all')}>{zh ? '全部' : '전체'}</Button>}</div>
      <div className="plan-flow__legend"><span><i data-tone="done" />{zh ? '完成' : '완료'}</span><span><i data-tone="current" />{zh ? '当前' : '현재'}</span>
        <span><i data-tone="blocked" />{zh ? '受阻' : '막힘'}</span><span><i data-tone="pending" />{zh ? '等待' : '대기'}</span><span><i data-tone="off" />{zh ? '未接MES' : 'MES 연동 전'}</span>
        <span>{zh ? '计划›原料›工单›开工›报工›完工›入库' : '계획›원료›工单›开工›报工›完工›입고'}</span></div>
    </div>
    {manual}
    <div className="plan-flow__layout"><div className="plan-flow__lanes">
      <div className="plan-flow__table-head">{(zh ? ['序号', '品号／产品信息', '数量', '进度', '当前状态', '操作'] : ['순번', '품번 / 제품 정보', '수량', '진행 단계', '현재 상태', '작업']).map(label => <span key={label}>{label}</span>)}</div>
      {machines.map(machine => {
        const rows = visible.filter(entry => entry.item.group.machine_name === machine).sort((a, b) =>
          (a.item.group.sequence ?? a.item.rows[0]?.sequence ?? Infinity) - (b.item.group.sequence ?? b.item.rows[0]?.sequence ?? Infinity));
        const number = extractFlowMachineNumber(machine), pilot = pilots.includes(machine);
        const firstSequence = Math.min(...items.filter(item => item.group.machine_name === machine).map(item => item.group.sequence ?? item.rows[0]?.sequence ?? Infinity));
        return <section className="plan-flow__lane" key={machine} aria-label={machine}>
          <header><strong>{machine}</strong><span>{number === null ? '' : `${number}${zh ? '号机' : '호기'}`}</span>
            <span className="production-progress-chip" data-tone={pilot ? 'info' : 'idle'}>{pilot ? (zh ? '试点 · MES 工单联动' : '시범 · MES 工单 연동') : (zh ? '非试点 · 仅原料确认' : '시범 외 · 원료 확정까지')}</span>
            <span className="plan-flow__lane-count">{rows.length}{zh ? '项' : '건'} · {zh ? '原料待确认' : '원료 대기'} {rows.filter(entry => entry.state.stage === 'materials' && !entry.state.complete).length}</span></header>
          {rows.map(({ item, state }) => {
            const row = item.rows[0], seq = item.group.sequence ?? row?.sequence;
            const meta = [row?.lot_no, row?.model_name, row?.part_spec].filter(value => value && value !== '-').join(' · ');
            const current = status(item, state);
            const previous = Math.max(...items.filter(other => other.group.machine_name === machine)
              .map(other => other.group.sequence ?? other.rows[0]?.sequence ?? Infinity).filter(value => value < (seq ?? -Infinity)));
            const note = state.stage === 'materials' && pilot ? (seq === firstSequence ? '08:00 开工'
              : Number.isFinite(previous) ? `${zh ? '序号' : '순번'} ${previous} 完工 ${zh ? '后' : '후'}` : (zh ? '需核对序号' : '순번 확인 필요')) : PLAN_FLOW_COPY[state.stage].owner[zh ? 1 : 0];
            return <div className={`plan-flow__row${selectedKey === item.group.key ? ' is-selected' : ''}`} data-group-key={item.group.key}
              data-alert={state.blocked ? 'blocked' : state.attention ? 'attention' : undefined} key={item.group.key}
              onClick={() => !locked && onSelect(item)} onKeyDown={event => { if (event.target === event.currentTarget && ['Enter', ' '].includes(event.key) && !locked) { event.preventDefault(); onSelect(item); } }}
              tabIndex={0} role="group" aria-label={`${machine} ${zh ? '序号' : '순번'} ${seq ?? '—'} ${item.group.part_no} ${current}`}>
              <span className="plan-flow__seq" title={`${zh ? '序号' : '순번'} ${seq ?? '—'}`}><b>{seq ?? '—'}</b></span>
              <div className="plan-flow__part" title={[item.group.part_no, meta].filter(Boolean).join(' · ')}><strong>{item.group.part_no || (zh ? '无品号' : '품번 없음')}</strong><span>{meta}</span></div>
              <strong className="plan-flow__quantity">{Number.isFinite(Number(item.group.quantity)) ? Number(item.group.quantity).toLocaleString(zh ? 'zh-CN' : 'ko-KR') : '—'}</strong>
              <span className="plan-flow__track" role="img" aria-label={`${zh ? '当前' : '현재'}: ${current}`} title={`${PLAN_FLOW_COPY[state.stage].name[zh ? 1 : 0]} · ${current}`}>
                {flowTrack(state).map((tone, index) => <i key={index} data-tone={tone} />)}</span>
              <span className="plan-flow__status" data-tone={state.blocked ? 'blocked' : state.complete ? 'done' : 'current'} title={`${current} · ${note}`}><b>{current}</b><span> · {note}</span></span>
              <div className="plan-flow__action" onClick={event => event.stopPropagation()}>{action(item, state)}</div>
            </div>;
          })}
        </section>;
      })}
      {!visible.length && <p className="plan-flow__empty">{zh ? '没有符合条件的计划。' : '조건에 맞는 계획이 없습니다.'}</p>}
    </div>
    {selected && <button type="button" className="plan-flow__scrim" aria-label={zh ? '关闭详情' : '상세 닫기'} disabled={locked} onClick={() => onSelect(null)} />}
    <aside className={`plan-flow__detail ui-card${selected ? ' is-open' : ''}`} aria-label={zh ? '计划详情' : '계획 상세'}>
      {selected ? <>
        <header><div><h4 title={`${selected.item.group.machine_name} · ${selected.item.group.sequence ?? '—'} · ${selected.item.group.part_no}`}>{selected.item.group.machine_name} · {zh ? '序号' : '순번'} {selected.item.group.sequence ?? selected.item.rows[0]?.sequence ?? '—'} · {selected.item.group.part_no || '—'}</h4>
          <p title={planPeriodTitle(selected.item.group)}>{selected.item.group.quantity.replace(/\.0+$/, '')}{zh ? '个' : '개'} · {selected.item.group.planned_start.slice(5, 10)} 08:00 → {selected.item.group.planned_end.slice(5, 10)} 08:00</p></div>
          <Button size="sm" variant="ghost" disabled={locked} aria-label={zh ? '关闭详情' : '상세 닫기'} onClick={() => onSelect(null)}>×</Button></header>
        <section className="plan-flow__detail-section">{detail(<>
        <section className="plan-flow__detail-section"><h4>{zh ? '进度流程' : '진행 흐름'}</h4>
          <ol className="plan-flow__timeline">{PLAN_FLOW_STAGES.map((stage, index) => {
            const approval = selected.item.rows[0]?.approval;
            let value = PLAN_FLOW_COPY[stage].owner[zh ? 1 : 0], at = '';
            if (stage === 'plan') at = latestUploadAt ? planConfirmationTime(latestUploadAt) : '';
            if (stage === 'materials' && approval) { value = approval.actor_name || '—'; at = planConfirmationTime(approval.approved_at); }
            if (stage === 'order') value = selected.item.group.work_order_code || (selected.state.pilot ? (zh ? '确认原料后' : '원료 확정 후') : (zh ? '非试点 · 不创建' : '시범 외 · 생성 안 함'));
            if (stage === 'start' && selected.state.pilot) at = `${selected.item.group.planned_start.slice(5, 10)} 08:00 (${zh ? '计划' : '예정'})`;
            if (stage === 'finish' && selected.state.pilot) at = `${selected.item.group.planned_end.slice(5, 10)} 08:00 (${zh ? '计划' : '예정'})`;
            if (stage === 'report') value = `${zh ? '报工' : '보고'} ${selected.state.lifecycle?.reported_quantity ?? '—'}`;
            if (stage === 'inbound') value = `${zh ? '入库' : '입고'} ${selected.state.lifecycle?.inbound_quantity ?? '—'}`;
            const events = selected.state.lifecycle?.stage_events || [];
            const event = [...events].reverse().find(event => stage === 'order' ? ['dispatched', 'created'].includes(event.stage)
              : stage === 'start' ? event.stage === 'started' : stage === 'finish' ? ['closed', 'finished'].includes(event.stage) : false);
            if (event) { at = `${planConfirmationTime(event.confirmed_at)} (${zh ? '核验' : '확인'})`; if (event.actor_name) value = `${value} · ${event.actor_name}`; }
            if (stage === 'start' && selected.state.lifecycle?.actual_started_at) at = `${planConfirmationTime(selected.state.lifecycle.actual_started_at)} (${zh ? '实际' : '실제'})`;

            return <li key={stage} title={`${value} ${at}`}><i data-tone={flowTrack(selected.state)[index]} /><b>{PLAN_FLOW_COPY[stage].name[zh ? 1 : 0]}</b><span>{value}</span>{at && <small>{at}</small>}</li>;
          })}</ol>
        </section>
        {lifecycleDetail}
        <details className="plan-flow__detail-section"><summary>{zh ? 'MES连接·计划版本' : 'MES 연결·계획 버전'}</summary><p>{selected.item.group.work_order_code || '—'}{selected.item.mesId ? ` · MES #${selected.item.mesId}` : ''}</p>
          {selected.item.rows.map(row => <p key={row.uid}>v{row.version} · {row.identity_state} · {row.uid}</p>)}{selected.item.dispatchText && <p>{selected.item.dispatchText}</p>}</details>
        </>)}</section>
      </> : <p className="plan-flow__empty">{zh ? '选择一行查看流程及原料。' : '행을 누르면 진행 흐름과 원료 선택이 나옵니다.'}</p>}
    </aside></div>
  </>;
}
