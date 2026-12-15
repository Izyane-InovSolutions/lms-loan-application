import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { api } from '@/shared/api/client'

export const keys = {
  applications: ['pipeline', 'applications'],
}

/**
 * The most recently updated applications the board shows, read again whenever the page opens. The drafts
 * column reads the drafts list through the cases feature, which owns it.
 */
export function usePipelineApplications(pageSize) {
  return useQuery({
    queryKey: [...keys.applications, pageSize],
    queryFn: ({ signal }) => api(`/applications?status=&pageSize=${pageSize}&sort=updated`, { signal }),
    staleTime: 0,
    placeholderData: keepPreviousData,
  })
}
