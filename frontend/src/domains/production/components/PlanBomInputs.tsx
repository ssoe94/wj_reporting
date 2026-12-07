import { useEffect, useRef, useState, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { materialRequirement } from "../plan-workflow-form";
import "./plan-material-options.css";

export type MaterialProvenance = { kind: "wj_confirmation" | "mes_work_order" | "bom" | "search";
  date?: string; actor_name?: string; work_order_code?: string; same_machine?: boolean; bom_rank?: number };

export function materialSourceLabel(source: MaterialProvenance | undefined, ko: boolean): string {
  if (!source) return "";
  if (source.kind === "bom") return source.bom_rank ? `BOM ${source.bom_rank}${ko ? "순위" : "顺位"}` : (ko ? "BOM 지정" : "BOM指定");
  if (source.kind === "search") return ko ? "BOM 외 원료" : "BOM外原料";
  if (source.kind === "mes_work_order") return `MES 工单 ${source.work_order_code || "—"}`;
  return [ko ? "지난 확인" : "上次确认", source.date?.slice(0, 10).slice(5).replace("-", "/"),
    source.actor_name, source.same_machine ? (ko ? "같은 설비" : "同设备") : ""].filter(Boolean).join(" · ");
}

export type PlanBomSourceInput = {
  source_row_id: string; seq: string | number; material_id: string; material_code: string; material_name: string;
  material_version: string; unit_id: string; unit_name: string; numerator: string; denominator: string;
  category_code: string; category_name: string; replaceable: boolean;
};
export type PlanBomSource = {
  id: string; version: string; material_id: string; part_no: string; hash: string; inputs: readonly PlanBomSourceInput[];
  setup: { bom_version: string; process_code: string; process_num: string; route_code: string;
    output_unit_id: string; output_unit_name: string; output_version: string };
};
export type PlanMaterialOption = PlanBomSourceInput & {
  source?: MaterialProvenance; sources?: MaterialProvenance[]; recommended?: boolean; search_token?: string;
};
export type PlanBomInputSelection = { source_row_id: string; material_code: string; numerator?: string;
  external_reason?: string; search_token?: string };
export type PlanBomInputsProps = {
  source: PlanBomSource | null; options?: readonly PlanMaterialOption[];
  quantity: string; value: readonly PlanBomInputSelection[]; onChange: (value: PlanBomInputSelection[]) => void;
  onSearch?: (code: string) => Promise<PlanMaterialOption[]>;
  onOptionsChange?: (options: PlanMaterialOption[]) => void;
  disabled?: boolean; ko: boolean;
  renderAdvanced?: (content: ReactNode) => ReactNode;
};
const isRaw = (row: PlanBomSourceInput) => row.category_code === "CAT-011" && row.replaceable === true;
const selectedKey = (row: Pick<PlanBomInputSelection, "source_row_id" | "material_code">) => `${row.source_row_id}\u0000${row.material_code}`;

/** Only server-provided candidates and this BOM's raw slot; never the inventory catalog. */
export function planMaterialOptions(source: PlanBomSource, candidates: readonly PlanMaterialOption[] = []): PlanMaterialOption[] {
  const raws = source.inputs.filter(isRaw);
  if (!raws.length) return [];
  const all = candidates.length ? candidates : raws.map((row, index) => ({ ...row,
    source: { kind: "bom" as const, bom_rank: index + 1 }, recommended: index === 0 }));
  const unique = new Map<string, PlanMaterialOption>();
  for (const row of all) {
    if (!isRaw(row) || !row.material_id || !row.material_code || !raws.some(raw => raw.source_row_id === row.source_row_id
      && raw.unit_id === row.unit_id && raw.denominator === row.denominator)) continue;
    if (!unique.has(row.material_id)) unique.set(row.material_id, row);
  }
  return [...unique.values()];
}

export function initialPlanBomInputs(source: PlanBomSource, options: readonly PlanMaterialOption[] = []): PlanBomInputSelection[] {
  const candidates = planMaterialOptions(source, options);
  const selected = candidates.find(row => row.recommended && !row.search_token) || candidates.find(row => !row.search_token);
  return [...(selected ? [{ source_row_id: selected.source_row_id, material_code: selected.material_code,
    ...(source.inputs.find(row => row.source_row_id === selected.source_row_id)?.numerator !== selected.numerator
      ? { numerator: selected.numerator } : {}) }] : []),
    ...source.inputs.filter(row => !isRaw(row)).map(({ source_row_id, material_code }) => ({ source_row_id, material_code }))];
}
export function canEditPlanBomRatio(row: PlanBomSourceInput): boolean {
  return isRaw(row) && /^1(?:\.0+)?$/.test(row.denominator);
}
export function selectedPlanBomNumerator(row: PlanBomSourceInput, value: readonly PlanBomInputSelection[]): string {
  return value.find(input => selectedKey(input) === selectedKey(row))?.numerator ?? row.numerator;
}
function validNumerator(value: string): boolean {
  return /^(?:0|[1-9][0-9]*)(?:\.[0-9]{1,10})?$/.test(value) && materialRequirement("1", value, "1") !== null;
}
function exactFixedRows(source: PlanBomSource, value: readonly PlanBomInputSelection[]): boolean {
  const fixed = source.inputs.filter(row => !isRaw(row));
  return fixed.every(row => {
    const matches = value.filter(input => input.source_row_id === row.source_row_id);
    return matches.length === 1 && matches[0].material_code === row.material_code
      && matches[0].numerator === undefined && !matches[0].search_token && !matches[0].external_reason;
  });
}
/** Controlled values, exact fixed rows, and the bounded raw selection gate confirmation. */
export function isPlanBomSelectionValid(source: PlanBomSource | null, options: readonly PlanMaterialOption[],
  value: readonly PlanBomInputSelection[]): boolean {
  if (!source?.inputs.length || new Set(source.inputs.map(row => row.source_row_id)).size !== source.inputs.length
    || source.inputs.some(row => !row.source_row_id) || !exactFixedRows(source, value)) return false;
  const fixedIds = new Set(source.inputs.filter(row => !isRaw(row)).map(row => row.source_row_id));
  const raws = value.filter(row => !fixedIds.has(row.source_row_id));
  if (source.inputs.some(isRaw) ? raws.length < 1 || raws.length > 3 : raws.length !== 0) return false;
  if (new Set(raws.map(row => row.material_code)).size !== raws.length) return false;
  const available = planMaterialOptions(source, options);
  const materialIds = new Set<string>();
  return raws.every(selected => {
    const candidate = available.find(row => selectedKey(row) === selectedKey(selected));
    if (!candidate || materialIds.has(candidate.material_id)) return false;
    materialIds.add(candidate.material_id);
    if (candidate.search_token && (selected.search_token !== candidate.search_token || !selected.external_reason?.trim())) return false;
    if (!candidate.search_token && (selected.search_token || selected.external_reason)) return false;
    return selected.numerator === undefined || (canEditPlanBomRatio(candidate) && validNumerator(selected.numerator));
  });
}
export function arePlanBomRequirementsValid(source: PlanBomSource | null, options: readonly PlanMaterialOption[],
  value: readonly PlanBomInputSelection[], quantity: string): boolean {
  if (!source || !isPlanBomSelectionValid(source, options, value)) return false;
  const rows = [...planMaterialOptions(source, options), ...source.inputs.filter(row => !isRaw(row))];
  return value.every(selected => {
    const row = rows.find(candidate => selectedKey(candidate) === selectedKey(selected));
    return row && materialRequirement(quantity, selected.numerator ?? row.numerator, row.denominator) !== null;
  });
}
export function choosePlanMaterial(source: PlanBomSource, options: readonly PlanMaterialOption[], value: readonly PlanBomInputSelection[],
  code: string, blend: boolean): PlanBomInputSelection[] {
  if (!exactFixedRows(source, value)) return [...value];
  const candidates = planMaterialOptions(source, options), candidate = candidates.find(row => row.material_code === code);
  if (!candidate) return [...value];
  const fixed = value.filter(row => source.inputs.some(input => !isRaw(input) && input.source_row_id === row.source_row_id));
  const raw = value.filter(row => !fixed.includes(row));
  const existing = raw.find(row => row.material_code === code);
  if (blend && existing) return [...raw.filter(row => row !== existing), ...fixed];
  if (blend && raw.length >= 3) return [...value];
  const next = existing || { source_row_id: candidate.source_row_id, material_code: candidate.material_code,
    ...(source.inputs.find(row => row.source_row_id === candidate.source_row_id)?.numerator !== candidate.numerator
      ? { numerator: candidate.numerator } : {}), ...(candidate.search_token ? { search_token: candidate.search_token, external_reason: "" } : {}) };
  return [...(blend ? raw : []), next, ...fixed];
}
function materialLabel(row: { material_code: string; material_name: string }): string {
  return !row.material_name || row.material_name === row.material_code ? row.material_code : `${row.material_code} · ${row.material_name}`;
}
function MaterialSearch({ onSearch, onResults, disabled, ko }: { onSearch: (code: string) => Promise<PlanMaterialOption[]>;
  onResults: (options: PlanMaterialOption[]) => void; disabled?: boolean; ko: boolean }) {
  const [code, setCode] = useState(""), [busy, setBusy] = useState(false), [status, setStatus] = useState("");
  const generation = useRef(0);
  useEffect(() => () => { generation.current += 1; }, []);
  async function search() {
    if (disabled || busy || code.trim().length < 2) return;
    const active = ++generation.current;
    setBusy(true); setStatus("");
    try {
      const options = await onSearch(code.trim());
      if (active !== generation.current) return;
      onResults(options);
      setStatus(options.length ? (ko ? `${options.length}개 원료 · 선택 후 BOM 외 원료 사유를 입력하세요.` : `${options.length}种原料 · 选用后需填写BOM外原料原因。`)
        : (ko ? "같은 단위의 원료 검색 결과가 없습니다." : "没有相同单位的原料结果。"));
    } catch { if (active === generation.current) setStatus(ko ? "원료 검색 실패 · 다시 조회하세요." : "原料查询失败，请重试。"); }
    finally { if (active === generation.current) setBusy(false); }
  }
  return <details className="plan-material-options__search"><summary>{ko ? "목록에 없는 원료 검색" : "搜索列表外原料"}</summary>
    <div><input aria-label={ko ? "원료 코드 검색 (2자 이상)" : "搜索原料编码（至少2字）"} value={code} disabled={disabled || busy}
      maxLength={100} placeholder={ko ? "원료 코드 2자 이상" : "原料编码至少2字"} onChange={event => setCode(event.target.value)}
      onKeyDown={event => { if (event.key === "Enter") { event.preventDefault(); void search(); } }} />
      <Button type="button" variant="secondary" size="sm" disabled={disabled || busy || code.trim().length < 2} onClick={() => void search()}>
        {busy ? (ko ? "조회 중…" : "查询中…") : (ko ? "검색" : "搜索")}</Button></div>
    <p role="status">{status || (ko ? "같은 단위의 원료만 최대 20개 조회합니다." : "仅查询相同单位的原料，最多20种。")}</p>
  </details>;
}

export function PlanBomInputs(props: PlanBomInputsProps) {
  const { source, options = [], value, disabled = false, ko } = props;
  if (!source?.inputs.length) return <p className="plan-workflow__blocked" role="alert">
    {ko ? "원료 미조회 · 원료 불러오기로 BOM 지정 원료를 확인하세요." : "原料未查询 · 请读取BOM指定原料。"}</p>;
  const candidates = planMaterialOptions(source, options), fixed = source.inputs.filter(row => !isRaw(row));
  const rawSelected = value.filter(row => !fixed.some(fixedRow => fixedRow.source_row_id === row.source_row_id));
  const editable = !disabled && exactFixedRows(source, value);
  const update = (selection: PlanBomInputSelection, field: "numerator" | "external_reason", text: string) => {
    if (!editable) return;
    props.onChange(value.map(row => selectedKey(row) === selectedKey(selection) ? { ...row, [field]: text } : { ...row }));
  };
  const advanced = <>
    {candidates.length > 1 && <details className="plan-material-options__blend" open={rawSelected.length > 1 || undefined}>
      <summary>{ko ? `배합 원료 추가·조정 (${rawSelected.length}/3)` : `添加／调整混配原料（${rawSelected.length}/3）`}</summary>
      {candidates.map(row => <label key={row.material_id}><input type="checkbox" checked={rawSelected.some(input => selectedKey(row) === selectedKey(input))}
        disabled={!editable || (rawSelected.length >= 3 && !rawSelected.some(input => selectedKey(row) === selectedKey(input)))}
        onChange={() => { if (editable) props.onChange(choosePlanMaterial(source, options, value, row.material_code, true)); }} />
        <span title={materialLabel(row)}>{materialLabel(row)}</span></label>)}
    </details>}
    {props.onSearch && props.onOptionsChange && candidates.length > 0 && <MaterialSearch key={source.hash} onSearch={props.onSearch} disabled={disabled} ko={ko}
      onResults={results => props.onOptionsChange?.(planMaterialOptions(source, [
        ...candidates.filter(row => !row.search_token || !results.some(result => result.material_id === row.material_id)), ...results]))} />}
    {!!fixed.length && <details className="plan-material-options__fixed"><summary>{ko ? `고정 자재 ${fixed.length}종 · BOM 그대로` : `固定物料${fixed.length}种 · 保持BOM`}</summary>
      {fixed.map(row => <div key={row.source_row_id} data-source-row-id={row.source_row_id}><span title={materialLabel(row)}>{materialLabel(row)}</span>
        <span>{row.numerator} {row.unit_name} / {row.denominator} {source.setup.output_unit_name}</span>
        <b>{ko ? "필요량 " : "需求量 "}{materialRequirement(props.quantity, row.numerator, row.denominator) ?? (ko ? "확인 필요" : "待核对")} {row.unit_name}</b></div>)}
    </details>}
  </>;
  return <div className="plan-material-options">
    {!isPlanBomSelectionValid(source, options, value) && <p className="plan-workflow__blocked" role="alert">
      {ko ? "원료 1–3종, 배합, BOM 외 원료 사유와 고정 자재를 확인하세요." : "请核对1–3种原料、配比、BOM外原因和固定物料。"}</p>}
    <div className="plan-material-options__choices" role="radiogroup" aria-label={ko ? "사용 원료" : "使用原料"}>
      {candidates.map(row => {
        const selected = value.find(input => selectedKey(input) === selectedKey(row));
        const required = materialRequirement(props.quantity, selected?.numerator ?? row.numerator, row.denominator);
        const provenance = row.sources?.length ? row.sources : row.source ? [row.source] : [];
        return <label className={`plan-material-options__choice${selected ? " is-selected" : ""}`} key={row.material_id} data-source-row-id={row.source_row_id}>
          <input type="radio" name={`raw-${source.hash}`} value={row.material_code} checked={rawSelected.length === 1 && !!selected} disabled={!editable}
            aria-label={materialLabel(row)} onChange={() => { if (editable) props.onChange(choosePlanMaterial(source, options, value, row.material_code, false)); }} />
          <span className="plan-material-options__name"><strong title={materialLabel(row)}>{materialLabel(row)}</strong>
            <small title={provenance.map(item => materialSourceLabel(item, ko)).join(" · ")}>
              {row.recommended && <b>{ko ? "추천 · " : "推荐 · "}</b>}{provenance.map(item => materialSourceLabel(item, ko)).join(" · ")}</small></span>
          <span className="plan-material-options__amount"><small>{selected?.numerator ?? row.numerator}/{row.denominator}{source.setup.output_unit_name}</small>
            <b>{required === null ? (ko ? "확인 필요" : "待核对") : required} {row.unit_name}</b></span>
        </label>;
      })}
    </div>
    {rawSelected.map(selected => {
      const row = candidates.find(candidate => selectedKey(candidate) === selectedKey(selected));
      if (!row) return <p key={selectedKey(selected)} role="alert" className="plan-workflow__blocked">{ko ? "선택값 확인 필요" : "需核对所选值"}: {selected.material_code}</p>;
      const numerator = selected.numerator ?? row.numerator;
      return <div className="plan-material-options__ratio" key={selectedKey(selected)}>
        {canEditPlanBomRatio(row) && <label><span title={row.material_code}>{row.material_code} · {ko ? "개당 배합" : "每件配比"}</span>
          <input aria-label={`${ko ? "개당 원료 배합" : "每件原料配比"} ${row.material_code}`} inputMode="decimal" value={numerator}
            aria-invalid={!validNumerator(numerator)} disabled={!editable} onChange={event => update(selected, "numerator", event.target.value)} />
          <small>{row.unit_name} / 1 {source.setup.output_unit_name}</small></label>}
        {row.search_token && <label className="plan-material-options__external"><span>{ko ? "BOM 외 원료 사유 (필수)" : "BOM外原料原因（必填）"}</span>
          <input value={selected.external_reason || ""} maxLength={500} disabled={!editable} aria-invalid={!selected.external_reason?.trim()}
            aria-label={`${ko ? "BOM 외 원료 사유" : "BOM外原料原因"} ${row.material_code}`} onChange={event => update(selected, "external_reason", event.target.value)} /></label>}
      </div>;
    })}
    {props.renderAdvanced ? props.renderAdvanced(advanced) : advanced}
  </div>;
}
