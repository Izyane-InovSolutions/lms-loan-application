import { api } from '@/shared/api/client'
import { injectFiles } from '../lib/fileTree.js'

// The draft endpoints are the Django backend's, at /api: proxied to it by Vite in dev and by
// nginx or Caddy when deployed. VITE_DRAFT_API_URL may name another origin; a trailing slash is
// dropped so each path joins it with exactly one.
export const DRAFT_API_BASE = (import.meta.env.VITE_DRAFT_API_URL || '/api').replace(/\/+$/, '')
// Without a timeout a request the server never answers hangs forever, and Submit and
// "Save & exit" both wait on a draft save. Uploads get longer: a 4 MB statement over a
// slow mobile connection legitimately takes a while.
const DRAFT_REQUEST_TIMEOUT_MS = 20000
const DRAFT_UPLOAD_TIMEOUT_MS = 90000

const draftCall = (path, options = {}) => api(path, { base: DRAFT_API_BASE, timeout: DRAFT_REQUEST_TIMEOUT_MS, ...options })

export const requestOtp = (email) => draftCall('/otp/request', { method: 'POST', body: { email } })

export const verifyOtp = (email, code) => draftCall('/otp/verify', { method: 'POST', body: { email, code } })

// Same code, checked without requiring an in-progress draft — for flows that only need
// to confirm the caller owns the email address (e.g. looking up submitted applications).
export const verifyEmailOtp = (email, code) => draftCall('/otp/verify-email', { method: 'POST', body: { email, code } })

// Confirming the applicant's email or phone as they start (api/_handlers/verification.js).
export const startVerification = (contact) => draftCall('/v1/verification/start', { method: 'POST', body: contact })
export const checkVerification = (contact, code) => draftCall('/v1/verification/check', { method: 'POST', body: { ...contact, code } })

/** The server wants the applicant's email or phone confirmed first (POST /draft 401, or 409 at submit). */
export const isVerificationRequired = (error) => error?.data?.code === 'verification_required'

export const createDraft = (payload) => draftCall('/draft', { method: 'POST', body: payload })

export const updateDraft = (token, payload) => draftCall('/draft', { method: 'PUT', body: payload, token })

export const deleteDraft = (token) => draftCall('/draft', { method: 'DELETE', token })

export const uploadDraftDocument = (token, fieldKey, file) => {
  const formData = new FormData()
  formData.append('fieldKey', fieldKey)
  formData.append('file', file)
  return draftCall('/draft/documents', { method: 'POST', body: formData, token, timeout: DRAFT_UPLOAD_TIMEOUT_MS })
}

// Downloads each stored document through /api/v1/drafts/file (authorised by the draft
// token, so it works with a private Blob store) and rebuilds it as a real File, so the
// restored draft slots straight into the same personalData/businessData shape the rest of
// DashboardPage already expects (uploads, previews, validation unchanged).
export const hydrateDraftFiles = async (draft, token) => {
  const entries = Object.entries(draft.documents || {})
  const filesByPath = new Map()

  await Promise.all(
    entries.map(async ([path, ref]) => {
      // A file that has gone from storage, or doesn't arrive in time, is simply not
      // restored; the applicant re-attaches it rather than waiting on a resume forever.
      // A raw fetch: the file comes back as a blob, and api() reads JSON.
      try {
        const response = await fetch(`/api/v1/drafts/file?path=${encodeURIComponent(path)}`, {
          headers: { Authorization: `Bearer ${token}` },
          signal: AbortSignal.timeout(DRAFT_UPLOAD_TIMEOUT_MS),
        })
        if (!response.ok) return
        const blob = await response.blob()
        filesByPath.set(path, new File([blob], ref.filename, { type: ref.contentType }))
      } catch {
        // Left out, as above.
      }
    })
  )

  return {
    ...draft,
    personalData: injectFiles(draft.personalData, filesByPath),
    businessData: injectFiles(draft.businessData, filesByPath),
  }
}

export const extractDraftErrorMessage = (error) =>
  error?.data?.message ||
  (error?.code === 'timeout' ? 'The server took too long to respond. Please try again.' : null) ||
  error?.message ||
  'Something went wrong. Please try again.'

/**
 * The 409 reason codes from /api/draft: `draft_exists` (POST — this email already has an
 * application in progress that the caller holds no token for) and `email_in_use` (PUT —
 * the new email belongs to a different application in progress). Null for anything else.
 */
export const draftConflictCode = (error) => {
  if (error?.status !== 409) return null
  const code = error.data?.code
  return code === 'draft_exists' || code === 'email_in_use' ? code : null
}
