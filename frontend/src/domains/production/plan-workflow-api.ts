import { http } from "@/shared/api/http";
import { getAuthSessionSnapshot } from "@/domains/auth/auth-storage";
import { assertAuthSessionCurrent } from "@/domains/auth/auth-transition";
import type { PlanType } from "./api";
import type { MaterialProvenance, PlanBomSource, PlanMaterialOption } from "./components/PlanBomInputs";
export type MaterialOption = { key: string; material_id: string; material_code: string; material_name: string;
  material_version: string; unit_id: string; unit_name: string; selectable: boolean };
export type MaterialInput = MaterialOption & { source_row_id?: string; numerator: string; denominator: string; required_quantity: string | null; source?: MaterialProvenance };
export type MaterialSnapshot = Record<string, unknown> & { inputs: MaterialInput[]; bom_source?: PlanBomSource };
export type MaterialProposal = { bom_source: PlanBomSource | null; inputs: MaterialInput[]; material_options: PlanMaterialOption[]; resource_code: string;
  source: MaterialProvenance; warnings: string[]; can_batch_approve: boolean; proposal_hash: string; refreshed_at: string | null };
export type PlanCandidate = { uid: string; snapshot: { plan_date: string; machine_name: string; sequence: number;
  planned_quantity: string; part_no?: string; lot_no?: string; model_name?: string; part_spec?: string } };
export type WorkflowRow = { id: number; uid: string; version: number; plan_date: string; machine_name: string;
  part_no: string; planned_quantity: string; default_version: number; identity_state: string; candidates: string[];
  lot_no?: string; model_name?: string; part_spec?: string;
  quantity_valid?: boolean; sequence?: number; material_proposal?: MaterialProposal;
  candidate_details: PlanCandidate[];
  approval: { id: number; snapshot: MaterialSnapshot; approved_at: string; actor_name?: string } | null;
  previous_approval: { snapshot: MaterialSnapshot } | null;
  recommendation: { version: number; snapshot: MaterialSnapshot } | null };
export type WorkflowGroup = { key: string; machine_name: string; part_no: string; quantity: string;
  planned_start: string; planned_end: string; operation: string; blockers: string[]; work_order_code: string | null;
  mes_id?: string | null; versions?: Record<string, number>; sequence?: number;
  members: string[]; reported_quantity: string | null; inbound_quantity: string | null };
export type WorkflowRequest = { uid: string; work_order_code: string; operation: string; state: string; blockers: string[];
  attempt?: number; mes_id?: string | null; last_result?: Record<string, unknown>; can_send?: boolean; can_recheck?: boolean;
  dispatch_state?: string; dispatch_attempt?: number; dispatch_blockers?: string[] };
export type WorkflowData = { write_enabled: boolean; can_edit: boolean; can_manage_defaults: boolean; rows: WorkflowRow[];
  catalog: { dataset_id: number | null; refreshed_at: string | null; materials: MaterialOption[] };
  preview: WorkflowGroup[]; requests: WorkflowRequest[]; daily_order_machines?: string[];
  latest_upload_at?: string | null; current_business_date?: string; tomorrow_pending?: boolean };
