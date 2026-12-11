import { useMemo, type CSSProperties, type ReactNode } from "react";
import { MarqueeLine } from "@/shared/components/MarqueeLine";
import type { AppLanguage } from "@/shared/i18n/language";
import type { BoardTone } from "../board-machine-status";
import { getKioskMachineState, groupKioskMachines } from "../board-kiosk-state";
import type { RealtimeProgressRow, RealtimeProgressSummary } from "../realtime-progress";
import "./injection-kiosk-board.css";

export type InjectionKioskMachine = {
  machineNumber: number;
  tonnage: string;
  row?: RealtimeProgressRow;
  tone: BoardTone;
  currentCycleTimeSec: number | null;
  activePart: string;
  activeModel: string;
  activeFamily: string;
};

type Props = {
  machines: InjectionKioskMachine[];
  businessDate: string;
  latestMesTime: Date | null;
  refreshedAt: number;
  language: AppLanguage;
  isLoading: boolean;
  error: boolean;
  header?: ReactNode;
  renderInspection?: (machine: InjectionKioskMachine) => ReactNode;
  renderTimeline?: (machine: InjectionKioskMachine) => ReactNode;
  elapsedRate?: number;
  summary?: RealtimeProgressSummary;
};

type MachineDisplay = Pick<Props, "renderInspection" | "renderTimeline" | "elapsedRate">;

const copy = {
  ko: {
    title: "사출 실시간 현황판",
    businessDate: "생산 기준일",
    sourceTime: "MES 기준",
    refreshTime: "화면 갱신",
    autoUpdate: "1분 자동 갱신",
    unit: "대",
    machine: "호기",
    seconds: "초",
    attention: "확인 필요",
    noAttention: "확인할 설비 없음",
    empty: "해당 설비 없음",
    missingProduct: "품번 미확정",
    progress: "달성률",
    actual: "실적",
    planned: "계획",
    elapsed: "시간 기준",
    gap: "진도 차이",
    quantity: "실적 / 계획",
    shots: "형합",
    fieldCheck: "현장 확인",
    loading: "사출 현황을 불러오는 중입니다.",
    error: "사출 현황을 갱신하지 못했습니다.",
    groups: {
      running: "생산 중", preparing: "생산준비", stopped: "정지 중",
      completed: "생산 완료", no_plan: "계획 없음", unknown: "상태 미확인",
    },
    reasons: {
      new_run_estimate: "모델 전환 추정·현장 확인", running: "정상 가동", warning: "진도 확인", unplanned: "계획 외 가동", overproducing: "계획 수량 초과",
      preparing: "생산준비 확인", waiting: "생산 시작 대기", production_stopped: "정지 추정",
      shot_issue: "형합 확인", transition_review: "전환 확인", completed: "생산 완료",
      no_plan: "계획 없음", stale: "자료 미수신·지연",
    },
  },
  zh: {
    title: "注塑实时看板",
    businessDate: "生产基准日",
    sourceTime: "MES 基准",
    refreshTime: "刷新时间",
    autoUpdate: "每分钟刷新",
    unit: "台",
    machine: "号机",
    seconds: "秒",
    attention: "需要确认",
    noAttention: "暂无待确认设备",
    empty: "暂无设备",
    missingProduct: "料号待确认",
    progress: "达成率",
    actual: "实绩",
    planned: "计划",
    elapsed: "时间进度",
    gap: "进度差异",
    quantity: "实绩 / 计划",
    shots: "模次",
    fieldCheck: "现场确认",
    loading: "正在读取注塑看板。",
    error: "注塑看板刷新失败。",
    groups: {
      running: "生产中", preparing: "生产准备", stopped: "停机中",
      completed: "生产完成", no_plan: "无计划", unknown: "状态待确认",
    },
    reasons: {
      new_run_estimate: "推测已换型·待现场确认", running: "正常运行", warning: "确认进度", unplanned: "计划外运行", overproducing: "超出计划数量",
      preparing: "确认准备状态", waiting: "待开机", production_stopped: "推定停机",
      shot_issue: "确认合模", transition_review: "确认换产", completed: "生产完成",
      no_plan: "无计划", stale: "数据缺失或延迟",
    },
  },
} as const;

type KioskCopy = typeof copy[AppLanguage];
type State = ReturnType<typeof getKioskMachineState>;
type Group = State["group"];
type Reason = State["reason"];

