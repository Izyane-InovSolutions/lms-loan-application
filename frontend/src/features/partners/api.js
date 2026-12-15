import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, toQuery } from '@/shared/api/client'
import { keys as settingsKeys } from '@/features/settings'

// The partners themselves (name, MoU, active) are a group of the /settings payload that Settings
// loads and saves, so they are not queried here. The staff lists and the partners' own requests are.
export const keys = {
  staff: (partnerId) => ['partners', 'staff', partnerId],
  staffPage: (partnerId, page, q) => ['partners', 'staff', partnerId, { page, q }],
  requests: (view) => ['partners', 'requests', view],
  request: (id) => ['partners', 'request', id],
}

export const STAFF_PAGE_SIZE = 25

/** One page of a partner's staff list, searchable; resolves to { people, total }. The previous page stays on screen while the next loads. */
export function useStaffPeople(partnerId, { page, q, enabled }) {
  return useQuery({
    queryKey: keys.staffPage(partnerId, page, q),
    queryFn: ({ signal }) => api(`/admin/partners/${partnerId}/staff/people?${new URLSearchParams({ page: String(page), pageSize: String(STAFF_PAGE_SIZE), ...(q ? { q } : {}) })}`, { signal }),
    enabled,
    staleTime: 0,
    placeholderData: keepPreviousData,
  })
}

/** After a change to a staff list: its pages again, and /settings (the partner's count and version), refetched now. */
function useRefreshStaff(partnerId) {
  const queryClient = useQueryClient()
  return () => {
    queryClient.invalidateQueries({ queryKey: keys.staff(partnerId) })
    queryClient.invalidateQueries({ queryKey: settingsKeys.settings, exact: true })
  }
}

/** Replaces the whole staff list with the people in a CSV; resolves to { count, skipped, errors }. */
export function useUploadStaffList(partnerId) {
  const refresh = useRefreshStaff(partnerId)
  return useMutation({
    mutationFn: (csv) => api(`/admin/partners/${partnerId}/staff`, { method: 'POST', body: { csv } }),
    onSuccess: refresh,
  })
}

/** Adds one person (no id) or edits one; mutateAsync({ id, values }). */
export function useSavePerson(partnerId) {
  const refresh = useRefreshStaff(partnerId)
  return useMutation({
    mutationFn: ({ id, values }) => api(`/admin/partners/${partnerId}/staff/people${id ? `/${id}` : ''}`, { method: id ? 'PATCH' : 'POST', body: values }),
    onSuccess: refresh,
  })
}

export function useRemovePerson(partnerId) {
  const refresh = useRefreshStaff(partnerId)
  return useMutation({
    mutationFn: (personId) => api(`/admin/partners/${partnerId}/staff/people/${personId}`, { method: 'DELETE' }),
    onSuccess: refresh,
  })
}

/** The partner's requests: view 'pending' or 'recent'; resolves to { requests }. */
export function usePartnerRequests(view) {
  return useQuery({
    queryKey: keys.requests(view),
    queryFn: ({ signal }) => api(`/partner/requests${toQuery({ view })}`, { signal }),
    staleTime: 0,
  })
}

/** One request in full, read fresh every time its dialog opens; resolves to { request }. */
export function usePartnerRequest(id) {
  return useQuery({
    queryKey: keys.request(id),
    queryFn: ({ signal }) => api(`/partner/requests/${id}`, { signal }),
    enabled: Boolean(id),
    staleTime: 0,
    gcTime: 0,
    retry: false,
  })
}

/** Confirms or refuses a request; mutateAsync({ id, decision, note, employeeNumber, version }) resolves to { request }. */
export function useAnswerRequest() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ id, ...body }) => api(`/partner/requests/${id}`, { method: 'POST', body }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['partners', 'requests'] }),
  })
}
