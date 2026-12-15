import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '@/shared/api/client'

export const keys = {
  all: ['health'],
  health: (showResolved) => ['health', { showResolved }],
}

/** Connections, the daily run and the error log; resolves to { checks, cron, openErrors, errors }. */
export function useHealth(showResolved) {
  return useQuery({
    queryKey: keys.health(showResolved),
    queryFn: ({ signal }) => api(`/admin/health${showResolved ? '?resolved=1' : ''}`, { signal }),
    staleTime: 0,
    placeholderData: keepPreviousData,
  })
}

/** After either action the health page is out of date: both of its views load again. */
function useRefreshHealth() {
  const queryClient = useQueryClient()
  return () => queryClient.invalidateQueries({ queryKey: keys.all })
}

export function useResolveError() {
  const refresh = useRefreshHealth()
  return useMutation({
    mutationFn: (id) => api(`/admin/health/errors/${id}/resolve`, { method: 'POST' }),
    onSuccess: refresh,
  })
}

export function useRunMaintenance() {
  const refresh = useRefreshHealth()
  return useMutation({
    mutationFn: () => api('/admin/health/run-maintenance', { method: 'POST' }),
    onSuccess: refresh,
  })
}
