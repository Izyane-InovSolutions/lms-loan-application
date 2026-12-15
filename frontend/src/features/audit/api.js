import { useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { api, toQuery } from '@/shared/api/client'

export const keys = {
  actions: ['audit', 'actions'],
  log: (query) => ['audit', 'log', query],
}

// Local midnight / end of day as ISO, so the range matches the dates the person picked.
const startOfDay = (date) => (date ? new Date(`${date}T00:00:00`).toISOString() : '')
const endOfDay = (date) => (date ? new Date(`${date}T23:59:59.999`).toISOString() : '')

/** The query string for the page's filters and, for older entries, the cursor to continue from. */
export const auditQuery = (filters, before) =>
  toQuery({
    action: filters.action,
    q: filters.q,
    actor: filters.actor,
    entity: filters.entity,
    from: startOfDay(filters.from),
    to: endOfDay(filters.to),
    before,
  })

/** One page of the log, newest first; resolves to { entries, nextCursor }. Used directly by the export. */
export const loadAuditPage = (filters, before, signal) => api(`/audit${auditQuery(filters, before)}`, { signal })

/** What was recorded and how often, for the filter counts; resolves to { actions }. Not needed to read the log. */
export function useAuditActions() {
  return useQuery({
    queryKey: keys.actions,
    queryFn: ({ signal }) => api('/audit/actions', { signal }),
    retry: false,
  })
}

/**
 * The log for a set of filters, a page at a time: "older entries" fetches the next page from the cursor.
 * A new set of filters starts from nothing, and nothing is kept once the page closes (gcTime 0).
 */
export function useAuditLog(filters) {
  const query = auditQuery(filters)
  return useInfiniteQuery({
    queryKey: keys.log(query),
    queryFn: ({ pageParam, signal }) => loadAuditPage(filters, pageParam, signal),
    initialPageParam: undefined,
    getNextPageParam: (last) => last.nextCursor || undefined,
    staleTime: 0,
    gcTime: 0,
  })
}
