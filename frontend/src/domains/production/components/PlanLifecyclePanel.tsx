import { useRef, useState, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { getPlanLifecycle, runPlanLifecycle, type LifecycleRun } from "../plan-lifecycle-api";
import { canRunLifecycle, isNextLifecycleDay, lifecycleFence, lifecycleLabel, lifecycleQuantity, lifecycleBacklogNeedsAttention,
  type LifecycleData, type LifecycleIntent, type LifecycleScope } from "../plan-lifecycle";
import type { AppLanguage } from "@/shared/i18n/language";

type Props = { scope: LifecycleScope; language: AppLanguage; locked: boolean; attempts: Set<string>;
  onPendingChange: (pending: boolean) => void; selectedPlanUid?: string; selectedWorkOrderCode?: string | null;
  children?: (data: LifecycleData | undefined, detail: ReactNode, manual: ReactNode) => ReactNode };
const closureWarnings = new Set(["waiting_tasks_block_close", "unfinished_tasks_block_close", "task_closure_unverified"]);
const actionWarnings = new Set(["late_progress_report", "material_input_review_required", "mes_confirmation_required",
  "report_sync_pending", "task_quantity_not_updated", "task_quantity_unverified"]);
const warningPriority = (code: string) => code === "permission_required" ? 0
  : closureWarnings.has(code) || actionWarnings.has(code) ? 1 : 2;

export function PlanLifecyclePanel({ scope, language, locked, attempts, onPendingChange, selectedPlanUid, selectedWorkOrderCode, children }: Props) {
  const zh = language === "zh", client = useQueryClient();
  const query = useQuery({ queryKey: ["production", "plan-lifecycle", scope], queryFn: () => getPlanLifecycle(scope), retry: false });
  const [reason, setReason] = useState("");
  const [ack, setAck] = useState(false);
  const [selectedMachine, setSelectedMachine] = useState("");
  const [selectedChange, setSelectedChange] = useState("");
  const [selectedReview, setSelectedReview] = useState<string | null>(null);
  const [reviewAck, setReviewAck] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  const [steps, setSteps] = useState(0);
  const [outcome, setOutcome] = useState<LifecycleRun | null>(null);
  const [outcomeAction, setOutcomeAction] = useState<LifecycleIntent["action"] | null>(null);
  const inFlight = useRef(false);
  const data = query.data;
  const unavailable = locked || pending || query.isFetching || query.isError || !query.isFetchedAfterMount;
  const currentDay = data?.current_business_date === scope.date;
  const nextDay = !currentDay && !!data?.next_day_changes_enabled && isNextLifecycleDay(scope.date, data.current_business_date);
  const writable = !!data && data.can_operate && data.write_enabled && (currentDay || nextDay);
  function eligible(intent: LifecycleIntent) {
    const acknowledged = intent.action === "approve_finish" || intent.action === "approve_removed"
      ? !!intent.key && selectedReview === intent.key && reviewAck === intent.key : ack;
    return !!data && !unavailable && canRunLifecycle(data, scope, intent)
      && (intent.action === "recheck" || acknowledged && !!reason.trim()
        && reason.trim().length <= 200 && !attempts.has(lifecycleFence(scope, intent)));
  }
  async function run(intent: LifecycleIntent) {
    if (inFlight.current || !eligible(intent)) return;
    inFlight.current = true; setPending(true); onPendingChange(true); setOutcome(null); setOutcomeAction(intent.action); setSteps(0);
    try {
      const result = await runPlanLifecycle(scope, intent, reason, attempts, (_result, count) => setSteps(count));
      setOutcome(result); setAck(false); setSelectedReview(null); setReviewAck(null);
      await Promise.all([
        client.invalidateQueries({ queryKey: ["production", "plan-lifecycle"] }),
        client.invalidateQueries({ queryKey: ["production", "plan-workflow"] }),
      ]);
    } finally { inFlight.current = false; setPending(false); onPendingChange(false); }
  }
  const machine = data?.shift.machines.find(row => row.machine_name === selectedMachine);
  const change = data?.changes.find(row => row.key === selectedChange);
  const shiftIntent: LifecycleIntent = { action: "shift", key: machine?.key, machine_name: machine?.machine_name };
  const changeIntent: LifecycleIntent = { action: "apply_change", key: change?.key };
  const backlog = data?.backlog;
  const preparation = data?.next_day_preparation;
  const startRecoveries = data?.shift.machines.filter(row => row.start_recovery_code === "plan_changed") || [];
  const removalReviews = data?.changes.filter(row => row.kind === "removed" && row.order_uid
    && (row.review || row.can_recheck || row.failed_reason || row.blockers.length)) || [];
  const startRecovery = zh ? "首序计划已变更。确认原料后，按最新计划创建并下发新工单。"
    : "첫 순번 계획이 바뀌었습니다. 원료를 확정한 뒤 최신 계획으로 새 工单을 생성하고 下发하세요.";
  const issueCode = outcome?.result && !["confirmed", "complete"].includes(outcome.result.state) ? outcome.result.code : null;
  const resultWarnings = [...new Set([...(outcome?.warnings || []), ...(outcome?.result?.warnings || [])])];
  const notices: Record<string, [string, string]> = {
    network: ["요청을 중단했습니다. 재실행하지 말고 저장된 결과를 재확인하세요.", "请求已停止。请复查已保存结果，勿重复执行。"],
    fenced: ["이미 요청한 작업입니다. 결과 재확인이 필요합니다.", "此操作已提交，请复查结果。"],
    unavailable: ["실행 조건이 변경되었습니다. 최신 상태를 확인하세요.", "执行条件已变更，请核对最新状态。"],
    limit: ["50단계에 도달해 중단했습니다. 최신 상태를 확인하세요.", "已达到50步上限，请核对最新状态。"],
    unchanged_key: ["다음 단계가 확인되지 않아 중단했습니다.", "未核验下一步，已停止执行。"],
  };
  function warning(code: string) {
    const known = lifecycleLabel(code, zh);
    return known === "—" ? `${zh ? "需核对" : "확인 필요"} (${code})` : known;
  }
  function warningDescription(code: string) {
    return closureWarnings.has(code) ? `${warning(code)} · ${zh
      ? "同一工单全部任务（含后续顺序）须为已完工(4)或已取消(5)，才可关闭工单。"
      : "같은 工单의 다음 순번을 포함한 모든 任务가 완료(4) 또는 취소(5)여야 마감할 수 있습니다."}` : warning(code);
  }
  const selected = data?.rows.find(row => row.plan_uid === selectedPlanUid
    || !!selectedWorkOrderCode && row.work_order_code === selectedWorkOrderCode);
  const overdueBacklog = !!data && !!backlog?.count && ((backlog.oldest_date || scope.date) < data.current_business_date
    || backlog.rows.some(row => lifecycleBacklogNeedsAttention(row, data.current_business_date)));
  const needsManual = overdueBacklog || !!removalReviews.length || !!startRecoveries.length
    || !!preparation?.rows.some(row => row.warning) || !!data?.changes.some(row => row.kind === "quantity" || row.kind === "removed" || row.kind === "replace" && !!row.order_uid) || pending || !!outcome;
  const acknowledge = writable && <div className="plan-lifecycle__controls">
    <label className="plan-lifecycle__reason"><span>{zh ? "执行依据" : "실행 근거"}</span><input value={reason} maxLength={200} disabled={unavailable}
      onChange={event => { setReason(event.target.value); setAck(false); setReviewAck(null); }} /></label>
    <label className="plan-lifecycle__ack"><input type="checkbox" checked={ack} disabled={unavailable}
      onChange={event => setAck(event.target.checked)} />{zh ? "核对日期·设备·操作" : "날짜·설비·작업 확인"}</label>
  </div>;
  const detail = selected && <section className="plan-lifecycle__selected" aria-label={zh ? "工单跟踪" : "工单 추적"}>
    <div className="plan-lifecycle__heading"><h4>{zh ? "执行与记录" : "실행·기록"}</h4><span>{lifecycleLabel(selected.stage, zh)}</span></div>
    <div className="plan-lifecycle__quantities">{[selected.reported_quantity, selected.inbound_quantity, selected.estimated_quantity].map((value, index) =>
      <span key={index}>{(zh ? ["报工", "入库", "计数估算"] : ["보고", "입고", "카운터 추정"])[index]} <strong>{lifecycleQuantity(value, zh)}</strong></span>)}</div>
    <p>{zh ? "首检" : "초품"}: {selected.first_qc ? `${lifecycleLabel(selected.first_qc.state, zh)} · ${selected.first_qc.done}/${selected.first_qc.total}` : "—"}
      {selected.first_qc?.result && ` · ${lifecycleLabel(selected.first_qc.result, zh)}`} · {zh ? "巡检" : "순회"}: {selected.patrol ? `${selected.patrol.done}/${selected.patrol.total}` : "—"}</p>
    {selected.observed_at && <p className="plan-workflow__source">{zh ? "查询核验" : "조회 확인"} {new Date(selected.observed_at).toLocaleString(zh ? "zh-CN" : "ko-KR", { timeZone: "Asia/Shanghai", hour12: false })}</p>}
    {[...selected.warnings].sort((left, right) => warningPriority(left) - warningPriority(right)).map(code =>
      <p className="plan-workflow__blocked" key={code} title={warningDescription(code)}>{warning(code)}</p>)}
    {selected.task_planned_quantity != null && selected.planned_quantity != null && selected.warnings.includes("task_quantity_not_updated") &&
      <p>工单 {lifecycleQuantity(selected.planned_quantity, zh)} · 任务 {lifecycleQuantity(selected.task_planned_quantity, zh)}</p>}
    {acknowledge}
    <div className="plan-lifecycle__action-pair">
      {selected.can_start && <Button type="button" size="sm" disabled={!eligible({ action: "start", order_uid: selected.order_uid || undefined, key: selected.start_key })}
        onClick={() => void run({ action: "start", order_uid: selected.order_uid || undefined, key: selected.start_key })}>开工</Button>}
      {selected.can_recheck && selected.action_uid && <Button type="button" size="sm" variant="secondary" disabled={!eligible({ action: "recheck", action_uid: selected.action_uid })}
        onClick={() => void run({ action: "recheck", action_uid: selected.action_uid! })}>{zh ? "复查" : "재확인"}</Button>}
    </div>
  </section>;
  const manual = <details className="plan-lifecycle" open={needsManual}>
    <summary>{zh ? "需处理 · 手动操作" : "조치 필요 · 수동 작업"}{backlog?.count ? ` · ${backlog.count}` : ""}</summary>
    <section aria-label={zh ? "工单跟踪" : "工单 추적"}>
    <div className="plan-lifecycle__heading"><h4>{zh ? "工单跟踪" : "工单 추적"}</h4>
      <span>{scope.date} · 08:00 → {zh ? "次日" : "익일"} 08:00</span>
      <Button size="sm" variant="secondary" type="button" disabled={pending || locked || query.isFetching} onClick={() => void query.refetch()}>{zh ? "刷新跟踪" : "추적 새로고침"}</Button></div>
    {query.isLoading && <p role="status">{zh ? "加载跟踪记录…" : "추적 기록 조회 중…"}</p>}
    {query.isError && <p role="alert">{zh ? "跟踪记录读取失败，请重新读取。" : "추적 기록 조회 실패 · 다시 조회하세요."}</p>}
    {data && <>
      {writable && <div className="plan-lifecycle__controls">
        <label className="plan-lifecycle__reason"><span>{zh ? "执行依据" : "실행 근거"}</span><input value={reason} maxLength={200} disabled={unavailable}
          onChange={event => { setReason(event.target.value); setAck(false); setReviewAck(null); }} /></label>
        <label className="plan-lifecycle__ack"><input type="checkbox" checked={ack} disabled={unavailable}
          onChange={event => setAck(event.target.checked)} />{zh ? "核对日期·设备·操作" : "날짜·설비·작업 확인"}</label>
        {currentDay && !!data.shift.machines.length && <div className="plan-lifecycle__action-pair"><select aria-label={zh ? "交班设备" : "교대 설비"} value={selectedMachine} disabled={unavailable}
          onChange={event => { setSelectedMachine(event.target.value); setAck(false); }}><option value="">{zh ? "选择交班设备" : "교대 설비 선택"}</option>
          {data.shift.machines.map(row => <option key={row.machine_name} value={row.machine_name}>{row.machine_name}{!row.can_execute ? (zh ? " · 待核对" : " · 확인 필요") : ""}</option>)}</select>
          <Button size="sm" variant="secondary" type="button" disabled={!machine || !eligible(shiftIntent)} onClick={() => void run(shiftIntent)}>{zh ? "执行交班" : "교대 실행"}</Button></div>}
        {!!data.changes.length && <div className="plan-lifecycle__action-pair"><select aria-label={nextDay ? (zh ? "次日计划变更" : "익일 계획 변경") : (zh ? "当日计划变更" : "당일 계획 변경")} value={selectedChange} disabled={unavailable}
          onChange={event => { setSelectedChange(event.target.value); setAck(false); }}><option value="">{zh ? "选择计划变更" : "계획 변경 선택"}</option>
          {data.changes.map(row => <option key={row.key} value={row.key}>{row.machine_name} · {row.part_no} · {lifecycleLabel(row.kind, zh)}</option>)}</select>
          <Button size="sm" variant="secondary" type="button" disabled={!change || !eligible(changeIntent)} onClick={() => void run(changeIntent)}>{nextDay ? (zh ? "应用次日变更" : "익일 변경 반영") : (zh ? "应用当天变更" : "당일 변경 반영")}</Button></div>}
        {[...(machine?.blockers || []), ...(change?.blockers || [])].map((code, index) => <span className="plan-workflow__blocked" title={warningDescription(code)} key={`${index}:${code}`}>{warning(code)}</span>)}
        {currentDay && data.auto_start_enabled === false && <span>{lifecycleLabel("auto_start_disabled", zh)}</span>}
      </div>}
      {pending && <p role="status" aria-live="polite">{zh ? `正在核验第${steps + 1}步…` : `${steps + 1}단계 확인 중…`}</p>}
      {outcome && <div className="plan-lifecycle__notice" role="status"><span>{outcome.reason === "result"
        ? lifecycleLabel(outcome.result?.state, zh) : notices[outcome.reason]?.[zh ? 1 : 0]}
        {issueCode && <small title={warningDescription(issueCode)}>{warning(issueCode)}</small>}
        {issueCode === "plan_changed" && (outcomeAction === "shift" || outcomeAction === "start") && <small>{startRecovery}</small>}
        {outcomeAction === "approve_removed" && outcome.result?.state === "confirmed"
          && (outcome.result.more || outcome.result.code === "approved_force_finished")
          && <small>{zh ? "任务结果已核验。可继续应用当天变更以关闭工单。" : "任务 결과를 확인했습니다. 당일 변경 반영에서 工单 마감을 계속할 수 있습니다."}</small>}
        {outcomeAction === "approve_removed" && outcome.result?.state === "confirmed" && outcome.result.code === "resumed"
          && <small>{zh ? "任务已继续，请核对当前报工并批准完工。" : "任务를 재개했습니다. 현재 报工을 확인하고 完工을 승인하세요."}</small>}
        {resultWarnings.filter(code => code !== issueCode)
          .map(code => <small key={code} title={warningDescription(code)}>{warning(code)}</small>)}</span>
        {outcome.result?.action_uid && outcome.result.state !== "review" && <Button size="sm" variant="secondary" type="button" disabled={!eligible({ action: "recheck", action_uid: outcome.result.action_uid })}
          onClick={() => void run({ action: "recheck", action_uid: outcome.result!.action_uid! })}>{zh ? "复查结果" : "결과 재확인"}</Button>}</div>}
      {preparation && <section className="plan-lifecycle__preparation" aria-label={zh ? "D+1 准备" : "D+1 준비"}>
        <header>
          <h5>{zh ? "D+1 准备" : "D+1 준비"}</h5>
          <time dateTime={preparation.business_date}>{preparation.business_date}</time>
          <span>{zh ? `未准备警告 ${preparation.warning_after} 起` : `미준비 경고 ${preparation.warning_after}부터`}</span>
        </header>
        {!preparation.rows.length ? <p>{zh ? "次日没有计划。" : "익일 계획이 없습니다."}</p> : <ul>
          {preparation.rows.map(row => <li key={row.machine_name}>
            <div className="plan-lifecycle__preparation-order">
              <strong>{row.machine_name} · {row.sequence}</strong><span>{row.part_no || "—"}</span>
              {row.work_order_code && <small>{row.work_order_code}</small>}
            </div>
            <div className="plan-lifecycle__preparation-status">
              <span className={row.material_confirmed ? "plan-workflow__approved" : "plan-workflow__blocked"}>
                {row.material_confirmed ? (zh ? "原料已确认" : "원료 확정") : (zh ? "待确认原料" : "원료 확정 대기")}</span>
              <span>{row.order_created ? (zh ? "已创建工单" : "工单 생성 확인") : (zh ? "工单尚未确认创建" : "工单 생성 미확인")}</span>
              <span>{row.dispatch_confirmed ? (zh ? "已核验下发" : "下发 확인") : (zh ? "下发未核验" : "下发 미확인")}</span>
            </div>
            {row.warning && <span className="plan-workflow__blocked">{zh ? "08:00 开工准备未完成" : "08:00 开工 준비 미완료"}</span>}
            {row.recovery_code === "plan_changed" && <p>{startRecovery}</p>}
          </li>)}
        </ul>}
      </section>}
      {!!startRecoveries.length && <div className="plan-lifecycle__notice">
        <strong className="plan-workflow__blocked">{startRecoveries.map(row => row.machine_name).join(" · ")}</strong>
        <span>{startRecovery}</span>
      </div>}
      {!!removalReviews.length && <section className="plan-lifecycle__backlog" aria-label={zh ? "移除计划的工单" : "빠진 계획의 工单"}>
        <header><h5>{zh ? "移除计划的工单" : "빠진 계획의 工单"}</h5></header>
        <ul>{removalReviews.map(row => {
          const review = row.review, order = data.rows.find(item => item.order_uid === row.order_uid);
          const approveIntent: LifecycleIntent = { action: "approve_removed", order_uid: row.order_uid || undefined,
            key: review?.key, action_uid: review?.action_uid };
          const recheckIntent: LifecycleIntent = { action: "recheck", action_uid: row.action_uid || undefined };
          const canReview = !!review && canRunLifecycle(data, scope, approveIntent);
          const reviewing = canReview && selectedReview === review.key;
          const blockers = [...new Set([...row.blockers, ...(review ? [review.reason_code] : [])])];
          return <li key={row.order_uid}>
            <div className="plan-lifecycle__backlog-order"><strong>{order?.work_order_code || row.part_no}</strong>
              <span>{row.machine_name}{order?.work_order_code && ` · ${row.part_no}`}</span></div>
            <div className="plan-lifecycle__backlog-reason">
              {blockers.map(code => <span key={code}>{warning(code)}</span>)}
              {row.failed_reason && <span>{row.failed_reason}</span>}
            </div>
            <div className="plan-lifecycle__action-pair">
              {canReview && !reviewing && <Button size="sm" variant="secondary" type="button" disabled={unavailable || attempts.has(lifecycleFence(scope, approveIntent))}
                onClick={() => { setSelectedReview(review.key); setReviewAck(null); }}>
                {zh ? "核对报工" : "报工 검토"}</Button>}
              {row.can_recheck && row.action_uid && <Button size="sm" variant="secondary" type="button" disabled={!eligible(recheckIntent)}
                onClick={() => void run(recheckIntent)}>{zh ? "复查" : "재확인"}</Button>}
            </div>
            {reviewing && <div className="plan-lifecycle__review">
              <span>{review.task_code} · 报工 {review.reported_quantity}</span>
              <label className="plan-lifecycle__ack"><input type="checkbox" checked={reviewAck === review.key} disabled={unavailable}
                onChange={event => setReviewAck(event.target.checked ? review.key : null)} />
                {zh ? "已核对该任务的报工，批准处理完工" : "이 任务의 报工 확인 및 完工 처리 승인"}</label>
              <Button size="sm" variant="secondary" type="button" disabled={!eligible(approveIntent)} onClick={() => void run(approveIntent)}>
                {zh ? "批准完工处理" : "完工 처리 승인"}</Button>
              <Button size="sm" variant="secondary" type="button" disabled={pending} onClick={() => { setSelectedReview(null); setReviewAck(null); }}>
                {zh ? "返回" : "돌아가기"}</Button>
            </div>}
          </li>;
        })}</ul>
      </section>}
      <section className="plan-lifecycle__backlog" aria-label={zh ? "未关闭的前序工单" : "마감 안 된 이전 工单"}>
        <header><h5>{zh ? "未关闭的前序工单" : "마감 안 된 이전 工单"}</h5>
          {backlog && <strong>{backlog.count.toLocaleString(zh ? "zh-CN" : "ko-KR")}{zh ? " 单" : "건"}</strong>}
          {backlog?.oldest_date && <span>{zh ? "最早" : "가장 오래된 날짜"} <time dateTime={backlog.oldest_date}>{backlog.oldest_date}</time></span>}
        </header>
        {!backlog ? <p>{zh ? "前序工单状态未核验。" : "이전 工单 상태 미확인"}</p>
          : backlog.count === 0 ? <p>{zh ? "没有未关闭的前序工单。" : "마감 안 된 이전 工单이 없습니다."}</p>
            : <ul>{backlog.rows.map(row => {
              const review = row.review;
              const approveIntent: LifecycleIntent = { action: "approve_finish", order_uid: row.order_uid,
                key: review?.key, action_uid: review?.action_uid };
              const recheckIntent: LifecycleIntent = { action: "recheck", action_uid: row.action_uid || undefined };
              const reviewing = !!review && selectedReview === review.key;
              const canReview = !!review && canRunLifecycle(data, scope, approveIntent);
              return <li key={row.order_uid}>
                <div className="plan-lifecycle__backlog-order"><time dateTime={row.business_date}>{row.business_date}</time>
                  <strong>{row.work_order_code}</strong><span>{row.machine_name}{row.part_no && ` · ${row.part_no}`}</span></div>
                <div className="plan-lifecycle__backlog-reason"><span>{warning(row.reason_code)}</span>
                  <small>{row.reason_code}</small>{row.failed_reason && <span>{row.failed_reason}</span>}
                  {row.late_progress_report && row.reason_code !== "late_progress_report" && <span className="plan-workflow__blocked">
                    {lifecycleLabel("late_progress_report", zh)}</span>}</div>
                <div className="plan-lifecycle__action-pair">
                  {canReview && !reviewing && <Button size="sm" variant="secondary" type="button" disabled={unavailable || attempts.has(lifecycleFence(scope, approveIntent))}
                    onClick={() => { setSelectedReview(review.key); setReviewAck(null); }}>
                    {zh ? "核对投料记录" : "투입 기록 검토"}</Button>}
                  {row.can_recheck && row.action_uid && <Button size="sm" variant="secondary" type="button" disabled={!eligible(recheckIntent)}
                    onClick={() => void run(recheckIntent)}>{zh ? "复查" : "재확인"}</Button>}
                </div>
                {canReview && reviewing && <div className="plan-lifecycle__review">
                  <span>{review.task_code} · 报工 {review.reported_quantity}</span>
                  <label className="plan-lifecycle__ack"><input type="checkbox" checked={reviewAck === review.key} disabled={unavailable}
                    onChange={event => setReviewAck(event.target.checked ? review.key : null)} />{zh ? "已核对该任务的投料记录，确认强制完工" : "이 任务의 투입 기록 확인 및 강제 完工 승인"}</label>
                  <Button size="sm" variant="secondary" type="button" disabled={!eligible(approveIntent)} onClick={() => void run(approveIntent)}>{zh ? "批准强制完工" : "강제 完工 승인"}</Button>
                  <Button size="sm" variant="secondary" type="button" disabled={pending} onClick={() => { setSelectedReview(null); setReviewAck(null); }}>{zh ? "返回" : "돌아가기"}</Button>
                </div>}
              </li>;
            })}</ul>}
        {backlog?.truncated && <p>{zh ? `显示 ${backlog.rows.length} / ${backlog.count} 单` : `${backlog.count}건 중 ${backlog.rows.length}건 표시`}</p>}
      </section>
    </>}
    </section>
  </details>;
  return children ? children(data, detail, manual) : <>{manual}{detail}</>;
}
