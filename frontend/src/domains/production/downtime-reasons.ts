import type { AppLanguage } from "@/shared/i18n/language";
import type { InjectionDowntimeReasonCode } from "./api";

export const injectionDowntimeReasonLabels: Record<InjectionDowntimeReasonCode, Record<AppLanguage, string>> = {
  mold_change: { ko: "금형 교체", zh: "换模" },
  core_change: { ko: "코어 교체", zh: "更换镶块" },
  tuning: { ko: "사출 조건 조정", zh: "调机" },
  mechanical_failure: { ko: "설비 고장", zh: "设备故障" },
  mold_issue: { ko: "금형 이상", zh: "模具异常" },
  material_wait: { ko: "원재료 대기", zh: "待料" },
  quality_check: { ko: "품질 확인", zh: "品质确认" },
  planned_stop: { ko: "계획 정지", zh: "计划停机" },
  staffing: { ko: "작업자·교대", zh: "人员·交接" },
  other: { ko: "기타", zh: "其他" },
  not_stop: { ko: "정지 아님", zh: "非停机" },
};
