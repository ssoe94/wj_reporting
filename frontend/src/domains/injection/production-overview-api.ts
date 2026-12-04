import { useQuery } from '@tanstack/react-query';
import { http } from '@/shared/api/http';
import type { InjectionScope } from './workspace';
import type { InjectionProductionOverview } from './production-overview';
import { overviewQueryPolicy } from './overview-query-policy';

export async function getInjectionProductionOverview(scope: InjectionScope, signal?: AbortSignal) {
  const response = await http.get<InjectionProductionOverview>('/injection/production-overview/', {
    params: { date: scope.date, ...(scope.machineNumber === null ? {} : { machine_no: scope.machineNumber }) },
    signal,
  });
  const data = response.data;
  if (data.scope?.date !== scope.date || data.scope.machine_no !== scope.machineNumber
    || !Array.isArray(data.machines) || !Array.isArray(data.machine_options)) {
    throw new Error('Injection production overview belongs to another scope or has an invalid contract.');
  }
  return data;
}

export function useInjectionProductionOverview(scope: InjectionScope, enabled = true) {
  return useQuery({
    queryKey: ['injection-production-overview', scope.date, scope.machineNumber],
    queryFn: ({ signal }) => getInjectionProductionOverview(scope, signal),
    ...overviewQueryPolicy(enabled),
  });
}
