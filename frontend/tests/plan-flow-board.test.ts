import test from 'node:test';
import assert from 'node:assert/strict';
import { LIFECYCLE_FLOW_MAP, PLAN_FLOW_STAGES, extractFlowMachineNumber, flowAttention, flowNextTask, flowState, flowTrack } from '../src/domains/production/plan-flow-board.ts';
import { LIFECYCLE_STAGES, type LifecycleData, type LifecycleRow } from '../src/domains/production/plan-lifecycle.ts';
import { serviceWorkflowFixture } from './fixtures/plan-workflow-service.ts';
const base = () => {
  const data = serviceWorkflowFixture(), group = { ...data.preview[0], machine_name: '850T-1', sequence: 0, blockers: [] as string[] };
  const rows = [{ ...data.rows[0], machine_name: '850T-1', sequence: 0 }];
  return { group, rows, stage: 'issue' as const };
};
const tracking = (stage: LifecycleRow['stage']): LifecycleData => ({ business_date:'2026-12-08',current_business_date:'2026-12-07',can_operate:false,write_enabled:false,task_actions_enabled:false,automation_enabled:false,
  rows:[{ uid:'tracking', plan_uid:base().rows[0].uid,order_uid:'order',work_order_code:base().group.work_order_code,machine_name:'850T-1',sequence:0,part_no:base().group.part_no,
    stage,reported_quantity:'0',inbound_quantity:null,estimated_quantity:null,first_qc:null,patrol:null,warnings:[],observed_at:null,can_start:false,can_recheck:false,action_uid:null,start_key:'' }],shift:{machines:[]},changes:[] });
test('all eight lifecycle milestones explicitly map into seven current work stages', () => {
  assert.deepEqual(Object.keys(LIFECYCLE_FLOW_MAP), [...LIFECYCLE_STAGES]);
  assert.deepEqual(LIFECYCLE_STAGES.map(stage => flowState(base(), ['850T-1'], tracking(stage)).stage),
    ['order','order','order','start','report','finish','inbound','inbound']);
  assert.deepEqual(flowTrack(flowState(base(), ['850T-1'], tracking('complete'))), Array(7).fill('done'));
});
test('current approval advances a pilot row despite a stale draft lifecycle', () => {
  const item = base(), lifecycle = tracking('draft');
  assert.ok(item.rows[0].approval);
  const state = flowState(item, ['850T-1'], lifecycle);
  assert.equal(state.stage, 'order');
  assert.deepEqual(flowTrack(state), ['done', 'done', 'current', 'pending', 'pending', 'pending', 'pending']);
  const second = { ...item.rows[0], uid: 'second-sequence', sequence: 1, approval: null };
  item.rows.push(second);
  assert.equal(flowState(item, ['850T-1'], lifecycle).stage, 'materials');
});
test('unconfirmed plan and materials take precedence over stale lifecycle completion', () => {
  const item=base(); item.rows[0].approval=null;
  assert.equal(flowState(item,['850T-1'],tracking('complete')).stage,'materials');
  item.group.blockers=['missing_part']; assert.equal(flowState(item,['850T-1'],tracking('complete')).stage,'plan');
  assert.equal(flowTrack(flowState(item,['850T-1']))[0],'blocked');
});
test('nonpilot progresses through materials and hatches every MES stage', () => {
  const ready=flowState(base(),[],tracking('started')); assert.equal(ready.complete,true);
  assert.deepEqual(flowTrack(ready),['done','done','off','off','off','off','off']);
  const item=base(); item.rows[0].approval=null;
  assert.deepEqual(flowTrack(flowState(item,[])),['done','current','off','off','off','off','off']);
});
test('next task chooses earliest unfinished stage and gives pilot priority count', () => {
  const item=base(); item.rows[0].approval=null;
  const material=flowState(item,['850T-1']), order=flowState(base(),['850T-1']);
  assert.deepEqual(flowNextTask([order,material,{...material,pilot:false}]),{stage:'materials',count:2,pilotCount:1});
  assert.equal(flowNextTask([{...material,complete:true}]),null);
});
test('ordinary future creation waits have no attention stripe; existing order changes do', () => {
  const item=base(); item.rows[0].approval=null;
  const data=tracking('draft'); data.changes=[{ key:'new',kind:'create',order_uid:null,plan_uid:item.rows[0].uid,machine_name:'850T-1',part_no:item.group.part_no,can_execute:false,blockers:[] }];
  let state=flowState(item,['850T-1'],data); assert.equal(state.attention,false); assert.ok(!flowAttention(item,state,data).includes('changes'));
  data.changes[0].kind='replace'; state=flowState(item,['850T-1'],data); assert.equal(state.attention,false);
  data.changes[0].order_uid='existing'; state=flowState(item,['850T-1'],data); assert.equal(state.attention,true); assert.ok(flowAttention(item,state,data).includes('changes'));
});
test('machine ordering agrees with backend extraction and sequence zero remains first', () => {
  assert.deepEqual(['850T-1','1300T-3','2500T-6','1200T-17','Line B','3호기'].map(extractFlowMachineNumber),[1,3,6,17,null,3]);
  assert.equal(base().group.sequence,0); assert.equal(PLAN_FLOW_STAGES.length,7);
});
test('next task prioritizes unfinished pilot work before nonpilot plan corrections', () => {
  const item=base(); item.rows[0].approval=null;
  const material=flowState(item,['850T-1']);
  const nonpilotPlan={...material,pilot:false,stage:'plan' as const,blocked:true};
  assert.deepEqual(flowNextTask([nonpilotPlan,material,{...material,pilot:false}]),{stage:'materials',count:2,pilotCount:1});
  assert.deepEqual(flowNextTask([nonpilotPlan,{...material,pilot:false}]),{stage:'plan',count:1,pilotCount:0});
});
test('tomorrow view does not warn for today still running, but keeps overdue and failed closure alerts', () => {
  const item=base(),data=tracking('draft');
  data.backlog={count:1,oldest_date:'2026-12-07',rows:[{order_uid:'today',work_order_code:'TODAY',business_date:'2026-12-07',machine_name:'850T-1',part_no:item.group.part_no,reason_code:'previous_order_open'}]};
  let state=flowState(item,['850T-1'],data); assert.equal(state.attention,false); assert.ok(!flowAttention(item,state,data).includes('backlog'));
  data.backlog.rows[0].business_date='2026-12-06'; state=flowState(item,['850T-1'],data); assert.equal(state.attention,true);
  data.backlog.rows[0].business_date='2026-12-07'; data.backlog.rows[0].reason_code='close_rejected';
  state=flowState(item,['850T-1'],data); assert.equal(state.attention,true); assert.ok(flowAttention(item,state,data).includes('backlog'));
});