export type WorkflowScope = { start: string; end: string; plan_type: PlanType };
export async function getPlanWorkflow(scope: WorkflowScope) {
  return (await http.get<WorkflowData>("/production/plan-workflow/", { params: scope })).data;
}
export async function refreshPlanMaterials(scope: WorkflowScope, row: Pick<WorkflowRow, "id" | "uid" | "version">,
  force = false, ownerSession?: string | null): Promise<MaterialProposal> {
  const session = ownerSession === undefined ? getAuthSessionSnapshot().id : ownerSession;
  assertAuthSessionCurrent(session);
  const response = await http.post<MaterialProposal>("/production/plan-workflow/", {
    ...scope, action: "refresh_materials", plan_id: row.id, uid: row.uid, version: row.version, force,
  }, { authSessionId: session, skipAuthRefresh: true });
  assertAuthSessionCurrent(session);
  return response.data;
}
/** Read-only exception search; the server restricts category, unit, count, and selected-plan authority. */
export async function searchPlanMaterials(scope: WorkflowScope, row: Pick<WorkflowRow, "id">,
  code: string): Promise<PlanMaterialOption[]> {
  const query = code.trim();
  if (query.length < 2 || query.length > 100) throw Error("Material search requires 2–100 characters");
  const session = getAuthSessionSnapshot().id;
  assertAuthSessionCurrent(session);
  const response = await http.get<{ material_options: PlanMaterialOption[] }>("/production/plan-workflow/", {
    params: { ...scope, action: "material_search", plan_id: row.id, code: query },
    authSessionId: session, skipAuthRefresh: true,
  });
  assertAuthSessionCurrent(session);
  if (!Array.isArray(response.data.material_options) || response.data.material_options.length > 20) throw Error("Invalid material search response");
  return response.data.material_options;
}
/** Explicit source refresh only; one read per Part, scoped to one owner and date. */
export async function refreshPlanDayMaterials(scope: WorkflowScope, rows: readonly WorkflowRow[], onComplete: () => void) {
  const representatives = [...new Map(rows.filter(row => row.plan_date === scope.start && row.part_no.trim())
    .map(row => [row.part_no, row])).values()];
  if (scope.start !== scope.end || !representatives.length || representatives.length > 50) throw Error("Invalid daily material selection");
  const session = getAuthSessionSnapshot().id;
  assertAuthSessionCurrent(session);
  for (const row of representatives) { await refreshPlanMaterials(scope, row, true, session); onComplete(); }
}
export async function changePlanWorkflow(scope: WorkflowScope, data: Record<string, unknown>) {
  return (await http.post("/production/plan-workflow/", { ...scope, ...data })).data;
}
export const workflowLabels: Record<string, [string, string]> = {
  request_scope_or_replay_rejected: ["계획·원료 최신 상태 확인 필요", "需核对计划与原料的最新状态"],
  identity_confirmation: ["작업 동일성 확인 필요", "需确认任务标识"],
  plan_quantity_review: ["계획수량 범위·소수 정밀도 확인 필요", "需确认计划量范围及小数精度"],
  material_confirmation: ["원료 확인 필요", "待确认原料"],
  missing_part: ["생성 안 함(Part 없음)", "不创建（无品号）"],
  daily_order_machine_not_allowed: ["시범 설비 외 · 생성 차단", "非试点设备 · 禁止创建"],
  pilot_machine_not_allowed: ["시범 설비 외 · 생성 차단", "非试点设备 · 禁止创建"],
  source_conflict: ["원료 출처 간 차이 · 개별 확인", "原料来源不一致 · 请逐项确认"],
  bom_missing: ["BOM 보완 필요", "需补充BOM"],
  material_not_in_catalog: ["재고 목록 원료 확인 필요", "需核对库存物料"],
  input_quality_unverified: ["투입 품질 상태 개별 확인", "需逐项核对投料质量状态"],
  material_source_or_quality_unverified: ["원료 출처·품질 상태 개별 확인 필요", "原料来源或质量状态待逐项核对"],
  plan_version_changed: ["계획 변경 · 최신 내용 다시 확인", "计划已变更 · 请核对最新内容"],
  material_proposal_changed: ["추천 원료 변경 · 다시 확인", "推荐原料已变更 · 请重新确认"],
  material_default_unmapped: ["이전 원료와 BOM 연결 확인", "需核对历史原料与BOM映射"],
  material_source_conflict: ["원료 출처 간 차이 · 개별 확인", "原料来源不一致 · 请逐项确认"],
  material_not_in_inventory: ["원료 정보 확인 필요", "需核对原料信息"],
  material_choice_required: ["지정 원료 중 실제 사용 원료를 개별 확인하세요", "请逐项确认指定原料中的实际用料"],
  mes_bom_external_reason_required: ["BOM 외 원료 사유가 필요합니다", "请填写BOM外原料原因"],
  mes_bom_search_required: ["원료 검색이 만료되었습니다. 다시 검색하세요", "原料搜索已过期，请重新搜索"],
  material_source_refresh_required: ["원료 출처 조회 필요", "请先读取原料来源"],
  material_source_refresh_failed: ["원료 출처 조회 실패 · 다시 조회", "原料来源读取失败 · 请重试"],
  material_source_process_mismatch: ["BOM 공정 확인 필요", "需核对BOM工序"],
  dispatch_binding_unverified: ["下发 설비·수량 연결 확인 필요", "需核对下发设备及数量"],
  dispatch_readback_required: ["下发 결과 재조회 필요", "需重新查询下发结果"],
  dispatch_not_attempted: ["下发 미전송 · 다시 검토", "尚未下发 · 请重新核对"],
  current_daily_pilot_required: ["현재 계획·시범 설비 확인 필요", "需核对当前计划及试点设备"],
  mes_history_unverified: ["MES 이전 투입 원료 미확인", "MES历史投料待核实"],
  mes_history_incomplete: ["MES 이전 투입 목록 확인 필요", "MES历史投料清单不完整"],
  mes_material_usage_unverified: ["MES 이전 원료 사용 상태 확인", "需核对MES历史原料使用状态"],
  daily_order_identity_invalid: ["계획일·설비·순번 확인 필요", "需核对计划日、设备及序号"],
  daily_order_code_conflict: ["같은 工单 번호 확인 필요", "需核对工单编号冲突"],
  daily_order_duplicate_slot: ["중복 설비·순번 확인 필요", "需核对重复设备及序号"],
  legacy_order_read_only: ["기존 工单 · 조회만 가능", "历史工单 · 只读"],
  multiple_rows_setup_review: ["복수행·셋업 확인 필요", "多行／设置需确认"],
  campaign_members_changed: ["연속생산 구성 변경 확인", "需确认连续生产组成变更"],
  work_target_changed_review: ["제품·호기·LOT 변경 확인 필요", "需确认产品／设备／批次变更"],
  setup_changed_new_work_review: ["셋업 변경·새 작업 검토", "设置变更，需审核新任务"],
  planned_start_changed: ["기존 시작계획 변경 확인", "需确认原计划开始时间变更"],
  mes_observation_incomplete: ["MES 보고·입고 조회 필요", "需查询MES报工／入库"],
  below_existing_execution_review: ["기존 실행 기록량 미만 · 확인 필요", "低于已有执行记录数量 · 需确认"],
  below_produced_or_inbound: ["생산·입고량 미만으로 감소 불가", "不可低于已生产／入库数量"],
  readback_required: ["전송 결과 재조회 필요", "需复查发送结果"],
  product_resource_bom_mapping_review_required: ["제품·설비 연결을 관리자가 확인해야 합니다", "请管理员确认产品与设备连接"],
  tenant_contract_review_required: ["MES 연결 준비가 필요합니다. 관리자에게 요청하세요", "MES连接尚未准备好，请联系管理员"],
  tenant_readback_mapping_required: ["제품·원료 연결을 관리자가 확인해야 합니다", "请管理员确认产品与原料连接"],
  task_quantity_propagation_and_allowed_state_review: ["수량 변경 가능 여부를 MES 담당자가 확인해야 합니다", "请MES负责人确认是否允许修改数量"],
  plan_scope_truncated: ["계획 조회 범위 초과", "计划查询范围超限"],
  disabled: ["준비 저장됨 · MES 전송 전", "准备已保存 · 尚未发送MES"],
  superseded: ["새 버전으로 대체", "已被新版本替代"],
  confirmed: ["조회 검증됨", "已核验"],
  uncertain: ["결과 불확실 · 재조회", "结果不确定 · 需复查"],
  rejected: ["MES 검증 거절 · 수정 후 재준비", "MES校验拒绝 · 修改后重新准备"],
  input_quality_state_invalid: ["투입 품질상태 값 오류", "投料质量状态输入不合法"],
  input_quality_default_unverified: ["물료 기본 품질상태와 승인값 확인 필요", "需核对物料默认质量状态与确认值"],
  existing_code_readback_pending: ["MES 번호 발견 · 상세 확인 필요", "已找到工单 · 需核对明细"],
  same_payload_already_attempted: ["이미 전송한 내용 · 수정 필요", "内容已发送 · 请先修改"],
  superseded_request_requires_new_contract: ["이전 준비안 재사용 불가 · 수정 필요", "不能复用旧准备方案 · 请先修改"],
  readback_pending: ["재조회 대기", "待复查"],
  sending: ["결과 확인 중", "正在确认结果"],
  checking: ["생성 전 조회 중 · 재전송 금지", "创建前查询中 · 禁止重发"],
  review: ["담당자 확인 대기", "待负责人确认"],
  create: ["신규 工单 준비", "准备新工单"], update: ["수량·종료시간 변경", "修改数量及结束时间"],
  prepare: ["기존 준비안 변경", "修改现有准备方案"], unchanged: ["변경 없음", "无变更"],
  complete_creation_readback_required: ["생성 결과를 다시 조회하세요. 재전송하지 마세요", "请复查创建结果，不要重复发送"],
  connection_or_read_authority_required: ["MES 연결을 확인한 뒤 다시 조회하세요", "确认MES连接后再复查"],
  permission_required: ["MES 권한 필요", "需开通 MES 权限"],
  prepared: ["준비 저장됨 · MES 전송 전", "准备已保存 · 尚未发送MES"],
  success: ["생성 성공", "创建成功"], already_exists: ["기존 工单 확인됨", "已确认现有工单"],
  created: ["생성 성공", "创建成功"],
  failed: ["생성 실패 · 결과 확인 필요", "创建失败 · 需核对结果"],
  blocked: ["생성 차단 · 확인 필요", "创建受阻 · 需核对"],
  writer_disabled: ["MES 생성 OFF · 준비·원료 확인은 사용 가능", "MES创建关闭 · 仍可准备及确认原料"],
  campaign_bom_readback_adapter_required: ["원료와 전체 생산기간을 MES 담당자가 확인해야 합니다", "请MES负责人确认原料及完整生产期间"],
};