const primaryGroups = ["running", "preparing", "stopped", "no_plan"] as const;
type RowGroup = "preparing" | "stopped" | "completed" | "unknown";
const clock = new Intl.DateTimeFormat("en-GB", {
  timeZone: "Asia/Shanghai", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
});

function displayTime(time: Date | number | null) {
  return time && Number.isFinite(time instanceof Date ? time.getTime() : time) ? clock.format(time) : "—";
}

function progressOf(machine: InjectionKioskMachine) {
  const rate = machine.row?.progressRate;
  return machine.row?.hasPlan && typeof rate === "number" && Number.isFinite(rate) ? rate : null;
}

function progressText(rate: number | null) {
  return rate === null ? "—" : `${rate.toFixed(1).replace(/\.0$/, "")}%`;
}

const quantity = new Intl.NumberFormat("en-US");

function percentageGap(value: number) {
  return `${value < 0 ? "−" : "+"}${Math.abs(value).toFixed(1).replace(/\.0$/, "")}%p`;
}

function MachineName({ machine, text }: { machine: InjectionKioskMachine; text: KioskCopy }) {
  return <div className="injection-kiosk__machine-name">
    <strong className="injection-kiosk__machine-number">{machine.machineNumber}{text.machine}</strong>
    {machine.tonnage && machine.tonnage !== "-" ? <span>{machine.tonnage.replace(/T$/i, "")}T</span> : null}
  </div>;
}

function ProductIdentity({ machine, text }: { machine: InjectionKioskMachine; text: KioskCopy }) {
  const part = machine.row && machine.activePart && machine.activePart !== "-" ? machine.activePart : text.missingProduct;
  const model = machine.activeModel && machine.activeModel !== "-" ? machine.activeModel : null;
  const identity = [part, model, machine.activeFamily].filter(Boolean).join(" · ");
  return <MarqueeLine className="injection-kiosk__product" title={identity} watch={identity}>
    <strong>{part}</strong>
    {model ? <span>{model}</span> : null}
    {machine.activeFamily ? <b>{machine.activeFamily}</b> : null}
  </MarqueeLine>;
}

function MachineSignals({ machine, display }: { machine: InjectionKioskMachine; display: MachineDisplay }) {
  const timeline = machine.row && (machine.row.hasPlan || machine.row.shotCount > 0)
    ? display.renderTimeline?.(machine) : null;
  const inspection = display.renderInspection?.(machine);
  if (!timeline && !inspection) return null;
  return <div className="injection-kiosk__signals">
    {timeline ? <div className="injection-kiosk__timeline">{timeline}</div> : null}
    {inspection ? <div className="injection-kiosk__inspection">{inspection}</div> : null}
  </div>;
}

function MachineOutput({ machine, text, elapsedRate }: {
  machine: InjectionKioskMachine; text: KioskCopy; elapsedRate?: number;
}) {
  const row = machine.row;
  const progress = progressOf(machine);
  if (!row) return null;
  if (progress === null) {
    return row.shotCount > 0 ? <span className="injection-kiosk__quantity">{text.shots} {quantity.format(row.shotCount)}</span> : null;
  }
  const gap = typeof elapsedRate === "number" && Number.isFinite(elapsedRate) ? progress - elapsedRate : null;
  return (
    <div className="injection-kiosk__output">
      <div className="injection-kiosk__progress" aria-label={`${text.progress} ${progressText(progress)}`}>
        <span className="injection-kiosk__track" aria-hidden="true">
          <i style={{ width: `${Math.min(100, Math.max(0, progress))}%` }} />
        </span>
        <strong>{progressText(progress)}</strong>
      </div>
      <div className="injection-kiosk__quantity-line">
        <span className="injection-kiosk__quantity" title={text.quantity}>{quantity.format(row.estimatedQty)} / {quantity.format(row.plannedQty)}</span>
        {gap !== null ? <span className="injection-kiosk__pace" title={text.gap} data-negative={gap < 0}>{percentageGap(gap)}</span> : null}
      </div>
    </div>
  );
}

function GroupTitle({ group, count, text }: { group: Group; count: number; text: KioskCopy }) {
  return <h2 className="injection-kiosk__band">{text.groups[group]} <span>· {count}{text.unit}</span></h2>;
}

