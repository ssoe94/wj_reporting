import type { WorkflowGroup, WorkflowRow } from './plan-workflow-api';
import { lifecycleBacklogNeedsAttention, type LifecycleData, type LifecycleRow, type LifecycleStage } from './plan-lifecycle.ts';
import type { PlanWorkflowStage } from './plan-workflow-service';

export const PLAN_FLOW_STAGES = ['plan', 'materials', 'order', 'start', 'report', 'finish', 'inbound'] as const;
export type PlanFlowStage = typeof PLAN_FLOW_STAGES[number];
export type PlanFlowTone = 'pending' | 'current' | 'done' | 'blocked' | 'off';
export const PLAN_FLOW_COPY: Record<PlanFlowStage, { name: [string, string]; owner: [string, string] }> = {
  plan: { name: ['계획 확인', '计划确认'], owner: ['徐佳', '徐佳'] },
  materials: { name: ['원료 확정', '原料确认'], owner: ['韦凯', '韦凯'] },
  order: { name: ['工单·下发', '工单·下发'], owner: ['徐佳 · 시범 설비', '徐佳 · 试点设备'] },
  start: { name: ['开工', '开工'], owner: ['08:00 자동', '08:00 自动'] },
  report: { name: ['생산·报工', '生产·报工'], owner: ['현장 MES', '现场 MES'] },
  finish: { name: ['完工·마감', '完工·关闭'], owner: ['익일 08:00 자동', '次日 08:00 自动'] },
  inbound: { name: ['입고', '入库'], owner: ['창고', '仓库'] },
};
/** Stored lifecycle milestones map to the next current work stage; complete is all done. */
export const LIFECYCLE_FLOW_MAP: Record<LifecycleStage, PlanFlowStage> = {
  draft: 'materials', material: 'order', created: 'order', dispatched: 'start', started: 'report',
  finished: 'finish', closed: 'inbound', complete: 'inbound',
};
export type FlowItem = { group: WorkflowGroup; rows: WorkflowRow[]; stage: PlanWorkflowStage;
  requestState?: string | null; dispatchState?: string; creationPermission?: boolean };
export type FlowState = { stage: PlanFlowStage; blocked: boolean; attention: boolean; complete: boolean;
  pilot: boolean; lifecycle?: LifecycleRow; issue: string | null };
const planIssues = new Set(['missing_part', 'plan_quantity_review', 'work_target_changed_review',
  'identity_confirmation', 'daily_order_identity_invalid', 'daily_order_duplicate_slot']);
const informational = new Set(['material_confirmation', 'pilot_machine_not_allowed', 'daily_order_machine_not_allowed']);
const actualChange = (change: NonNullable<LifecycleData['changes']>[number]) => change.kind === 'quantity' || change.kind === 'removed' || change.kind === 'replace' && !!change.order_uid;
const readback = new Set(['permission_required', 'readback_required', 'dispatch_readback_required',
  'lifecycle_readback_required', 'checking', 'sending', 'uncertain', 'readback_pending', 'failed', 'rejected']);
export function extractFlowMachineNumber(value: string): number | null {
  for (const pattern of [/-(\d+)\s*$/, /^\s*(\d+)\b/, /(\d+)/]) {
    const match = value.match(pattern); if (match) return Number(match[1]);
  }
  return null;
}
export function flowState(item: FlowItem, pilotMachines: readonly string[], lifecycle?: LifecycleData): FlowState {
  const pilot = pilotMachines.includes(item.group.machine_name);
  const row = lifecycle?.rows.find(row => item.group.members.includes(row.plan_uid || '')
    || !!item.group.work_order_code && row.work_order_code === item.group.work_order_code);
  const missing = !item.group.part_no.trim() || item.rows.some(row => !row.part_no.trim() || row.quantity_valid === false);
  const planIssue = item.group.blockers.find(code => planIssues.has(code));
  const reviewed = item.rows.length > 0 && item.rows.every(row => !!row.approval);
  // Workflow approvals are version-bound. A separately cached draft lifecycle
  // must not undo a freshly confirmed material milestone.
  let stage: PlanFlowStage = missing || planIssue || item.stage === 'plan' ? 'plan' : !reviewed ? 'materials'
    : row?.stage && row.stage !== 'draft' ? LIFECYCLE_FLOW_MAP[row.stage]
    : item.dispatchState === 'confirmed' ? 'start' : 'order';
  if (!pilot && stage !== 'plan') stage = 'materials';
  const issue = missing ? 'missing_part' : planIssue || (item.creationPermission ? 'permission_required' : null)
    || item.group.blockers.find(code => !informational.has(code))
    || (item.dispatchState && ['uncertain', 'rejected', 'blocked'].includes(item.dispatchState) ? 'dispatch_readback_required' : null)
    || row?.warnings.find(code => readback.has(code))
    || (item.requestState && readback.has(item.requestState) ? item.requestState : null) || null;
  const attention = !!lifecycle?.backlog?.rows.some(row => row.machine_name === item.group.machine_name
      && lifecycleBacklogNeedsAttention(row, lifecycle.current_business_date))
    || !!lifecycle?.changes.some(change => actualChange(change) && change.plan_uid && item.group.members.includes(change.plan_uid))
    || !!lifecycle?.next_day_preparation?.rows.some(row => row.machine_name === item.group.machine_name
      && row.sequence === item.group.sequence && row.warning);
  return { stage, blocked: !!issue, attention, complete: stage !== 'plan' && reviewed && (row?.stage === 'complete' || !pilot),
    pilot, lifecycle: row, issue };
}
export function flowTrack(state: FlowState): PlanFlowTone[] {
  const current = PLAN_FLOW_STAGES.indexOf(state.stage);
  return PLAN_FLOW_STAGES.map((_, index) => {
    if (!state.pilot && index >= 2) return 'off';
    if (state.complete || index < current) return 'done';
    if (index === current) return state.blocked ? 'blocked' : 'current';
    return 'pending';
  });
}
export function flowNextTask(states: readonly FlowState[]) {
  const pending = states.filter(state => !state.complete);
  const pilot = pending.filter(state => state.pilot);
  const prioritized = pilot.length ? pilot : pending;
  const earliest = PLAN_FLOW_STAGES.find(stage => prioritized.some(state => state.stage === stage));
  if (!earliest) return null;
  const rows = pending.filter(state => state.stage === earliest);
  return { stage: earliest, count: rows.length, pilotCount: rows.filter(row => row.pilot).length };
}
export type FlowAttention = 'part' | 'materials' | 'backlog' | 'changes' | 'review';
export function flowAttention(item: FlowItem, state: FlowState, lifecycle?: LifecycleData): FlowAttention[] {
  const matches: FlowAttention[] = [];
  if (state.stage === 'plan') matches.push('part');
  if (!item.rows.every(row => row.approval || row.material_proposal?.bom_source)
    || item.rows.some(row => row.material_proposal?.warnings.includes('bom_missing'))) matches.push('materials');
  if (lifecycle?.backlog?.rows.some(row => row.machine_name === item.group.machine_name
      && lifecycleBacklogNeedsAttention(row, lifecycle.current_business_date))) matches.push('backlog');
  if (lifecycle?.changes.some(row => actualChange(row) && row.plan_uid && item.group.members.includes(row.plan_uid))) matches.push('changes');
  if ((state.issue && readback.has(state.issue)) || state.lifecycle?.warnings.some(code => readback.has(code))) matches.push('review');
  return matches;
}
