import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { api, toQuery } from '@/shared/api/client'

export const keys = {
  report: (path) => ['settlements', 'report', path],
}

/**
 * The report's path for its filters. The period is written out: `toQuery` leaves out "all", which
 * here is a period of its own.
 */
export const reportPath = ({ list, purpose, status, page, pageSize, period }) =>
  `/reports/obligations${toQuery({ list, purpose, status, page, pageSize })}&period=${period}`

/** One page of the report for a path from reportPath; used directly by the export, which reads every page. */
export const loadSettlements = (path, signal) => api(path, { signal })

/** The report on settlements: { totals, lists, breakdown, cases?, total, page, pageSize }. The last answer stays up while the next loads. */
export function useSettlementsReport(path) {
  return useQuery({
    queryKey: keys.report(path),
    queryFn: ({ signal }) => loadSettlements(path, signal),
    staleTime: 0,
    placeholderData: keepPreviousData,
  })
}
