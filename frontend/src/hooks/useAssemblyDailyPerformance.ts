import { useQuery } from '@tanstack/react-query';
import { api } from '../lib/api';
import type { AssemblyDailyPerformance } from '../domains/assembly/record-trend';

export function useAssemblyDailyPerformance(endDate: string | null, days: 14 | 30) {
  return useQuery<AssemblyDailyPerformance>({
    queryKey: ['assembly-daily-performance', endDate, days],
    enabled: Boolean(endDate),
    queryFn: async ({ signal }) => {
      const params = new URLSearchParams({ end_date: endDate!, days: String(days) });
      const { data } = await api.get<AssemblyDailyPerformance>(`/assembly/reports/daily-performance/?${params}`, { signal });
      if (!data || !Array.isArray(data.results) || !data.summary || data.end_date !== endDate || data.days !== days) {
        throw new Error('Unexpected assembly daily performance response');
      }
      return data;
    },
    staleTime: 60_000,
    gcTime: 5 * 60_000,
    // Never paint the previous date or period while a newly selected scope loads.
    placeholderData: undefined,
    refetchOnWindowFocus: false,
  });
}
