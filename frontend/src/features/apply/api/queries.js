import { useQuery } from '@tanstack/react-query'
import { api } from '@/shared/api/client'
import { fetchPrefill } from './applicationsApi.js'

export const keys = {
  customerOptions: ['apply', 'customer-options'],
  legal: ['apply', 'legal'],
  lastLoan: (token, type) => ['apply', 'last-loan', token, type],
}

/** What applicants are offered, as set by admins (Settings → Workflow): { helpWithFinishing, prefillFromLastLoan }. */
export function useCustomerOptionsQuery() {
  return useQuery({
    queryKey: keys.customerOptions,
    queryFn: ({ signal }) => api('/customer-options', { signal }),
  })
}

/**
 * The query behind useLegalDocuments, for the dialog `open` or closed. Never kept: TermsModal stays
 * mounted while closed, and nothing else may show these terms later.
 */
export const legalDocumentsQuery = (open) => ({
  queryKey: keys.legal,
  queryFn: ({ signal }) =>
    Promise.all([api('/legal/terms', { signal }), api('/legal/privacy', { signal })]).then(([terms, privacy]) => ({ terms, privacy })),
  enabled: Boolean(open),
  staleTime: 0,
  gcTime: 0,
  retry: false,
})

/** The terms and privacy notice in force ({ terms, privacy }), read each time the dialog opens. */
export function useLegalDocuments(open) {
  return useQuery(legalDocumentsQuery(open))
}

/**
 * What the dialog shows for useLegalDocuments' result: { status: 'ready', terms, privacy },
 * { status: 'error' } or { status: 'loading' }. It is a consent screen, so unlike other pages it
 * never shows an earlier copy while it reads again: each time it opens, and after a failure, it
 * says "Loading…" (Accept disabled) until the terms in force arrive.
 */
export function legalDocumentsState(legal) {
  if (legal.isFetching) return { status: 'loading' }
  return legal.data ? { status: 'ready', ...legal.data } : legal.isError ? { status: 'error' } : { status: 'loading' }
}

/**
 * The applicant's last loan to fill the form from ({ formState, from }), asked once for `request`
 * ({ token, type }: the confirmed draft's token and the form), or not at all while it is null.
 * Nothing to show on a failure, so it is not repeated.
 */
export function useLastLoan(request) {
  return useQuery({
    queryKey: keys.lastLoan(request?.token, request?.type),
    queryFn: ({ signal }) => fetchPrefill(request.token, request.type, { signal }),
    enabled: Boolean(request),
    staleTime: Infinity,
    retry: false,
  })
}
