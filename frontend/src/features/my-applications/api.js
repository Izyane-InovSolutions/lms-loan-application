import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '@/shared/api/client'

// The applicant signs in with an emailed code; the session is an httpOnly cookie, so the shared
// client needs no token. Nothing here polls: a list or an application is read when the page opens
// and again after the applicant changes something.
export const keys = {
  session: ['my-applications', 'session'],
  applications: ['my-applications', 'list'],
  application: (id) => ['my-applications', 'application', id],
  obligations: (id, version) => ['my-applications', 'obligations', id, version],
}

/** Keeps the server's message, or this one where the server sent none. */
const orMessage = (promise, message) =>
  promise.catch((error) => {
    throw error.status > 0 && !error.data?.message ? Object.assign(new Error(message), { status: error.status, code: error.code }) : error
  })

/** Who is signed in: resolves to { user } (user is null when nobody is). Read afresh every time the page opens. */
export function useSession() {
  return useQuery({
    queryKey: keys.session,
    queryFn: ({ signal }) => api('/auth/me', { signal }).catch(() => ({ user: null })),
    gcTime: 0,
    retry: false,
  })
}

/** Emails a sign-in code. */
export function useRequestLoginCode() {
  return useMutation({
    mutationFn: (email) =>
      orMessage(api('/otp/request', { method: 'POST', base: '/api', body: { email, purpose: 'login' } }), 'We could not send a code. Try again.'),
  })
}

/** Signs in with the emailed code, then reads the session again. */
export function useCustomerSignIn() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ email, code }) => api('/auth/customer', { method: 'POST', body: { email, code } }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: keys.session, exact: true }),
  })
}

/** Signs out. A failed request still leaves the page signed out, as before. */
export function useSignOut() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () => api('/auth/logout', { method: 'POST' }).catch(() => {}),
    onSuccess: () => queryClient.setQueryData(keys.session, { user: null }),
  })
}

/** The applicant's applications: { applications, earlier }. */
export function useMyApplications() {
  return useQuery({
    queryKey: keys.applications,
    queryFn: ({ signal }) => api('/me/applications', { signal }),
    gcTime: 0,
    retry: false,
  })
}

/** One application with its events, documents and offer. */
export function useMyApplication(id) {
  return useQuery({
    queryKey: keys.application(id),
    queryFn: ({ signal }) => api(`/me/applications/${id}`, { signal }),
    gcTime: 0,
    retry: false,
  })
}

/** After a change to one application: it reads again now; the list reads again when it is next shown. */
function useRefreshApplication(id, { now = true } = {}) {
  const queryClient = useQueryClient()
  return () => {
    queryClient.invalidateQueries({ queryKey: keys.application(id), exact: true, ...(now ? {} : { refetchType: 'none' }) })
    queryClient.invalidateQueries({ queryKey: keys.applications, exact: true, refetchType: 'none' })
  }
}

/** Accepts the offer (action 'accept') or turns it down (action 'withdraw'). */
export function useRespondToOffer(applicationId) {
  const refresh = useRefreshApplication(applicationId)
  return useMutation({
    mutationFn: ({ action, body }) => api(`/me/applications/${applicationId}/${action}`, { method: 'POST', body }),
    onSuccess: refresh,
  })
}

/** Signs one document sent at a stage, online. */
export function useSignStageDocument(applicationId) {
  const refresh = useRefreshApplication(applicationId)
  return useMutation({
    mutationFn: ({ documentId, body }) => api(`/me/applications/${applicationId}/stage-documents/${documentId}/sign`, { method: 'POST', body }),
    onSuccess: refresh,
  })
}

/** Hands in a signed paper copy of one document: a file, which the server checks. */
export function useUploadSignedCopy(applicationId) {
  const refresh = useRefreshApplication(applicationId)
  return useMutation({
    mutationFn: ({ documentId, file }) => {
      const form = new FormData()
      form.append('file', file)
      return orMessage(api(`/me/applications/${applicationId}/stage-documents/${documentId}/upload`, { method: 'POST', body: form }), 'The upload failed. Try again.')
    },
    onSuccess: refresh,
  })
}

/** Withdraws the application. */
export function useWithdrawApplication(applicationId) {
  const refresh = useRefreshApplication(applicationId)
  return useMutation({
    mutationFn: (reason) => api(`/me/applications/${applicationId}/withdraw`, { method: 'POST', body: { reason } }),
    onSuccess: refresh,
  })
}

/** Attaches a file to what the officer asked for; resolves to { document }. The page shows it at once and reads the application again after the reply. */
export function useAttachDocument(applicationId) {
  const refresh = useRefreshApplication(applicationId, { now: false })
  return useMutation({
    mutationFn: ({ file, slot }) => {
      const form = new FormData()
      form.append('label', file.name)
      if (slot) form.append('slot', slot)
      form.append('file', file)
      return orMessage(api(`/me/applications/${applicationId}/documents`, { method: 'POST', body: form }), 'The upload failed. Try again.')
    },
    onSuccess: refresh,
  })
}

/** Answers the officer's request. */
export function useRespondToRequest(applicationId) {
  const refresh = useRefreshApplication(applicationId)
  return useMutation({
    mutationFn: (message) => api(`/me/applications/${applicationId}/respond`, { method: 'POST', body: { message } }),
    onSuccess: refresh,
  })
}

/**
 * The loans an application settles and its reported accounts, as the applicant sees them; read again
 * whenever `version` (what has happened on the case) changes, with the last answer on screen meanwhile.
 * A server without the feature answers 404.
 */
export function useMyObligations(applicationId, version) {
  return useQuery({
    queryKey: keys.obligations(applicationId, version),
    queryFn: ({ signal }) => api(`/me/applications/${applicationId}/obligations`, { signal }),
    staleTime: 0,
    retry: false,
    placeholderData: keepPreviousData,
  })
}

/**
 * Something the applicant sends about those loans ({ path, body }: their answer to a changed split, or a
 * quotation or letter as a form). The answer is the new view; the application is read again too.
 */
export function useSendObligation(applicationId, version) {
  const queryClient = useQueryClient()
  const refresh = useRefreshApplication(applicationId)
  return useMutation({
    mutationFn: ({ path, body }) => api(`/me/applications/${applicationId}${path}`, { method: 'POST', body }),
    onSuccess: (view) => {
      queryClient.setQueryData(keys.obligations(applicationId, version), view)
      refresh()
    },
  })
}
