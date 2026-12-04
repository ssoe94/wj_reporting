export type InjectionTranslate = (ko: string, zh: string) => string;

export function overviewNumber(value: number | null | undefined, lang: string, digits = 0) {
  return typeof value === 'number' && Number.isFinite(value)
    ? value.toLocaleString(lang === 'zh' ? 'zh-CN' : 'ko-KR', { maximumFractionDigits: digits }) : '—';
}

export function overviewSigned(value: number | null, lang: string, digits = 1) {
  if (value === null || !Number.isFinite(value)) return '—';
  const rounded = Math.abs(value) < .5 * 10 ** -digits ? 0 : value;
  return `${rounded > 0 ? '+' : ''}${overviewNumber(rounded, lang, digits)}`;
}

export function overviewTime(value: string, lang: string) {
  return Number.isFinite(new Date(value).getTime()) ? new Intl.DateTimeFormat(lang === 'zh' ? 'zh-CN' : 'ko-KR', {
    timeZone: 'Asia/Shanghai', hour: '2-digit', minute: '2-digit', hour12: false,
  }).format(new Date(value)) : '—';
}
