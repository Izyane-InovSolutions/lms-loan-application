import { useCallback } from 'react'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, toQuery } from '@/shared/api/client'

export const keys = {
  case: (id) => ['cases', 'case', id],
  assignees: (id, caseKey) => ['cases', 'assignees', id, caseKey],
  applications: (query) => ['cases', 'applications', query],
  drafts: ['cases', 'drafts'],
  draft: (id) => ['cases', 'draft', id],
  obligations: (id, caseKey) => ['cases', 'obligations', id, caseKey],
  ownLoans: (id) => ['cases', 'own-loans', id],
  affordability: (id, query) => ['cases', 'affordability', id, query],
}

// ---- One case -------------------------------------------------------------------------------

/**
 * One case in full ({ application, documents, prescreen, … }), read fresh every time its page opens.
 * The prescreen runs just after submit, so it is read again every 2.5 s until it lands.
 */
export function useCaseQuery(id) {
  return useQuery({
    queryKey: keys.case(id),
    queryFn: ({ signal }) => api(`/applications/${id}`, { signal }),
    staleTime: 0,
    gcTime: 0,
    refetchInterval: (query) => (query.state.data && !query.state.data.prescreen ? 2500 : false),
    refetchIntervalInBackground: true,
  })
}

/** Reads the case again now; resolves once it has. */
export function useRefreshCase(id) {
  const queryClient = useQueryClient()
  return useCallback(() => queryClient.invalidateQueries({ queryKey: keys.case(id), exact: true }), [queryClient, id])
}

/** Every write to a case answers with the case: put it on screen as it is. */
function useShowCase(id) {
  const queryClient = useQueryClient()
  return (data) => queryClient.setQueryData(keys.case(id), data)
}

/** A workflow action against the version on screen; a stale screen reads the case again. Resolves to the case. */
export function useCaseAction(id) {
  const show = useShowCase(id)
  const refresh = useRefreshCase(id)
  return useMutation({
    mutationFn: (body) => api(`/applications/${id}/actions`, { method: 'POST', body }),
    onSuccess: show,
    onError: (error) => {
      if (error.code === 'stale') refresh()
    },
  })
}

/** POST or PUT to a path under the case ({ method, path, body }); resolves to the case. */
export function useCaseWrite(id) {
  const show = useShowCase(id)
  return useMutation({
    mutationFn: ({ method, path, body }) => api(`/applications/${id}${path}`, { method, body }),
    onSuccess: show,
  })
}

/** A file to the case (multipart: { path, form }), answered with the case. */
export function useCaseUpload(id) {
  const show = useShowCase(id)
  return useMutation({
    mutationFn: async ({ path, form }) => {
      try {
        return await api(`/applications/${id}${path}`, { method: 'POST', body: form })
      } catch (error) {
        throw new Error(error.data?.message || 'The upload failed.')
      }
    },
    onSuccess: show,
  })
}

/** Who the case can be assigned to at its stage ({ stage, people }); the key follows the case's stage and version. */
export function useAssignees(id, caseKey, enabled) {
  return useQuery({
    queryKey: keys.assignees(id, caseKey),
    queryFn: async ({ signal }) => {
      try {
        return await api(`/applications/${id}/assignees`, { signal })
      } catch (error) {
        if (error.name === 'AbortError') throw error
        return { stage: '', people: [] }
      }
    },
    enabled: Boolean(enabled && caseKey),
    staleTime: 0,
    retry: false,
    placeholderData: keepPreviousData,
  })
}

/** Asks for the one-time code the customer reads back when accepting the offer; resolves to the server's answer. */
export function useRequestOfferCode() {
  return useMutation({
    mutationFn: (body) => api('/otp/request', { method: 'POST', body, base: '/api' }),
  })
}

// ---- Loans it settles and accounts it clears (the Settlements tab) ----------------------------

