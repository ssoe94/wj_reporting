import { useQuery } from '@tanstack/react-query';
import { api } from '../lib/api';
import { assemblySparklinesRequest, fetchAssemblySparklines, type AssemblySparklineAnchor } from '../domains/assembly/record-sparklines';

export function useAssemblyRecordSparklines(anchors: readonly AssemblySparklineAnchor[], enabled = true) {
  const request = anchors.length ? assemblySparklinesRequest(anchors) : null;
  return useQuery({
    queryKey: request?.queryKey ?? ['assembly-record-sparklines', []],
    queryFn: ({ signal }) => fetchAssemblySparklines(anchors, signal, (url, options) => api.get<unknown>(url, options)),
    enabled: enabled && request !== null,
    placeholderData: undefined,
    staleTime: 30_000,
    gcTime: 5 * 60_000,
    refetchOnWindowFocus: false,
    retry: 1,
  });
}
