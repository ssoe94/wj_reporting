/** A cached ongoing result must not keep polling while another tab is active. */
export function overviewRefetchInterval(enabled: boolean, isClosed: boolean | undefined): number | false {
  return enabled && isClosed === false ? 120_000 : false;
}

export function overviewQueryPolicy(enabled: boolean) {
  return {
    enabled,
    staleTime: 60_000,
    retry: 1,
    refetchInterval: (query: { state: { data?: { scope: { is_closed: boolean } } } }) => overviewRefetchInterval(enabled, query.state.data?.scope.is_closed),
    refetchOnWindowFocus: false,
  };
}
