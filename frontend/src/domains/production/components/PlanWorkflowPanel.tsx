import { useEffect, useRef, useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { changePlanWorkflow, getPlanWorkflow, searchPlanMaterials, refreshPlanMaterials, refreshPlanDayMaterials, workflowLabels, type WorkflowRow, type MaterialSnapshot, type MaterialProposal, type WorkflowGroup } from "../plan-workflow-api";
import type { AppLanguage } from "@/shared/i18n/language";
import type { PlanType } from "../api";
import "./plan-workflow.css";
import { PlanLifecyclePanel } from "./PlanLifecyclePanel";
import { PlanBomInputs, initialPlanBomInputs, arePlanBomRequirementsValid, materialSourceLabel,
  type PlanBomSource, type PlanBomInputSelection, type PlanMaterialOption } from "./PlanBomInputs";
import { materialRequirement } from "../plan-workflow-form";
import { planBomErrorMessage, planApprovalErrorMessage } from "../plan-bom-errors";
import { canRecheckPlanRequest, canReleasePlanSendAttempt, canResumePlanDispatch, canSendPlanRequest, PLAN_CREATE_BATCH_LIMIT, planRequestState, safeMesId,
  planWorkflowStage, planConfirmationTime, type PlanServiceResult } from "../plan-workflow-service";
import { prepareAndSendPlanDay, recheckPlanRequest, sendPlanSelection } from "../plan-workflow-service-api";

type Props = { date: string; language: AppLanguage; openRequest?: number };
import { Button } from "@/components/ui/button";
import { PlanFlowBoard, type PlanFlowFilter, type PlanFlowItem } from "./PlanFlowBoard";
import { PLAN_FLOW_COPY, type FlowState } from "../plan-flow-board";
import { addIsoDateDays } from "@/shared/utils/date";

type EditorProps = Props & { collapseControl?: ReactNode; onDirtyChange: (dirty: boolean) => void; onPendingChange: (pending: boolean) => void;
  sendAttempts: Set<string>; lifecycleAttempts: Set<string> };
const fields = ["bom_version", "mold_code", "resource_code", "process_code", "process_num", "route_code", "output_unit_name", "output_unit_id", "output_version"] as const;
const fieldLabels: Record<string, [string, string]> = { bom_version: ["BOM/배합 버전", "BOM／配方版本"],
  mold_code: ["금형·셋업 코드 (있는 경우)", "模具／设置编号（如有）"], resource_code: ["MES 설비 코드", "MES设备编号"],
  process_code: ["MES 공정 코드", "MES工序编号"], process_num: ["공정 순번", "工序序号"],
  route_code: ["공정경로 코드", "工艺路线编号"], output_unit_name: ["제품 단위명", "产品单位名称"],
  output_unit_id: ["제품 단위 ID", "产品单位ID"], output_version: ["제품 물료 버전 (있는 경우)", "产品物料版本（如有）"] };
const dispatchLabels: Record<string, [string, string]> = {
  confirmed: ["下发 확인", "已核验下发"], rejected: ["下发 거절", "下发被拒绝"],
  uncertain: ["下发 불확실 · 재조회", "下发不确定 · 需复查"],
  not_sent: ["下发 전", "尚未下发"], blocked: ["下发 차단", "下发受阻"],
};

export function PlanWorkflowPanel({ date, language, openRequest = 0 }: Props) {
  const [open, setOpen] = useState(true);
  const [draftDirty, setDraftDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [closing, setClosing] = useState(false);
  useEffect(() => { if (openRequest > 0) setOpen(true); }, [openRequest]);
  // Ambiguous sends remain fenced when this panel is collapsed or its scope changes.
  const sendAttempts = useRef(new Set<string>());
  const lifecycleAttempts = useRef(new Set<string>());
  return <section className="panel plan-workflow" id="plan-mes-workflow">
    {!open && <div className="plan-workflow__heading"><h3 className="panel__title">{language === "ko" ? "생산계획 → 원료 확정 → MES 작업지시" : "生产计划 → 原料确认 → MES工单"}</h3>
      <Button type="button" size="sm" variant="secondary" disabled={saving} onClick={() => setOpen(true)} aria-expanded={false}>{language === "ko" ? "준비 검토" : "审核准备"}</Button></div>}
    {closing && <div className="plan-workflow__discard" role="alert"><span>{language === "ko" ? "미저장 초안이 있습니다." : "有未保存的草稿。"}</span>
      <Button size="sm" variant="secondary" type="button" disabled={saving} onClick={() => { if (saving) return; setOpen(false); setDraftDirty(false); setClosing(false); }}>{language === "ko" ? "초안 버리고 접기" : "放弃草稿并收起"}</Button>
      <Button size="sm" variant="secondary" type="button" onClick={() => setClosing(false)}>{language === "ko" ? "계속 편집" : "继续编辑"}</Button></div>}
    {open && <WorkflowEditor date={date} language={language} onDirtyChange={setDraftDirty} onPendingChange={setSaving} sendAttempts={sendAttempts.current} lifecycleAttempts={lifecycleAttempts.current}
      collapseControl={<Button type="button" size="sm" variant="ghost" disabled={saving} aria-expanded={open}
        onClick={() => { if (saving) return; if (draftDirty) setClosing(true); else setOpen(false); }}>{language === "ko" ? "접기" : "收起"}</Button>} />}
  </section>;
}

function WorkflowEditor({ date, language, onDirtyChange, onPendingChange, sendAttempts, lifecycleAttempts, collapseControl }: EditorProps) {
  const zh = language === "zh";
  const label = (code: string) => workflowLabels[code]?.[zh ? 1 : 0] || (zh ? "请负责人确认后继续" : "담당자 확인 후 진행하세요");
  const [dayUid, setDayUid] = useState<string | null>(null);
  const [stageFilter, setStageFilter] = useState<PlanFlowFilter>("all");
  const [expanded, setExpanded] = useState<string | null>(null);
  const [dirty, setDirty] = useState(false);
  // Parent plan navigation remains independent from the scope of an open draft.
  const [start, setStart] = useState(date);
  const [parentDate, setParentDate] = useState(date);
  const defaultDayChosen = useRef(false);
  const [retainedForDate, setRetainedForDate] = useState<string | null>(null);
  const dateChanged = date !== parentDate;
  const dateReviewRequired = dateChanged && retainedForDate !== date;
  const [pendingChange, setPendingChange] = useState<(() => void) | null>(null);
  useEffect(() => onDirtyChange(dirty), [dirty, onDirtyChange]);
  function leave(action: () => void) { if (busy || dateReviewRequired) return; if (dirty) setPendingChange(() => action); else action(); }
  function clearDraft() { setEvidence(null); setApprovalError(""); bomReadGeneration.current += 1; setBomLoading(false); setBomSource(null); setMaterialProposal(null); setMaterialOptions([]); setBomError(""); setEditing(null); setDefaultTarget(null); setDirty(false); setPendingChange(null); setNeedsReview(false); }
  function changed() { setDirty(true); setConfirmed(false); }
  const [type, setType] = useState<PlanType>("injection");
  const end = start;
  const [editing, setEditing] = useState<WorkflowRow | null>(null);
  const [values, setValues] = useState<Record<string, string>>({});
  const [bomSource, setBomSource] = useState<PlanBomSource | null>(null);
  const [materialProposal, setMaterialProposal] = useState<MaterialProposal | null>(null);
  const [materialOptions, setMaterialOptions] = useState<PlanMaterialOption[]>([]);
  const [inputs, setInputs] = useState<PlanBomInputSelection[]>([]);
  const [bomLoading, setBomLoading] = useState(false);
  const [bomError, setBomError] = useState("");
  const bomReadGeneration = useRef(0);
  useEffect(() => () => { bomReadGeneration.current += 1; }, []);
  const [reason, setReason] = useState("");
  const [evidence, setEvidence] = useState<"bom" | "previous" | "stock" | "custom" | null>(null);
  const [approvalError, setApprovalError] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [message, setMessage] = useState("");
  const [needsReview, setNeedsReview] = useState(false);
  const [reviewing, setReviewing] = useState(false);
  const [defaultTarget, setDefaultTarget] = useState<WorkflowRow | null>(null);
  const [defaultReason, setDefaultReason] = useState("");
  const [defaultConfirmed, setDefaultConfirmed] = useState(false);
  const [selectedRequests, setSelectedRequests] = useState<string[]>([]);
  const [servicePending, setServicePending] = useState(false);
  const [lifecyclePending, setLifecyclePending] = useState(false);
  const serviceInFlight = useRef(false);
  const attemptReadVersions = useRef(new Map<string, number>());
  const [serviceResults, setServiceResults] = useState<Record<string, PlanServiceResult>>({});
  const [serviceNotice, setServiceNotice] = useState("");
  const [serviceProgress, setServiceProgress] = useState<{ completed: number; total: number } | null>(null);
  const [, updateSendFence] = useState(0);
  const client = useQueryClient();
  const scope = { start, end, plan_type: type };
  const query = useQuery({ queryKey: ["production", "plan-workflow", scope], queryFn: () => getPlanWorkflow(scope), retry: false });
  const data = query.data;
  useEffect(() => {
    if (serviceInFlight.current || servicePending || query.isFetching || query.isError || !query.isFetchedAfterMount) return;
    let released = false;
    data?.requests.forEach(request => {
      if (query.dataUpdatedAt > (attemptReadVersions.current.get(request.uid) ?? 0)
        && canReleasePlanSendAttempt(request) && sendAttempts.delete(request.uid)) {
        attemptReadVersions.current.delete(request.uid); released = true;
      }
    });
    if (released) updateSendFence(value => value + 1);
  }, [data, query.dataUpdatedAt, query.isFetchedAfterMount, query.isError, query.isFetching, servicePending, sendAttempts]);
  const mutate = useMutation({ mutationFn: (payload: Record<string, unknown>) => changePlanWorkflow(scope, payload),
    onSuccess: async (result, payload) => {
      setMessage(payload.action === "approve_batch"
        ? (zh ? `已确认${result.results?.filter((row: { state: string }) => row.state === "approved").length || 0}项；其他项目请逐项核对。`
          : `${result.results?.filter((row: { state: string }) => row.state === "approved").length || 0}건 원료 확인 · 나머지 항목은 개별 확인하세요.`)
        : payload.action === "approve"
        ? (zh ? "原料确认已保存，请营业复核并准备MES工单。尚未发送MES。" : "원료 확정을 저장했습니다. 영업에서 검토 후 MES 생성 준비를 진행하세요. 아직 MES에 전송하지 않았습니다.")
        : payload.action === "recheck"
        ? (result.state === "confirmed"
          ? (zh ? "工单创建快照已核验；生产报工和入库数量仍需另查。" : "工单 생성 스냅샷을 확인했습니다. 생산보고·입고량은 별도 조회가 필요합니다.")
          : (zh ? "创建结果仍未核实，禁止重发。请检查MES连接、权限和完整快照。" : "생성 결과가 아직 미검증입니다. 재전송하지 말고 MES 연결·권한·전체 스냅샷을 확인하세요."))
        : result.results?.some((row: { state: string }) => row.state === "blocked")
        ? (zh ? "部分项目待确认，请检查准备结果。" : "일부 항목은 확인 대기입니다. 준비 결과를 확인하세요.")
        : (zh ? "准备已保存，尚未发送MES。" : "준비를 저장했습니다. MES 전송 전입니다."));
      await Promise.all([
        client.invalidateQueries({ queryKey: ["production", "plan-workflow"] }),
        ...(payload.action === "approve" || payload.action === "approve_batch"
          ? [client.invalidateQueries({ queryKey: ["production", "plan-lifecycle"] })] : []),
      ]);
      clearDraft();
    }, onError: (error) => {
      const response = (error as { response?: { status: number; data?: { detail?: unknown } } }).response;
      setConfirmed(false); setDefaultConfirmed(false);
      if (response?.status === 409) setNeedsReview(true);
      const errorText = planApprovalErrorMessage(error, zh);
      setApprovalError(errorText); setMessage(errorText);
    } });
  const busy = mutate.isPending || reviewing || servicePending || lifecyclePending;
  const serviceLocked = busy || dateReviewRequired || dirty || !!editing || !!defaultTarget || needsReview
    || query.isFetching || query.isError || !query.isFetchedAfterMount;
  const selectedEligible = data ? selectedRequests.filter(uid => data.preview.some(group => {
    const request = data.requests.find(row => row.uid === uid && row.work_order_code === group.work_order_code);
    return canSendPlanRequest(data, group, request, sendAttempts);
  })) : [];
  async function createRequests(uids: string[], dailyKeys?: string[]) {
    if (!data || serviceInFlight.current || serviceLocked || data.write_enabled !== true
      || (dailyKeys ? (!dailyKeys.length || dailyKeys.length > PLAN_CREATE_BATCH_LIMIT || !dailyKeys.every(key => {
        const item = workflowItems.find(candidate => candidate.group.key === key);
        return item && (canPrepareItem(item) || canSendPlanRequest(data, item.group, item.request, sendAttempts));
      })) : (!uids.length || uids.length > PLAN_CREATE_BATCH_LIMIT
        || !uids.every(uid => data.preview.some(group => canSendPlanRequest(data, group,
          data.requests.find(row => row.uid === uid && row.work_order_code === group.work_order_code), sendAttempts)))))) return;
    serviceInFlight.current = true;
    setServicePending(true); setServiceNotice(""); setServiceProgress({ completed: 0, total: uids.length });
    try {
      const callbacks = {
        beforeChunk: (chunk: readonly string[]) => {
          chunk.forEach(uid => { attemptReadVersions.current.set(uid, query.dataUpdatedAt); sendAttempts.add(uid); });
          setSelectedRequests(prior => prior.filter(uid => !chunk.includes(uid)));
        },
        onChunk: (results: PlanServiceResult[], completed: number, total: number) => {
          setServiceResults(prior => ({ ...prior, ...Object.fromEntries(results.map(row => [row.uid, row])) }));
          setServiceProgress({ completed, total });
        },
      };
      const outcome = dailyKeys ? await prepareAndSendPlanDay(scope, dailyKeys, sendAttempts, callbacks)
        : await sendPlanSelection(scope, uids, callbacks);
      if (outcome.uncertainUids.length) setServiceResults(prior => ({ ...prior,
        ...Object.fromEntries(outcome.uncertainUids.map(uid => {
          const request = data.requests.find(row => row.uid === uid);
          return [uid, canResumePlanDispatch(request) ? { uid, code: request!.work_order_code, state: request!.state,
            mes_id: safeMesId(request!.mes_id), blockers: [], dispatch_state: "uncertain", dispatch_blockers: ["readback_required"] }
            : { uid, code: "", state: "uncertain", mes_id: null, blockers: ["readback_required"] }];
        })) }));
      const skipped = outcome.skippedKeys?.length || 0;
      setServiceNotice((outcome.stopped
        ? (zh ? `发送已停止。已处理${outcome.completed}项、待核对${outcome.uncertainUids.length}项、未发送${outcome.remainingUids.length}项。待核对项禁止重发，请复查MES；未发送项可重新选择。`
          : `전송을 중단했습니다. 처리 ${outcome.completed}건 · 미확인 ${outcome.uncertainUids.length}건 · 미전송 ${outcome.remainingUids.length}건. 미확인 항목은 재전송하지 말고 MES 재조회로 확인하세요. 미전송 항목은 다시 선택할 수 있습니다.`)
        : (zh ? "已记录各项创建及下发结果。请按行核对；报工与入库尚未完成。"
          : "행별 생성·下发 결과를 기록했습니다. 생산보고·입고 완료와는 별도로 확인하세요."))
        + (skipped ? (zh ? ` 最新核对后跳过${skipped}项。` : ` 최신 조회에서 ${skipped}건은 제외했습니다.`) : ""));
    } catch {
      setServiceNotice(zh ? "未能开始发送，请核对选择及WJ登录状态。" : "전송을 시작하지 못했습니다. 선택과 WJ 로그인 상태를 확인하세요.");
    } finally {
      try {
        await Promise.all([
          client.invalidateQueries({ queryKey: ["production", "plan-workflow"] }),
          client.invalidateQueries({ queryKey: ["production", "plan-lifecycle"] }),
        ]);
      } finally { serviceInFlight.current = false; setServicePending(false); }
    }
  }
  const dayRows = (data?.rows || []).filter(row => row.plan_date === start && row.part_no.trim());
  const safeMaterialRows = dayRows.filter(row => !row.approval && row.quantity_valid !== false
    && row.material_proposal?.can_batch_approve === true && !row.material_proposal.warnings.length
    && row.material_proposal.proposal_hash);
  async function refreshDayMaterials() {
    if (!data?.can_edit || serviceLocked || serviceInFlight.current) return;
    const representatives = [...new Map(dayRows.map(row => [row.part_no, row])).values()];
    if (!representatives.length || representatives.length > PLAN_CREATE_BATCH_LIMIT) return;
    serviceInFlight.current = true; setServicePending(true); setServiceNotice("");
    let completed = 0;
    try {
      await refreshPlanDayMaterials(scope, representatives, () => { completed += 1; });
      setServiceNotice(zh ? `已读取${completed}个品号的原料来源。警告项目请逐项确认。`
        : `${completed}개 품번 원료 출처를 불러왔습니다. 경고 항목은 개별 확인하세요.`);
    } catch {
      setServiceNotice(zh ? `已读取${completed}个品号，后续查询已停止。请核对后重试。`
        : `${completed}개 품번 조회 후 중단했습니다. 결과를 확인한 뒤 다시 조회하세요.`);
    } finally {
      try { await client.invalidateQueries({ queryKey: ["production", "plan-workflow"] }); }
      finally { serviceInFlight.current = false; setServicePending(false); }
    }
  }
  function approveSafeMaterials() {
    if (serviceLocked || !data?.can_edit || !safeMaterialRows.length || safeMaterialRows.length > PLAN_CREATE_BATCH_LIMIT) return;
    submit({ action: "approve_batch", rows: safeMaterialRows.map(row => ({ plan_id: row.id, uid: row.uid,
      version: row.version, proposal_hash: row.material_proposal!.proposal_hash })),
      reason: zh ? "确认当日无警告项目的推荐原料" : "선택일 경고 없는 추천 원료 일괄 확인" });
  }
  async function recheck(uid: string) {
    const request = data?.requests.find(row => row.uid === uid);
    if (serviceInFlight.current || serviceLocked || !canRecheckPlanRequest(request)) return;
    serviceInFlight.current = true; setServicePending(true); setServiceNotice("");
    try {
      const result = await recheckPlanRequest(scope, uid);
      // Readback does not grant a second creation attempt or change the material draft.
      setServiceResults(prior => ({ ...prior, [uid]: result }));
      setServiceNotice(result.state === "created" || result.state === "already_exists"
        ? (zh ? "工单基本信息已核验；原料、报工及入库仍需另查。" : "工单 기본정보를 확인했습니다. 원료·생산보고·입고는 별도 확인이 필요합니다.")
        : (zh ? "创建结果仍待核对，禁止重发。" : "생성 결과가 아직 확인 대기입니다. 재전송하지 마세요."));
    } catch {
      setServiceNotice(zh ? "复查失败；保留原状态，禁止重发。请检查WJ登录和MES读取权限。"
        : "재조회하지 못했습니다. 기존 상태를 보존하며 재전송은 차단합니다. WJ 로그인과 MES 조회 권한을 확인하세요.");
    } finally {
      try {
        await Promise.all([
          client.invalidateQueries({ queryKey: ["production", "plan-workflow"] }),
          client.invalidateQueries({ queryKey: ["production", "plan-lifecycle"] }),
        ]);
      } finally { serviceInFlight.current = false; setServicePending(false); }
    }
  }
  useEffect(() => onPendingChange(busy), [busy, onPendingChange]);
  useEffect(() => {
    if (date === parentDate && retainedForDate !== null) setRetainedForDate(null);
    if (date !== parentDate && !dirty && !editing && !defaultTarget && !busy && retainedForDate !== date) {
      setStart(date); setParentDate(date); setExpanded(null); setDayUid(null); setMessage(""); setRetainedForDate(null);
    }
  }, [date, parentDate, dirty, editing, defaultTarget, busy, retainedForDate]);
  useEffect(() => {
    if (defaultDayChosen.current || !data?.current_business_date || busy || dirty || editing || dateReviewRequired) return;
    defaultDayChosen.current = true;
    if (date === data.current_business_date) setStart(data.tomorrow_pending ? addIsoDateDays(data.current_business_date, 1) : data.current_business_date);
  }, [data, busy, dirty, editing, dateReviewRequired, date]);
  function adoptDate() {
    if (busy) return;
    clearDraft(); setStart(date); setParentDate(date); setExpanded(null); setDayUid(null); setRetainedForDate(null);
    setMessage(""); setConfirmed(false); setDefaultConfirmed(false); setSelectedRequests([]);
  }
  async function refreshWorkflow() {
    await Promise.all([query.refetch(), client.invalidateQueries({ queryKey: ["production", "plan-lifecycle"] })]);
  }
  function submit(payload: Record<string, unknown>) {
    if (!busy && !dateReviewRequired) { setApprovalError(""); mutate.mutate(payload); }
  }
  async function loadBom(row: WorkflowRow, restore?: MaterialSnapshot | null,
    retained?: { source: PlanBomSource; inputs: PlanBomInputSelection[]; options: PlanMaterialOption[] }, force = false) {
    const generation = ++bomReadGeneration.current;
    setBomLoading(true); setBomError(""); setConfirmed(false);
    try {
      const proposal = await refreshPlanMaterials({ ...scope }, row, force);
      const source = proposal.bom_source;
      if (generation !== bomReadGeneration.current) return false;
      setMaterialProposal(proposal); setMaterialOptions(proposal.material_options || []);
      if (source?.part_no !== row.part_no || typeof source.hash !== "string" || !source.hash
        || !source.setup || !Array.isArray(source.inputs) || !source.inputs.length) throw Error("Invalid BOM source");
      let next = proposal.inputs.length ? proposal.inputs.map(input => ({ source_row_id: input.source_row_id || "", material_code: input.material_code,
        ...(source.inputs.find(item => item.source_row_id === input.source_row_id)?.numerator !== input.numerator ? { numerator: input.numerator } : {}) })) : initialPlanBomInputs(source, proposal.material_options);
      if (retained?.source.hash === source.hash && retained.source.part_no === source.part_no) { next = retained.inputs;
        setMaterialOptions([...proposal.material_options, ...retained.options.filter(option => option.search_token)]); }
      else if (restore?.bom_source?.hash === source.hash && restore.bom_source.part_no === source.part_no)
        next = restore.inputs.map(input => ({ source_row_id: input.source_row_id || "", material_code: input.material_code,
          ...(source.inputs.find(row => row.source_row_id === input.source_row_id)?.numerator !== input.numerator
            ? { numerator: input.numerator } : {}) }));
      setConfirmed(false); setBomSource(source); setMaterialProposal(proposal); setInputs(next);
      setValues(current => ({ ...current, ...source.setup, resource_code: row.machine_name }));
      return true;
    } catch (error) {
      if (generation === bomReadGeneration.current) {
        setBomError(planBomErrorMessage(error, zh));
        if ((error as { response?: { status?: number } }).response?.status === 409) setNeedsReview(true);
      }
      return false;
    } finally {
      if (generation === bomReadGeneration.current) setBomLoading(false);
    }
  }
  function edit(row: WorkflowRow) {
    if (!row.part_no.trim()) return;
    bomReadGeneration.current += 1; setBomSource(null); setMaterialProposal(null); setMaterialOptions([]); setInputs([]); setBomError(""); setBomLoading(false);
    setDefaultTarget(null); setDayUid(row.uid); setEditing(row);
    const existing = row.approval?.snapshot;
    setValues({ resource_code: row.machine_name, mold_code: String(existing?.mold_code || "") });
    setReason(""); setEvidence(null); setApprovalError(""); setConfirmed(false); setMessage(""); setDirty(false); setNeedsReview(false);
    void loadBom(row, row.approval?.snapshot);
  }
  const completeConnection = fields.every(field => ["output_version", "mold_code"].includes(field) || values[field]?.trim());
  const completeMaterial = completeConnection && !bomLoading && !bomError
    && arePlanBomRequirementsValid(bomSource, materialOptions, inputs, editing?.planned_quantity || "");
  const currentRow = data?.rows.find(row => row.uid === editing?.uid);
  const missingConnection = fields.filter(field => !["output_version", "mold_code"].includes(field) && !values[field]?.trim());
  const saveRequirements = [
    !reason.trim() ? (zh ? "填写确认依据（必填）" : "확인 사유 입력 (필수)") : "",
    !confirmed ? (zh ? "勾选确认（必填）" : "확인 체크 (필수)") : "",
    editing?.quantity_valid === false ? (zh ? "计划量范围或小数精度有误，请先修正原生产计划" : "계획수량 범위·소수 정밀도 오류 · 원본 생산계획 수정 필요") : "",
    !completeMaterial ? (zh ? "核对BOM、配比和MES连接信息" : "BOM·배합·MES 연결정보 확인") : "",
    needsReview || currentRow?.version !== editing?.version ? (zh ? "核对最新计划版本" : "최신 계획 버전 확인") : "",
  ].filter(Boolean);
  const canSave = data?.can_edit && confirmed && reason.trim() && !busy && !dateReviewRequired && !needsReview
    && currentRow?.id === editing?.id && currentRow?.version === editing?.version
    && !!editing?.part_no.trim() && editing.quantity_valid !== false && completeMaterial;
  async function reviewLatest() {
    if (busy || dateReviewRequired) return;
    setReviewing(true);
    try {
    const result = await query.refetch();
    if (!result.data || result.isError) return;
    if (defaultTarget) {
      setMessage(zh ? "请重新选择已确认的计划，再审核默认原料。" : "확인된 계획을 다시 선택해 기본원료 변경을 검토하세요.");
      return;
    }
    const current = result.data.rows.find(row => row.uid === editing?.uid);
    if (!current) {
      const notice = zh ? "此计划已移除或需确认任务，请重新选择计划；草稿仍保留。" : "계획이 삭제되었거나 작업 확인이 필요합니다. 초안을 보존했으니 계획을 다시 선택하세요.";
      setMessage(notice); setApprovalError(notice);
      return;
    }
    const loaded = await loadBom(current, null, bomSource ? { source: bomSource, inputs, options: materialOptions } : undefined, true);
    if (!loaded) return;
    setEditing(current); setConfirmed(false); setNeedsReview(false); setApprovalError(""); setDirty(true);
    setMessage(zh ? `已读取计划v${current.version}与BOM，请核对完整用料后重新确认。` : `계획 v${current.version}과 BOM을 읽었습니다. 전체 투입 자재를 확인한 뒤 다시 승인하세요.`);
    } finally { setReviewing(false); }
  }
  const currentDefaultRow = data?.rows.find(row => row.uid === defaultTarget?.uid);
  const canSaveDefault = data?.can_edit && data.can_manage_defaults && defaultConfirmed && defaultReason.trim()
    && !busy && !dateReviewRequired && !needsReview && currentDefaultRow?.id === defaultTarget?.id
    && currentDefaultRow?.version === defaultTarget?.version && currentDefaultRow?.default_version === defaultTarget?.default_version;
  const defaultForm = data && defaultTarget && <form className="plan-workflow__editor" onSubmit={e => { e.preventDefault(); if (canSaveDefault) submit({ action: "save_default", plan_id: defaultTarget.id, version: defaultTarget.version, default_version: defaultTarget.default_version, reason: defaultReason }); }}>
      <h4>{defaultTarget.part_no} · {zh ? "明确修改默认原料" : "품번 기본원료 명시적 변경"}</h4>
      <p>{zh ? "将此任务已确认的原料快照保存为新默认版本，供该日期起的新确认推荐使用。" : "이 작업에서 이미 확인한 원료 스냅샷을 새 기본 버전으로 저장합니다. 이 날짜부터 새 확인의 추천값으로 사용합니다."}</p>
      <p>{defaultTarget.approval?.snapshot.inputs.map(row => `${row.material_name} · ${row.material_code} (${row.numerator} ${row.unit_name} / ${row.denominator})`).join(", ")}</p>
      <label>{zh ? "默认值变更依据" : "기본값 변경 근거"}<input required maxLength={500} value={defaultReason} onChange={e => { setDirty(true); setDefaultConfirmed(false); setDefaultReason(e.target.value); }} /></label>
      <label className="plan-workflow__check"><input type="checkbox" checked={defaultConfirmed} onChange={e => { setDirty(true); setDefaultConfirmed(e.target.checked); }} />{zh ? "此变更为产品默认原料；并非单次替代" : "일회 대체가 아니라 이 품번의 기본원료 변경임을 확인합니다"}</label>
      <div className="plan-workflow__actions"><Button size="sm" disabled={!canSaveDefault}>{zh ? "保存新默认版本" : "새 기본 버전 저장"}</Button>
      <Button type="button" size="sm" variant="secondary" onClick={() => leave(clearDraft)}>{zh ? "取消" : "취소"}</Button></div>
    </form>;
  function dayPicker(rows: WorkflowRow[], selected: WorkflowRow, editable: boolean) {
    return <select aria-label={zh ? "确认日期／计划量" : "확인 날짜 / 계획량"} value={selected.uid}
      onChange={e => { const next = rows.find(row => row.uid === e.target.value); if (next) leave(() => { setDayUid(next.uid); if (editable) edit(next); }); }}>
      {rows.map(row => <option key={row.uid} value={row.uid}>{row.plan_date} · {row.planned_quantity.replace(/\.0+$/, "")} · {row.approval ? (zh ? "已确认" : "확인됨") : (zh ? "待确认" : "미확인")}</option>)}
    </select>;
  }
  function materialDayScope(row: WorkflowRow, unit: unknown) {
    const unitName = typeof unit === "string" ? (!zh && unit === "个" ? "개" : unit) : "";
    const quantity = row.planned_quantity.replace(/\.0+$/, "");
    return <span className="plan-workflow__source">{zh
      ? `当日需求量 · ${row.plan_date.slice(5)} · 按${quantity}${unitName}计算`
      : `일별 필요량 · ${row.plan_date.slice(5)} · ${quantity}${unitName} 기준`}</span>;
  }
  function outsideMaterialScope(group: WorkflowGroup, rows: WorkflowRow[]) {
    const count = group.members.length - rows.length;
    return count > 0 && <span className="plan-workflow__source">{zh
      ? `范围外计划 ${count} 项 · 扩大期间查看` : `조회 밖 계획 ${count}건 · 기간을 넓혀 확인`}</span>;
  }
  function materialForm(group: WorkflowGroup, rows: WorkflowRow[], more: ReactNode) {
    if (!data || !editing) return null;
    return <form id="plan-material-draft" className="plan-workflow__editor" onSubmit={e => { e.preventDefault(); if (canSave) submit({
      action: "approve", plan_id: editing.id, uid: editing.uid, version: editing.version,
      bom_hash: bomSource?.hash, bom_version: bomSource?.version, inputs,
      resource_code: editing.machine_name, mold_code: values.mold_code || "", reason, confirmed: true }); }}>
      <div className="plan-workflow__material-heading">{rows.length > 1 && dayPicker(rows, editing, true)}{materialDayScope(editing, values.output_unit_name)}</div>
      {bomLoading || bomError || !bomSource ? (bomLoading ? <p role="status">{zh ? "正在读取原料来源…" : "원료 출처 조회 중…"}</p>
        : <div className="plan-workflow__bom-error">
          <Button size="sm" variant="secondary" type="button" onClick={() => void (needsReview ? reviewLatest() : loadBom(editing, editing.approval?.snapshot,
            bomSource ? { source: bomSource, inputs, options: materialOptions } : undefined))}>{zh ? "重新查询BOM" : "BOM 재조회"}</Button></div>) : <>
        <PlanBomInputs source={bomSource} options={materialOptions} onOptionsChange={setMaterialOptions}
          onSearch={code => searchPlanMaterials(scope, editing, code)} quantity={editing.planned_quantity}
          value={inputs} onChange={next => { changed(); setInputs(next); }} disabled={busy || needsReview} ko={!zh}
          renderAdvanced={advanced => <details key={editing.uid} className="plan-workflow__more"><summary>{zh ? "详细信息" : "자세히"}</summary>
      {materialProposal?.warnings.map(code => <span key={code} className="plan-workflow__blocked">{label(code)}</span>)}

      <div className="plan-workflow__material-heading">
        {materialProposal && <span className="plan-workflow__source">{materialSourceLabel(materialProposal.source, !zh)}</span>}
        <span className="plan-workflow__source">{zh ? `计划 v${editing.version}` : `계획 v${editing.version}`}</span>
        {dirty && <span className="plan-workflow__draft-state"><strong>{zh ? "未保存" : "미저장"}</strong><span>{zh ? `编辑版本 v${editing.version}` : `편집 기준 v${editing.version}`}</span></span>}
        {outsideMaterialScope(group, rows)}</div>
            {advanced}
        <details className="plan-workflow__connection-fold"><summary>{zh ? "MES连接信息" : "MES 연결 정보"}</summary><div className="plan-workflow__connection-line"><span>{zh ? "MES设备" : "MES 설비"}: {editing.machine_name}</span>
          <label><span>{zh ? "模具／设置" : "금형·셋업"}</span><input aria-label={fieldLabels.mold_code[zh ? 1 : 0]}
            value={values.mold_code || ""} maxLength={255} disabled={busy || needsReview}
            onChange={e => { changed(); setValues(current => ({ ...current, mold_code: e.target.value })); }} /></label>
          <div className="plan-workflow__connection-read">{(["process_code", "route_code", "output_unit_name"] as const).map(field =>
            <span key={field}>{fieldLabels[field][zh ? 1 : 0]}: {values[field] || "—"}</span>)}</div></div></details>
            {more}
          </details>} />
        {!!missingConnection.length && <span className="plan-workflow__blocked">{zh ? "缺少必填连接信息" : "필수 연결정보 누락"}: {missingConnection.map(field => fieldLabels[field][zh ? 1 : 0]).join(" · ")}</span>}
      </>}
      {dirty && (editing.approval || currentRow && currentRow.version !== editing.version) && <div className="plan-workflow__draft-state">
        {editing.approval && <span>{zh ? "已保存原料" : "저장된 자재"}: {editing.approval.snapshot.inputs.map(input => input.material_code).join(" + ")}</span>}
        {currentRow && currentRow.version !== editing.version && <strong>{zh ? `最新版本 v${currentRow.version} · 请核对最新计划` : `최신 v${currentRow.version} · 최신 계획 확인 필요`}</strong>}
      </div>}
      <div className="plan-flow__evidence" role="group" aria-label={zh ? "确认依据" : "확인 근거"}>{([
        ["bom", "BOM 지정 원료", "BOM指定原料"], ["previous", "지난번과 동일", "与上次相同"],
        ["stock", "현장 재고 확인", "已核对现场库存"], ["custom", "직접 입력", "直接输入"],
      ] as const).map(([key, koText, zhText]) => <Button type="button" size="sm" variant="ghost" key={key}
        aria-pressed={evidence === key} disabled={busy || needsReview || dateReviewRequired}
        onClick={() => { changed(); setEvidence(key); setReason(key === "custom" ? "" : zh ? zhText : koText); }}>{zh ? zhText : koText}</Button>)}</div>
      <div className="plan-workflow__confirmation">
        {evidence === "custom" && <label className="plan-workflow__reason"><span>{zh ? "确认依据 *" : "확인 근거 *"}</span><input aria-label={zh ? "确认理由／依据" : "확인 사유 / 근거"}
          required maxLength={500} value={reason} disabled={busy || dateReviewRequired || needsReview}
          onChange={e => { if (busy || dateReviewRequired || needsReview) return; changed(); setReason(e.target.value); }} /></label>}
        <label className="plan-workflow__check"><input type="checkbox" checked={confirmed} disabled={busy || dateReviewRequired || needsReview || bomLoading || !!bomError || !bomSource}
          onChange={e => { if (busy || dateReviewRequired || needsReview || bomLoading || bomError || !bomSource) return; setDirty(true); setConfirmed(e.target.checked); }} />
          {zh ? "确认计划·完整用料（必选）" : "계획·전체 원료 확인 (필수)"}</label>
        <div className="plan-workflow__confirm-actions">
          <Button type="submit" size="sm" disabled={!canSave} aria-describedby="plan-workflow-save-help">{zh ? "确认原料" : "원료 확정"}</Button>
          <Button type="button" size="sm" variant="secondary" onClick={() => leave(clearDraft)}>{zh ? "取消" : "취소"}</Button>
          {needsReview && <Button size="sm" variant="secondary" type="button" disabled={query.isFetching || mutate.isPending}
            onClick={reviewLatest}>{zh ? "核对最新计划" : "최신 계획 확인"}</Button>}
          <span id="plan-workflow-save-help" role={approvalError || bomError ? "alert" : undefined}
            className={approvalError || bomError ? "plan-workflow__approval-error" : "plan-workflow__source"}
            title={saveRequirements.join(" · ")}>{approvalError || bomError || saveRequirements[0] || (zh ? "确认已齐" : "필수 확인 완료")}</span>
        </div>
      </div>
    </form>;
  }
  function compactDetail(group: WorkflowGroup, rows: WorkflowRow[], selected: boolean, more: ReactNode) {
    if (selected) return materialForm(group, rows, more);
    const row = rows.find(row => row.uid === dayUid) || rows[0];
    if (!row) return <span>{zh ? "扩大日期范围以确认。" : "조회 기간을 넓혀 확인하세요."}</span>;
    return <>{!row.approval && !row.material_proposal?.bom_source && <p className="plan-workflow__source">{zh
      ? "原料未读取 · 读取原料后可选择BOM指定原料、上次确认或最近MES工单原料。"
      : "원료 미조회 · 원료를 불러오면 BOM 지정 원료·지난 확정·최근 MES 工单 원료를 고를 수 있습니다."}</p>}
      <div className="plan-workflow__read-line">{rows.length > 1 && dayPicker(rows, row, false)}
      <span className="plan-workflow__material-summary">{materialDayScope(row, row.approval?.snapshot.output_unit_name)}{row.approval?.snapshot.inputs.map(input => <span key={`${input.material_id}:${input.unit_id}`}>{input.material_name} · {zh ? "配比" : "배합"} {input.numerator}/{input.denominator} · {zh ? "所需" : "필요"} {materialRequirement(row.planned_quantity, input.numerator, input.denominator) ?? "—"} {input.unit_name}</span>)}{!row.approval && label(group.blockers[0] || "material_confirmation")}</span>
      {row.approval && <span className="plan-workflow__actor">{zh ? "实际确认" : "실제 확인"}: {row.approval.actor_name || "—"}<small><time dateTime={row.approval.approved_at}>{planConfirmationTime(row.approval.approved_at)}</time></small></span>}
      {outsideMaterialScope(group, rows)}
    </div><details key={row.uid} className="plan-workflow__more"><summary>{zh ? "详细信息" : "자세히"}</summary>{more}</details></>;
  }
  const workflowItems = (data?.preview || []).map(group => {
    const rows = group.members.map(uid => data?.rows.find(row => row.uid === uid)).filter((row): row is WorkflowRow => !!row);
    const requests = data?.requests.filter(row => row.work_order_code === group.work_order_code) || [];
    const request = requests.find(row => row.can_send === true) || requests.find(row => row.state !== "superseded") || requests[0];
    const localResult = request ? serviceResults[request.uid] : undefined;
    const serviceResult = request && request.dispatch_state !== "confirmed"
      && (!["created", "already_exists", "confirmed"].includes(request.state)
        || sendAttempts.has(request.uid) && !!localResult?.dispatch_state)
      && (!canReleasePlanSendAttempt(request) || sendAttempts.has(request.uid)) ? localResult : undefined;
    const mesId = safeMesId(serviceResult?.mes_id) || safeMesId(request?.mes_id) || safeMesId(group.mes_id);
    const requestState = serviceResult?.state || planRequestState(request);
    const dispatchState = serviceResult?.dispatch_state || request?.dispatch_state
      || (typeof request?.last_result?.dispatch_state === "string" ? request.last_result.dispatch_state : undefined);
    const creationBlockers = serviceResult?.blockers || request?.blockers || [];
    const creationPermission = creationBlockers.includes("permission_required");
    const dispatchBlockers = serviceResult?.dispatch_blockers || request?.dispatch_blockers
      || (Array.isArray(request?.last_result?.dispatch_blockers) ? request.last_result.dispatch_blockers : []);
    const dispatchText = dispatchBlockers.includes("permission_required") ? `下发 · ${label("permission_required")}`
      : dispatchState ? (dispatchLabels[dispatchState]?.[zh ? 1 : 0] || dispatchState) : "";
    return { group, rows, request, mesId, requestState, dispatchState, creationPermission, dispatchText, creationBlocker: creationBlockers.find(code => code === "request_scope_or_replay_rejected"),
      stage: planWorkflowStage(group, rows, requestState, mesId, dispatchState) };
  });
  function canPrepareItem(item: PlanFlowItem) {
    const { group, rows, request, mesId } = item;
    return data?.write_enabled === true && data.can_edit === true && item.stage === "issue" && !mesId
      && group.operation !== "unchanged" && group.members.length === 1 && !group.blockers.length
      && rows[0]?.plan_date === start && !!rows[0]?.approval && rows[0]?.quantity_valid !== false
      && !!group.part_no.trim() && !!data.daily_order_machines?.includes(group.machine_name)
      && (!request || request.operation === "create" && request.attempt === 0
        && ["disabled", "prepared", "failed"].includes(request.state) && !request.blockers.length
        && !sendAttempts.has(request.uid));
  }
  const dailyCreateKeys = workflowItems.filter(({ group, rows, request, mesId }) => group.members.length === 1
    && rows[0]?.plan_date === start && !!rows[0]?.approval && rows[0]?.quantity_valid !== false
    && !!group.part_no.trim() && !group.blockers.length && (!mesId || canResumePlanDispatch(request))
    && (!data?.daily_order_machines || data.daily_order_machines.includes(group.machine_name))
    && (!request || canSendPlanRequest(data!, group, request, sendAttempts))).map(({ group }) => group.key);
  const selectedItem = editing ? workflowItems.find(item => item.group.members.includes(editing.uid))
    : workflowItems.find(item => item.group.key === expanded);
  const today = data?.current_business_date || date, tomorrow = addIsoDateDays(today, 1);
  function selectItem(item: PlanFlowItem | null) { leave(() => {
    clearDraft(); setExpanded(item?.group.key || null);
    const row = item?.rows[0];
    if (row && !row.approval && row.part_no.trim() && row.material_proposal?.bom_source && data?.can_edit) edit(row);
  }); }
  function flowStatus(item: PlanFlowItem, state: FlowState) {
    if (editing && item.group.members.includes(editing.uid) && dirty) return zh ? "草稿未确认" : "초안 미확정";
    if (item.creationPermission) return `${zh ? "创建" : "생성"} · ${label("permission_required")}`;
    if (item.creationBlocker) return label(item.creationBlocker);
    if (state.stage === "order" && !item.mesId && !item.request?.blockers.length
      && (!item.request || !sendAttempts.has(item.request.uid)) && (item.stage === "issue" || item.request?.attempt === 0 && ["disabled", "prepared", "failed"].includes(item.requestState || "")))
      return zh ? "待创建" : "생성 대기";
    if (item.mesId && item.dispatchText && item.dispatchState !== "confirmed") return item.dispatchText;
    if (state.issue) return label(state.issue);
    if (state.stage === "order" && item.requestState && !["disabled", "prepared"].includes(item.requestState)) return label(item.requestState);
    if (state.complete) return state.pilot ? (zh ? "入库已核验" : "입고 확인 완료") : (zh ? "原料已确认" : "원료 확정 완료");
    return state.stage === "materials" ? (zh ? "原料待确认" : "원료 확정 대기") : PLAN_FLOW_COPY[state.stage].name[zh ? 1 : 0];
  }
  function rowAction(item: PlanFlowItem, state: FlowState) {
    const { group, request, rows } = item, row = rows[0];
    const eligible = !!data && canSendPlanRequest(data, group, request, sendAttempts);
    const selected = editing && group.members.includes(editing.uid);
    if (selected) return <Button type="button" size="sm" variant="secondary" disabled>{zh ? "已选中" : "선택됨"}</Button>;
    if (state.stage === "materials") return <Button type="button" size="sm" variant={state.complete ? "secondary" : "primary"}
      aria-label={`${zh ? "选择原料" : "원료 선택"} ${group.part_no} ${group.machine_name}`}
      disabled={!data?.can_edit || busy || dateReviewRequired || !row || !group.part_no.trim()}
      onClick={() => row && leave(() => { setExpanded(group.key); edit(row); })}>{state.complete ? (zh ? "原料详情" : "원료 확인") : (zh ? "确认原料" : "원료 확정")}</Button>;
    if (state.pilot && (item.stage === "issue" || eligible)) return <Button type="button" size="sm"
      disabled={serviceLocked || (!eligible && !canPrepareItem(item))}
      onClick={() => eligible && request ? createRequests([request.uid]) : createRequests([], [group.key])}>
      {canResumePlanDispatch(request) ? (zh ? "继续下发" : "下发 진행") : (zh ? "创建·下发" : "생성·下发")}</Button>;
    if (canRecheckPlanRequest(request)) return <Button type="button" size="sm" variant="secondary" disabled={serviceLocked}
      onClick={() => request && recheck(request.uid)}>{zh ? "复查MES" : "MES 재조회"}</Button>;
    return <Button type="button" size="sm" variant="secondary" disabled={busy} onClick={() => selectItem(item)}>{state.stage === "plan" ? (zh ? "核对计划" : "계획 확인") : (zh ? "查看" : "상세 확인")}</Button>;
  }
  return <div className="plan-workflow__body">
    {dateChanged && <div className="plan-workflow__discard" role={dateReviewRequired ? "alert" : "status"} data-workflow-date-review>
      <span>{busy
        ? (zh ? `正在确认${start}的处理结果；生产计划基准日已改为${date}。` : `${start} 처리 결과를 확인 중입니다. 생산계획 기준일은 ${date}로 바뀌었습니다.`)
        : (zh ? `生产计划基准日${date}；原料编辑范围仍从${start}开始。` : `생산계획 기준일 ${date} · 원료 편집 시작일 ${start}`)}</span>
      <Button size="sm" variant="secondary" type="button" disabled={busy} onClick={adoptDate}>{dirty || editing || defaultTarget ? (zh ? "放弃草稿并切换基准日" : "초안 버리고 기준일 변경") : (zh ? "切换基准日" : "기준일 변경")}</Button>
      {dateReviewRequired && <Button size="sm" variant="secondary" type="button" disabled={busy} onClick={() => { if (busy) return; setRetainedForDate(date); setConfirmed(false); setDefaultConfirmed(false); }}>{zh ? "保留原范围继续编辑" : "기존 범위에서 계속 편집"}</Button>}
    </div>}
    <fieldset disabled={busy || dateReviewRequired} style={{ border: 0, padding: 0, margin: 0, minWidth: 0 }}>
    <div className="plan-workflow__heading plan-flow__heading"><h3 className="panel__title">{zh ? "生产计划 → 原料确认 → MES工单" : "생산계획 → 원료 확정 → MES 작업지시"}</h3>
      <div className="ui-segmented-control" aria-label={zh ? "计划日" : "계획일"}>
        {[[tomorrow, zh ? "明日准备" : "내일 준비"], [today, zh ? "今日进度" : "오늘 진행"]].map(([day, text]) => <Button type="button" size="sm" variant="ghost" key={day}
          aria-pressed={start === day} onClick={() => leave(() => { clearDraft(); setStart(day); setExpanded(null); setStageFilter("all"); setSelectedRequests([]); })}>{text} {day.slice(5).replace("-", "/")}</Button>)}
      </div>
      <div className="ui-segmented-control" aria-label={zh ? "工艺" : "공정"}>{(["injection", "machining"] as const).map(next => <Button type="button" size="sm" variant="ghost" key={next}
        aria-pressed={type === next} onClick={() => leave(() => { clearDraft(); setExpanded(null); setType(next); setStageFilter("all"); setSelectedRequests([]); })}>{next === "injection" ? (zh ? "注塑" : "사출") : (zh ? "加工" : "가공")}</Button>)}</div>
      <span className="plan-flow__upload" title={`${zh ? "上传" : "업로드"} ${data?.latest_upload_at ? planConfirmationTime(data.latest_upload_at) : "—"} · ${zh ? "试点" : "시범"} ${data?.daily_order_machines?.join(", ") || "—"}`}>
        {zh ? "上传" : "업로드"} {data?.latest_upload_at ? planConfirmationTime(data.latest_upload_at).slice(5) : "—"} · {zh ? "试点" : "시범"} {data?.daily_order_machines?.join(", ") || "—"}</span>
      <Button type="button" size="sm" variant="secondary" onClick={() => void refreshWorkflow()}>{zh ? "刷新" : "새로고침"}</Button>{collapseControl}
    </div>
    {pendingChange && <div className="plan-workflow__discard" role="alert"><span>{zh ? "有未保存的草稿。是否放弃？" : "미저장 초안이 있습니다. 버리고 이동할까요?"}</span>
      <Button size="sm" variant="secondary" type="button" onClick={() => { const next = pendingChange; setPendingChange(null); next(); }}>{zh ? "放弃草稿并继续" : "초안 버리고 이동"}</Button><Button size="sm" variant="secondary" type="button" onClick={() => setPendingChange(null)}>{zh ? "继续编辑" : "계속 편집"}</Button></div>}
    {query.isLoading && <p role="status">{zh ? "加载准备信息…" : "준비 정보를 불러오는 중…"}</p>}
    {query.isError && <p role="alert">{zh ? "准备信息加载失败，现有生产计划仍可使用。" : "준비 정보를 불러오지 못했습니다. 기존 생산계획은 계속 사용할 수 있습니다."}</p>}
    {message && !editing && <p role="status" className="plan-workflow__message">{message}</p>}
    {serviceNotice && <p role="status" className="plan-workflow__message">{serviceNotice}</p>}
    {needsReview && !editing && <Button size="sm" variant="secondary" type="button" disabled={query.isFetching || mutate.isPending} onClick={reviewLatest}>{zh ? "核对最新计划" : "최신 계획 확인"}</Button>}
    {data && <>
    <PlanLifecyclePanel key={`${start}:${type}`} scope={{ date: start, plan_type: type }} language={language}
      locked={serviceLocked} attempts={lifecycleAttempts} onPendingChange={setLifecyclePending}
      selectedPlanUid={selectedItem?.rows[0]?.uid} selectedWorkOrderCode={selectedItem?.group.work_order_code}>
      {(lifecycle, lifecycleDetail, manual) => <PlanFlowBoard language={language} items={workflowItems} pilots={data.daily_order_machines || []}
        lifecycle={lifecycle} selectedKey={selectedItem?.group.key || null} filter={stageFilter}
        onFilter={next => leave(() => { clearDraft(); setExpanded(null); setStageFilter(next); })} onSelect={selectItem}
        action={rowAction} status={flowStatus} locked={busy || dateReviewRequired} latestUploadAt={data.latest_upload_at}
        lifecycleDetail={lifecycleDetail} manual={manual}
        actions={<>
          <Button type="button" size="sm" variant="secondary" disabled={serviceLocked || !data.can_edit || !dayRows.length || new Set(dayRows.map(row => row.part_no)).size > PLAN_CREATE_BATCH_LIMIT}
            title={serviceLocked ? (zh ? "请先保存或取消草稿并核对日期" : "초안 저장·취소 및 날짜 확인 필요") : undefined} onClick={refreshDayMaterials}>{zh ? "① 读取原料" : "① 원료 불러오기"}</Button>
          <Button type="button" size="sm" variant="secondary" disabled={serviceLocked || !data.can_edit || !safeMaterialRows.length || safeMaterialRows.length > PLAN_CREATE_BATCH_LIMIT}
            title={!safeMaterialRows.length ? (zh ? "读取原料后，候选唯一或同设备已确认项可批量确认" : "원료 조회 후 단일 후보·같은 설비 확정 이력만 일괄 확인") : undefined}
            onClick={approveSafeMaterials}>{zh ? `② 批量确认 ${safeMaterialRows.length}` : `② 일괄 확정 ${safeMaterialRows.length}`}</Button>
          <Button type="button" size="sm" disabled={serviceLocked || !data.write_enabled || !dailyCreateKeys.length || dailyCreateKeys.length > PLAN_CREATE_BATCH_LIMIT}
            title={!data.write_enabled ? (zh ? "MES创建OFF" : "MES 생성 OFF") : !dailyCreateKeys.length ? (zh ? "先确认试点设备原料" : "시범 설비 원료 확정 필요") : undefined}
            onClick={() => createRequests([], dailyCreateKeys)}>{zh ? `③ 工单创建·下发 ${dailyCreateKeys.length}` : `③ 工单 생성·下发 ${dailyCreateKeys.length}`}</Button>
          {serviceProgress && <span role="status">{serviceProgress.completed}/{serviceProgress.total}</span>}
        </>}
        detail={more => selectedItem && <>
          {compactDetail(selectedItem.group, selectedItem.rows, !!editing && selectedItem.group.members.includes(editing.uid), more)}
          {!editing && selectedItem.rows[0]?.approval && <Button type="button" size="sm" variant="secondary" disabled={!data.can_edit || busy || dateReviewRequired}
            onClick={() => leave(() => edit(selectedItem.rows[0]))}>{zh ? "查看·修改原料" : "원료 확인·수정"}</Button>}
          {selectedItem.request && <label className="plan-workflow__check"><input type="checkbox" aria-label={`${zh ? "选择" : "선택"} ${selectedItem.group.part_no} ${selectedItem.group.machine_name}`}
            checked={selectedRequests.includes(selectedItem.request.uid)} disabled={serviceLocked || !canSendPlanRequest(data, selectedItem.group, selectedItem.request, sendAttempts)
              || (!selectedRequests.includes(selectedItem.request.uid) && selectedRequests.length >= PLAN_CREATE_BATCH_LIMIT)}
            onChange={event => { const request = selectedItem.request; if (!request || serviceLocked || !canSendPlanRequest(data, selectedItem.group, request, sendAttempts)) return;
              setSelectedRequests(prior => event.target.checked ? (prior.length >= PLAN_CREATE_BATCH_LIMIT || prior.includes(request.uid) ? prior : [...prior, request.uid]) : prior.filter(uid => uid !== request.uid)); }} />{zh ? "选择工单" : "工单 선택"}</label>}
        </>} />}
    </PlanLifecyclePanel>
    {!!selectedRequests.length && <div className="plan-workflow__send-actions"><span>{zh ? `已选 ${selectedRequests.length}／${PLAN_CREATE_BATCH_LIMIT}` : `선택 ${selectedRequests.length} / ${PLAN_CREATE_BATCH_LIMIT}`}</span>
      <Button type="button" size="sm" disabled={serviceLocked || !selectedEligible.length || selectedEligible.length !== selectedRequests.length} onClick={() => createRequests([...selectedEligible])}>{zh ? "选择工单 创建·下发" : "선택 工单 생성·下发"}</Button>
      <Button type="button" size="sm" variant="secondary" disabled={busy} onClick={() => setSelectedRequests([])}>{zh ? "清除选择" : "선택 해제"}</Button></div>}
    {data.can_manage_defaults && <details className="plan-workflow__diagnostics"><summary>{zh ? "管理员设置" : "관리자 설정"}</summary>
      <details className="plan-workflow__policy"><summary>{zh ? "生产规则" : "생산 규칙"}</summary><p>{zh ? "每个计划日、设备、序号对应一个工单，08:00～次日08:00。创建后下发并核对；不自动开工、关闭或生成检验。" : "계획일·설비·순번당 工单 1건, 08:00~익일 08:00. 생성 후 下发 결과를 확인합니다. 자동 开工·마감·검사 생성은 하지 않습니다."}</p></details>
      {editing && <div className="plan-workflow__connection-read">{(["bom_version", "process_num", "output_unit_id", "output_version"] as const).map(field =>
        <span key={field}>{fieldLabels[field][zh ? 1 : 0]}: {values[field] || "—"}</span>)}</div>}
      {editing?.approval && <Button size="sm" variant="secondary" type="button" onClick={() => leave(() => { const row = editing; clearDraft(); setDefaultTarget(row); setDefaultReason(""); setDefaultConfirmed(false); })}>{zh ? "修改默认原料" : "기본원료 변경"}</Button>}
    </details>}
    {defaultForm}
    {data.can_manage_defaults && !!data.requests.length && <details className="plan-workflow__requests"><summary>{zh ? "管理员记录" : "관리자 기록"} ({data.requests.length})</summary>{data.requests.map(row => <div key={row.uid}><span>{zh ? "本地准备编号" : "로컬 준비번호"}: <strong>{row.work_order_code}</strong></span><span>{label(planRequestState(row) || row.state)}</span>{safeMesId(row.mes_id) && <span>MES #{row.mes_id}</span>}{row.blockers.map(code => <span key={code}>{label(code)}</span>)}{row.dispatch_blockers?.map(code => <span key={`dispatch:${code}`}>下发 · {label(code)}</span>)}{canRecheckPlanRequest(row) && <Button size="sm" variant="secondary" type="button" disabled={serviceLocked} onClick={() => recheck(row.uid)}>{zh ? "复查MES" : "MES 재조회"}</Button>}</div>)}</details>}
    </>}
    </fieldset>
  </div>;
}
