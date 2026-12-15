import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { api } from '@/shared/api/client'

export const keys = {
  dashboard: (userId, role, days, wantsOverview) => ['home', 'dashboard', userId, role, days, wantsOverview],
}

/**
 * The signed-in person's figures for a period, with the whole-book overview for roles that see it;
 * resolves to { dashboard, overview }. Read again whenever the page opens. The figures on screen stay
 * while another period loads.
 */
export function useDashboard({ userId, role, days, wantsOverview }) {
  return useQuery({
    queryKey: keys.dashboard(userId, role, days, wantsOverview),
    queryFn: async ({ signal }) => {
      const [dashboard, overview] = await Promise.all([api(`/dashboard?days=${days}`, { signal }), wantsOverview ? api('/overview', { signal }) : Promise.resolve(null)])
      return { dashboard, overview }
    },
    staleTime: 0,
    placeholderData: keepPreviousData,
  })
}
