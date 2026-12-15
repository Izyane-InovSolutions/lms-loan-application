import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '@/shared/api/client'

export const keys = {
  policy: ['rules', 'policy'],
  versions: ['rules', 'versions'],
}

/**
 * The policy in force, the draft being edited, the version history and the product lists. Always read
 * fresh when the page opens (staleTime 0): the editor seeds its local copy from it once and re-reads it
 * only after its own save, so a refetch never overwrites what someone is typing.
 */
export function useRulesQuery() {
  return useQuery({
    queryKey: keys.policy,
    queryFn: ({ signal }) => api('/rules', { signal }),
    staleTime: 0,
  })
}

/**
 * After a change to the draft or the published version: mark the policy stale without refetching it now.
 * The page reads it again itself and copies it into the editor; a refetch on its own would not touch
 * unsaved edits, but nothing should depend on that.
 */
function useMarkPolicyStale() {
  const queryClient = useQueryClient()
  return () => queryClient.invalidateQueries({ queryKey: keys.policy, exact: true, refetchType: 'none' })
}

/** Saves the draft; mutateAsync({ policies, eligibility, note }). */
export function useSaveDraft() {
  const markStale = useMarkPolicyStale()
  return useMutation({
    mutationFn: ({ policies, eligibility, note }) => api('/rules/draft', { method: 'PUT', body: { policies, eligibility, note } }),
    onSuccess: markStale,
  })
}

/** Runs the policies on recent applications; mutateAsync({ policies }) resolves to the before/after result. */
export function useSimulate() {
  return useMutation({
    mutationFn: ({ policies }) => api('/rules/simulate', { method: 'POST', body: { policies } }),
  })
}

export function useDiscardDraft() {
  const markStale = useMarkPolicyStale()
  return useMutation({
    mutationFn: () => api('/rules/draft', { method: 'DELETE' }),
    onSuccess: markStale,
  })
}

/** Puts an earlier version into the draft; mutateAsync(version). */
export function useRestoreVersion() {
  const markStale = useMarkPolicyStale()
  return useMutation({
    mutationFn: (version) => api('/rules/restore', { method: 'POST', body: { version } }),
    onSuccess: markStale,
  })
}

/** Publishes the draft, saving the edits first when there are unsaved ones; mutateAsync({ save, policies, eligibility, note }) resolves to { published }. */
export function usePublish() {
  const markStale = useMarkPolicyStale()
  return useMutation({
    mutationFn: async ({ save, policies, eligibility, note }) => {
      if (save) await api('/rules/draft', { method: 'PUT', body: { policies, eligibility, note } })
      return api('/rules/publish', { method: 'POST', body: { note } })
    },
    onSuccess: markStale,
  })
}

/** Every version with its policies, fetched when someone opens one; resolves to { versions }. */
export function useFetchVersions() {
  const queryClient = useQueryClient()
  return () => queryClient.fetchQuery({ queryKey: keys.versions, queryFn: ({ signal }) => api('/rules/versions', { signal }), staleTime: 0 })
}
