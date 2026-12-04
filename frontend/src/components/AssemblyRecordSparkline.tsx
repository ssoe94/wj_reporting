import { useMemo } from 'react';
import type { AssemblyRecordSparkline as History } from '../domains/assembly/record-sparklines';
import HistoryDeviationSparkline from './HistoryDeviationSparkline';

interface Props {
  partNo: string;
  history?: History;
  scale: number;
  status: 'loading' | 'error' | 'ready';
  lang: string;
  onOpen: () => void;
  onRetry: () => void;
}

/** Preserve the Assembly API while sharing the same bars, tooltip and keyboard controls. */
export default function AssemblyRecordSparkline({ history, lang, ...props }: Props) {
  const points = useMemo(() => history?.points.map(point => ({
    id: point.id,
    date: point.date,
    contextLabel: point.line_no,
    value: point.uph,
    fields: [{ label: lang === 'zh' ? '人数' : '인원', value: point.workers, digits: 0 }],
  })) ?? [], [history, lang]);
  return <HistoryDeviationSparkline {...props} points={points} lang={lang} />;
}
