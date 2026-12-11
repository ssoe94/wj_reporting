import { useMemo } from "react";
import type { AppLanguage } from "@/shared/i18n/language";
import type { BoardTone } from "../board-machine-status";
import { getKioskMachineState, groupKioskMachines } from "../board-kiosk-state";
import type { RealtimeProgressRow } from "../realtime-progress";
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
};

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
    fieldCheck: "현장 확인",
    loading: "사출 현황을 불러오는 중입니다.",
    error: "사출 현황을 갱신하지 못했습니다.",
    groups: {
      running: "생산 중", preparing: "생산준비", stopped: "정지 중",
      completed: "생산 완료", no_plan: "계획 없음", unknown: "상태 미확인",
    },
    reasons: {
      running: "정상 가동", warning: "진도 확인", unplanned: "계획 외 가동", overproducing: "계획 수량 초과",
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
    fieldCheck: "现场确认",
    loading: "正在读取注塑看板。",
    error: "注塑看板刷新失败。",
    groups: {
      running: "生产中", preparing: "生产准备", stopped: "停机中",
      completed: "生产完成", no_plan: "无计划", unknown: "状态待确认",
    },
    reasons: {
      running: "正常运行", warning: "确认进度", unplanned: "计划外运行", overproducing: "超出计划数量",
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

function productOf(machine: InjectionKioskMachine, text: KioskCopy) {
  const model = machine.activeModel.trim();
  const family = machine.activeFamily.trim();
  if (model && model !== "-") {
    return family && !model.toUpperCase().endsWith(family.toUpperCase()) ? `${model} · ${family}` : model;
  }
  return machine.row && machine.activePart && machine.activePart !== "-" ? machine.activePart : text.missingProduct;
}

function GroupTitle({ group, count, text }: { group: Group; count: number; text: KioskCopy }) {
  return <h2 className="injection-kiosk__band">{text.groups[group]} <span>· {count}{text.unit}</span></h2>;
}

function RunningCard({ machine, reason, text }: { machine: InjectionKioskMachine; reason: Reason; text: KioskCopy }) {
  const progress = progressOf(machine);
  const product = productOf(machine, text);
  const cycle = machine.currentCycleTimeSec;
  return (
    <li className="injection-kiosk__running-card" data-machine={machine.machineNumber} data-reason={reason}>
      <strong className="injection-kiosk__machine-number">{machine.machineNumber}{text.machine}</strong>
      <span className="injection-kiosk__product" title={product}>{product}</span>
      <div className="injection-kiosk__cycle">
        <span>C/T</span>
        <strong>{cycle !== null && Number.isFinite(cycle) && cycle > 0 ? `${cycle.toFixed(1)}${text.seconds}` : "—"}</strong>
      </div>
      <div className="injection-kiosk__progress" aria-label={`${text.progress} ${progressText(progress)}`}>
        <span className="injection-kiosk__track" aria-hidden="true">
          <i style={{ width: `${Math.min(100, Math.max(0, progress ?? 0))}%` }} />
        </span>
        <strong>{progressText(progress)}</strong>
      </div>
    </li>
  );
}

function StateRows({ group, machines, text }: {
  group: RowGroup; machines: InjectionKioskMachine[]; text: KioskCopy;
}) {
  return (
    <section className="injection-kiosk__group injection-kiosk__group--rows" data-group={group}>
      <GroupTitle group={group} count={machines.length} text={text} />
      <ul className="injection-kiosk__rows" data-columns={machines.length > 9 ? "3" : machines.length > 3 ? "2" : "1"}>
        {machines.map((machine) => {
          const reason = getKioskMachineState(machine).reason;
          const product = productOf(machine, text);
          return (
            <li className="injection-kiosk__state-row" key={machine.machineNumber} data-machine={machine.machineNumber}>
              <strong className="injection-kiosk__machine-number">{machine.machineNumber}{text.machine}</strong>
              <span className="injection-kiosk__product" title={product}>{product}</span>
              <span className="injection-kiosk__reason">{text.reasons[reason]}</span>
            </li>
          );
        })}
      </ul>
    </section>
  );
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
}: Props) {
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
      <header className="injection-kiosk__topbar" data-count={visibleCounts.length}>
        <div className="injection-kiosk__title">
          <img src="/logo-transparent.png" alt="" />
          <h1>{text.title}</h1>
        </div>
        <div className="injection-kiosk__clock">
          <time dateTime={businessDate} aria-label={`${text.businessDate} ${businessDate}`}>{businessDate}</time>
          <span aria-label={`${text.sourceTime} ${sourceTime}`}>{sourceTime}</span>
          <span className="injection-kiosk__auto-update" title={`${text.refreshTime} ${displayTime(refreshedAt)}`}>{text.autoUpdate}</span>
        </div>
        <ul className="injection-kiosk__counts" data-count={visibleCounts.length}>
          {visibleCounts.map((group) => (
            <li key={group} data-group={group}>
              <span>{text.groups[group]}</span>
              <strong>{groups[group].length}{text.unit}</strong>
            </li>
          ))}
        </ul>
      </header>

      {error ? <p className="injection-kiosk__notice" role="alert">{text.error}</p>
        : isLoading ? <p className="injection-kiosk__notice" role="status">{text.loading}</p> : null}

      <div className="injection-kiosk__body">
        <div
          className="injection-kiosk__floor"
          data-dense={groups.running.length > 10 || populatedGroups > 4}
          data-running-only={groups.running.length === machines.length && machines.length > 0}
        >
          {groups.running.length > 0 ? (
            <section className="injection-kiosk__group injection-kiosk__group--running" data-group="running">
              <GroupTitle group="running" count={groups.running.length} text={text} />
              <ul className="injection-kiosk__running-grid">
                {groups.running.map((machine) => (
                  <RunningCard key={machine.machineNumber} machine={machine} reason={getKioskMachineState(machine).reason} text={text} />
                ))}
              </ul>
            </section>
          ) : null}
          {(["preparing", "stopped"] as const).map((group) => groups[group].length > 0 && (
            <StateRows key={group} group={group} machines={groups[group]} text={text} />
          ))}
          {groups.completed.length > 0 || groups.unknown.length > 0 ? (
            <div className="injection-kiosk__secondary" data-paired={groups.completed.length > 0 && groups.unknown.length > 0}>
              {(["completed", "unknown"] as const).map((group) => groups[group].length > 0 && (
                <StateRows key={group} group={group} machines={groups[group]} text={text} />
              ))}
            </div>
          ) : null}
          {groups.no_plan.length > 0 ? (
            <section className="injection-kiosk__group injection-kiosk__group--no-plan" data-group="no_plan">
              <GroupTitle group="no_plan" count={groups.no_plan.length} text={text} />
              <ul>
                {groups.no_plan.map((machine) => (
                  <li className="injection-kiosk__machine-number" key={machine.machineNumber} data-machine={machine.machineNumber}>{machine.machineNumber}{text.machine}</li>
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