/**
 * The case's loans to settle, reported accounts and payments, read again whenever the case moves on
 * (`caseKey`), with the last answer on screen meanwhile. A server without the feature, or a case this
 * person can't read it for, answers 403 or 404.
 */
export function useObligationsQuery(id, caseKey, enabled) {
  return useQuery({
    queryKey: keys.obligations(id, caseKey),
    queryFn: ({ signal }) => api(`/applications/${id}/obligations`, { signal }),
    enabled: Boolean(enabled && caseKey),
    staleTime: 0,
    placeholderData: keepPreviousData,
  })
}

/**
 * One change to them ({ path, method, body }, the path in full as obligationActions.js gives it). The
 * answer is the new view, without the purposes to choose from: those stay as they were.
 */
export function useObligationWrite(id, caseKey) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ path, method = 'POST', body }) => api(path, { method, body }),
    onSuccess: (view) => queryClient.setQueryData(keys.obligations(id, caseKey), (before) => ({ ...before, ...view })),
  })
}

/** The applicant's other loans with us, read afresh each time it is called; resolves to { loans }. */
export function useFindOwnLoans(id) {
  const queryClient = useQueryClient()
  return useCallback(
    () => queryClient.fetchQuery({ queryKey: keys.ownLoans(id), queryFn: ({ signal }) => api(`/applications/${id}/own-loans`, { signal }), staleTime: 0, gcTime: 0 }),
    [queryClient, id]
  )
}

/** The case's affordability worked out for another amount or tenure; nothing is saved. Resolves to the figures. */
export function useTryAffordability(id) {
  const queryClient = useQueryClient()
  return useCallback(
    (params) => {
      const query = toQuery(params)
      return queryClient.fetchQuery({ queryKey: keys.affordability(id, query), queryFn: ({ signal }) => api(`/applications/${id}/affordability${query}`, { signal }), staleTime: 0, gcTime: 0 })
    },
    [queryClient, id]
  )
}

// ---- The applications list ------------------------------------------------------------------

/** The query string for the list's filters (empty values left out). */
export const applicationsQueryString = toQuery

/** One page of applications for a query string; resolves to { applications, total, statusCounts, … }. */
export const loadApplications = (query, signal) => api(`/applications${query}`, { signal })

export function useApplications(query, enabled) {
  return useQuery({
    queryKey: keys.applications(query),
    queryFn: ({ signal }) => loadApplications(query, signal),
    enabled,
    staleTime: 0,
    placeholderData: keepPreviousData,
  })
}

// ---- Drafts ---------------------------------------------------------------------------------

/** The unfinished applications; resolves to { drafts, privateCount }. */
export function useDrafts(enabled) {
  return useQuery({
    queryKey: keys.drafts,
    queryFn: ({ signal }) => api('/drafts', { signal }),
    enabled,
    staleTime: 0,
  })
}

/** One draft in full, read fresh every time its dialog opens; resolves to { draft, data, documents }. */
export function useDraft(id) {
  return useQuery({
    queryKey: keys.draft(id),
    queryFn: ({ signal }) => api(`/drafts/${id}`, { signal }),
    enabled: Boolean(id),
    staleTime: 0,
    gcTime: 0,
  })
}

function useRefreshDrafts() {
  const queryClient = useQueryClient()
  return () => queryClient.invalidateQueries({ queryKey: keys.drafts, exact: true })
}

/** Opens a draft for the customer to continue; mutateAsync(id) resolves to { draftToken, draft }. */
export function useResumeDraft() {
  const refresh = useRefreshDrafts()
  return useMutation({
    mutationFn: (id) => api(`/drafts/${id}/resume`, { method: 'POST' }),
    onSuccess: refresh,
  })
}

/** Emails the customer a reminder; mutateAsync(id). */
export function useRemindDraft() {
  const refresh = useRefreshDrafts()
  return useMutation({
    mutationFn: (id) => api(`/drafts/${id}/remind`, { method: 'POST' }),
    onSuccess: refresh,
  })
}
