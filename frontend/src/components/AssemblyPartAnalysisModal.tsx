import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { api } from '@/lib/api';
import { useLang } from '@/i18n';
import { assemblyAnalysisRequest, fetchAssemblyAnalysis, type AssemblyAnalysisLimit } from '@/domains/assembly/part-analysis';
import AssemblyPartAnalysisView from './AssemblyPartAnalysisView';

interface Props {
  partNo: string | null;
  onClose: () => void;
}

function PartAnalysisQuery({ partNo, onClose }: Props & { partNo: string }) {
  const { lang } = useLang();
  const [includeSimilar, setIncludeSimilar] = useState(false);
  const [limit, setLimit] = useState<AssemblyAnalysisLimit>(100);
  const selection = { partNo, includeSimilar, limit };
  const request = assemblyAnalysisRequest(selection);
  const query = useQuery({
    queryKey: request.queryKey,
    queryFn: ({ signal }) => fetchAssemblyAnalysis(selection, signal, (url, options) => api.get<unknown>(url, options)),
    placeholderData: undefined,
    staleTime: 30_000,
    gcTime: 5 * 60_000,
    refetchOnWindowFocus: false,
    retry: 1,
  });

  return <AssemblyPartAnalysisView
    partNo={request.params.part_no}
    lang={lang}
    includeSimilar={includeSimilar}
    limit={limit}
    onIncludeSimilarChange={setIncludeSimilar}
    onLimitChange={setLimit}
    data={query.isError ? undefined : query.data}
    status={query.isFetching && !query.data ? 'loading' : query.isError ? 'error' : query.data ? 'ready' : 'loading'}
    onRetry={() => { void query.refetch(); }}
    onClose={onClose}
  />;
}

export default function AssemblyPartAnalysisModal({ partNo, onClose }: Props) {
  return partNo ? <PartAnalysisQuery key={partNo} partNo={partNo} onClose={onClose} /> : null;
}
