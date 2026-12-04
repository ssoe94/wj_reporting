export interface ParsedMachineName {
  machineNo: number | null;
  tonnage: number | null;
  label: string;
}

/** Same installed equipment catalog as production.ai_retrievers.MACHINE_TONNAGE. */
export const INJECTION_MACHINE_OPTIONS = [850, 850, 1300, 1400, 1400, 2500, 1800, 850, 850, 650, 550, 550, 450, 850, 650, 1050, 1200]
  .map((tonnage, index) => ({ machine_no: index + 1, machine_name: `${tonnage}T-${index + 1}` }));

/** Production plans own machine_name; unknown names remain source faithful. */
export function parseMachineName(raw: string, lang = 'ko'): ParsedMachineName {
  const match = /^\s*(\d+)\s*T\s*-\s*(\d+)\s*$/i.exec(raw);
  const tonnage = Number(match?.[1]);
  const machineNo = Number(match?.[2]);
  if (!match || !Number.isSafeInteger(tonnage) || tonnage <= 0 || !Number.isSafeInteger(machineNo) || machineNo <= 0) {
    return { machineNo: null, tonnage: null, label: raw };
  }
  return { machineNo, tonnage, label: `${machineNo}${lang === 'zh' ? '号机' : '호기'} - ${tonnage}T` };
}

export function compareMachineNames(left: string, right: string): number {
  const a = parseMachineName(left).machineNo;
  const b = parseMachineName(right).machineNo;
  return a === null ? (b === null ? 0 : 1) : b === null ? -1 : a - b;
}
