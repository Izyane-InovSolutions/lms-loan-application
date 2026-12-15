import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '@/shared/api/client'
import { useMarkSettingsStale } from '@/features/settings'

// The branch list itself is a group of the /settings payload that Settings loads and saves; what is
// queried here are the figures. They are always read again when a page opens (staleTime 0), because
// the branch list can change on the Settings tab.
export const keys = {
  report: (period) => ['branches', 'report', period],
  detail: (id, period) => ['branches', 'detail', id, period],
}

/** Every branch's figures for a period; resolves to { branches, totals }. The last figures stay on screen while a new period loads. */
export function useBranchReport(period) {
  return useQuery({
    queryKey: keys.report(period),
    queryFn: ({ signal }) => api(`/reports/branches?period=${period}`, { signal }),
    staleTime: 0,
    placeholderData: keepPreviousData,
  })
}

/** One branch ('none' for cases no branch has claimed) with its figures, staff and open stages. */
export function useBranchDetail(id, period) {
  return useQuery({
    queryKey: keys.detail(id, period),
    queryFn: ({ signal }) => api(`/reports/branches/${encodeURIComponent(id)}?period=${period}`, { signal }),
    staleTime: 0,
    placeholderData: keepPreviousData,
  })
}

/** Saves one branch's name, town, phone and open/retired into the branch list, leaving the others as the
 *  server has them now. mutateAsync(branch) throws if the branch has been removed meanwhile. */
export function useSaveBranchDetails() {
  const queryClient = useQueryClient()
  const markStale = useMarkSettingsStale()
  return useMutation({
    mutationFn: async ({ id, name, town, phone, active }) => {
      const { settings } = await api('/settings')
      const list = settings.branches?.list || []
      if (!list.some((entry) => entry.id === id)) throw new Error('This branch has been removed. Go back to all branches.')
      return api('/settings/branches', { method: 'PUT', body: { list: list.map((entry) => (entry.id === id ? { ...entry, name, town, phone, active } : entry)) } })
    },
    onSuccess: () => {
      markStale()
      return queryClient.invalidateQueries({ queryKey: ['branches'] })
    },
  })
}