function RunningCard({ machine, reason, text, display }: {
  machine: InjectionKioskMachine; reason: Reason; text: KioskCopy; display: MachineDisplay;
}) {
  const cycle = machine.currentCycleTimeSec;
  return (
    <li className="injection-kiosk__running-card" data-machine={machine.machineNumber} data-reason={reason}>
      <MachineName machine={machine} text={text} />
      <ProductIdentity machine={machine} text={text} />
      <div className="injection-kiosk__cycle">
        <span>C/T</span>
        <strong>{cycle !== null && Number.isFinite(cycle) && cycle > 0 ? `${cycle.toFixed(1)}${text.seconds}` : "—"}</strong>
      </div>
      <MachineOutput machine={machine} text={text} elapsedRate={display.elapsedRate} />
      <MachineSignals machine={machine} display={display} />
    </li>
  );
}

function StateRows({ group, machines, text, display }: {
  group: RowGroup; machines: InjectionKioskMachine[]; text: KioskCopy; display: MachineDisplay;
}) {
  return (
    <section className="injection-kiosk__group injection-kiosk__group--rows" data-group={group}>
      <GroupTitle group={group} count={machines.length} text={text} />
      <ul className="injection-kiosk__rows" data-columns={machines.length > 9 ? "3" : machines.length > 3 ? "2" : "1"}>
        {machines.map((machine) => {
          const reason = getKioskMachineState(machine).reason;
          return (
            <li className="injection-kiosk__state-row" key={machine.machineNumber} data-machine={machine.machineNumber}>
              <div className="injection-kiosk__state-id">
                <MachineName machine={machine} text={text} />
                <span className="injection-kiosk__reason">{text.reasons[reason]}</span>
              </div>
              <div className="injection-kiosk__state-data">
                <ProductIdentity machine={machine} text={text} />
                <MachineOutput machine={machine} text={text} elapsedRate={display.elapsedRate} />
              </div>
              <MachineSignals machine={machine} display={display} />
            </li>
          );
        })}
      </ul>
    </section>
  );
}

function ProductionTotals({ summary, elapsedRate, text }: {
  summary: RealtimeProgressSummary; elapsedRate?: number; text: KioskCopy;
}) {
  return <dl className="injection-kiosk__totals">
    <div><dt>{text.actual}</dt><dd>{quantity.format(summary.estimatedQty)}</dd></div>
    <div><dt>{text.planned}</dt><dd>{quantity.format(summary.plannedQty)}</dd></div>
    <div><dt>{text.progress}</dt><dd>{progressText(summary.plannedQty > 0 ? summary.progressRate : null)}</dd></div>
    {typeof elapsedRate === "number" && Number.isFinite(elapsedRate) ? <>
      <div><dt>{text.elapsed}</dt><dd>{progressText(elapsedRate)}</dd></div>
      <div><dt>{text.gap}</dt><dd>{summary.plannedQty > 0 ? percentageGap(summary.progressRate - elapsedRate) : "—"}</dd></div>
    </> : null}
  </dl>;
}

function AttentionLane({ machines, time, text }: { machines: InjectionKioskMachine[]; time: string; text: KioskCopy }) {
  return (
    <aside className="injection-kiosk__attention" aria-label={text.attention}>
      <div className="injection-kiosk__attention-panel">
        <header className="injection-kiosk__attention-header">
          <h2>{text.attention} <strong>{machines.length}{text.unit}</strong></h2>
          <span aria-label={`${text.sourceTime} ${time}`}>{time}</span>
        </header>
        {machines.length > 0 ? (
          <ul className="injection-kiosk__attention-list" data-dense={machines.length > 8}>
            {machines.map((machine) => {
              const { group, reason } = getKioskMachineState(machine);
              const detail = reason === "warning" ? progressText(progressOf(machine)) : machines.length <= 8 ? text.fieldCheck : null;
              return (
                <li key={machine.machineNumber} data-group={group} data-reason={reason}>
                  <strong className="injection-kiosk__machine-number">{machine.machineNumber}{text.machine}</strong>
                  <span className="injection-kiosk__attention-reason">{text.reasons[reason]}</span>
                  {detail ? <span className="injection-kiosk__attention-detail">{detail}</span> : null}
                </li>
              );
            })}
          </ul>
        ) : <p className="injection-kiosk__empty">{text.noAttention}</p>}
      </div>
    </aside>
  );
}

