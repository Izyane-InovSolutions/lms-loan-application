import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { api } from '@/shared/api/client'
import { DEFAULT_PERIOD } from '@/domain/reportPeriods'

export const keys = {
  report: (period) => ['agents', 'report', period],
  detail: (id, period) => ['agents', 'detail', id, period],
}

/** Every agent's figures for a period; resolves to { agents, totals, scope }. The last figures stay on screen while a new period loads. */
export function useAgentReport(period) {
  return useQuery({
    queryKey: keys.report(period),
    queryFn: ({ signal }) => api(`/reports/agents?period=${period}`, { signal }),
    staleTime: 0,
    placeholderData: keepPreviousData,
  })
}

/** One agent with their figures by period and recent applications. `period` is the one picked on the list. */
export function useAgentDetail(id, period) {
  return useQuery({
    queryKey: keys.detail(id, period),
    queryFn: ({ signal }) => api(`/reports/agents/${id}${period === DEFAULT_PERIOD ? '' : `?period=${encodeURIComponent(period)}`}`, { signal }),
    staleTime: 0,
  })
}