export function InjectionKioskBoard({
  machines, businessDate, latestMesTime, refreshedAt, language, isLoading, error,
  header, renderInspection, renderTimeline, elapsedRate, summary,
}: Props) {
  const display = { renderInspection, renderTimeline, elapsedRate };
  const text = copy[language];
  const groups = useMemo(() => groupKioskMachines(machines), [machines]);
  const attention = useMemo(
    () => machines.filter((machine) => getKioskMachineState(machine).attention),
    [machines],
  );
  const visibleCounts: Group[] = [
    ...primaryGroups,
    ...(["completed", "unknown"] as const).filter((group) => groups[group].length > 0),
  ];
  const sourceTime = displayTime(latestMesTime);
  const populatedGroups = Object.values(groups).filter((group) => group.length > 0).length;

  return (
    <main className="injection-kiosk" lang={language === "zh" ? "zh-CN" : "ko"} aria-busy={isLoading}>
      {header ? <div className="injection-kiosk__header-host">{header}</div> : (
        <header className="injection-kiosk__topbar">
          <div className="injection-kiosk__title">
            <img src="/logo-transparent.png" alt="" />
            <h1>{text.title}</h1>
          </div>
          <div className="injection-kiosk__clock">
            <time dateTime={businessDate} aria-label={`${text.businessDate} ${businessDate}`}>{businessDate}</time>
            <span aria-label={`${text.sourceTime} ${sourceTime}`}>{sourceTime}</span>
            <span aria-label={`${text.refreshTime} ${displayTime(refreshedAt)}`}>{displayTime(refreshedAt)}</span>
            <span className="injection-kiosk__auto-update">{text.autoUpdate}</span>
          </div>
        </header>
      )}
      <div className="injection-kiosk__status-strip">
        <ul className="injection-kiosk__counts" data-count={visibleCounts.length}>
          {visibleCounts.map((group) => (
            <li key={group} data-group={group}>
              <span>{text.groups[group]}</span>
              <strong>{groups[group].length}{text.unit}</strong>
            </li>
          ))}
        </ul>
        {summary ? <ProductionTotals summary={summary} elapsedRate={elapsedRate} text={text} /> : null}
      </div>

      {error ? <p className="injection-kiosk__notice" role="alert">{text.error}</p>
        : isLoading ? <p className="injection-kiosk__notice" role="status">{text.loading}</p> : null}

      <div className="injection-kiosk__body">
        <div
          className="injection-kiosk__floor"
          data-rich={Boolean(renderInspection || renderTimeline)}
          data-dense={groups.running.length > 10 || populatedGroups > 4}
          data-running-only={groups.running.length === machines.length && machines.length > 0}
        >
          {groups.running.length > 0 ? (
            <section className="injection-kiosk__group injection-kiosk__group--running" data-group="running">
              <GroupTitle group="running" count={groups.running.length} text={text} />
              <ul className="injection-kiosk__running-grid" style={{ "--kiosk-running-columns": Math.min(groups.running.length, groups.running.length > 10 ? 6 : 5) } as CSSProperties}>
                {groups.running.map((machine) => (
                  <RunningCard key={machine.machineNumber} machine={machine} reason={getKioskMachineState(machine).reason} text={text} display={display} />
                ))}
              </ul>
            </section>
          ) : null}
          {(["preparing", "stopped"] as const).map((group) => groups[group].length > 0 && (
            <StateRows key={group} group={group} machines={groups[group]} text={text} display={display} />
          ))}
          {groups.completed.length > 0 || groups.unknown.length > 0 ? (
            <div className="injection-kiosk__secondary" data-paired={groups.completed.length > 0 && groups.unknown.length > 0}>
              {(["completed", "unknown"] as const).map((group) => groups[group].length > 0 && (
                <StateRows key={group} group={group} machines={groups[group]} text={text} display={display} />
              ))}
            </div>
          ) : null}
          {groups.no_plan.length > 0 ? (
            <section className="injection-kiosk__group injection-kiosk__group--no-plan" data-group="no_plan">
              <GroupTitle group="no_plan" count={groups.no_plan.length} text={text} />
              <ul>
                {groups.no_plan.map((machine) => (
                  <li key={machine.machineNumber} data-machine={machine.machineNumber}>
                    <MachineName machine={machine} text={text} />
                    <MachineOutput machine={machine} text={text} />
                    <MachineSignals machine={machine} display={display} />
                  </li>
                ))}
              </ul>
            </section>
          ) : null}
          {machines.length === 0 && !isLoading ? <p className="injection-kiosk__empty">{text.empty}</p> : null}
        </div>
        <AttentionLane machines={attention} time={sourceTime} text={text} />
      </div>
    </main>
  );
}
