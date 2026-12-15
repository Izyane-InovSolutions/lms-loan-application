import { api } from '@/shared/api/client'
import { DRAFT_API_BASE } from './draftApi.js'

// Served alongside the draft endpoints, at the same base.

// Model calls on a multi-page PDF routinely take 10–30 s; this only guards against a hang.
const ANALYZE_TIMEOUT_MS = 90000

export const analyzeDocument = (token, docType, file, { signal, fieldKey, productId } = {}) => {
  const formData = new FormData()
  formData.append('docType', docType)
  // Lets the server keep this result for the submitted application.
  if (fieldKey) formData.append('fieldKey', fieldKey)
  // A product's own document: the server reads what it should be from the product.
  if (productId) formData.append('productId', productId)
  formData.append('file', file)
  return api('/ai/analyze-document', { method: 'POST', body: formData, base: DRAFT_API_BASE, token, signal, timeout: ANALYZE_TIMEOUT_MS })
}

export const prescreenApplication = (token, body, { signal, timeout = ANALYZE_TIMEOUT_MS } = {}) =>
  api('/ai/prescreen', { method: 'POST', body, base: DRAFT_API_BASE, token, signal, timeout }).then((data) => data.prescreen)

/** The caller gave up on the request (its AbortSignal): nothing to report. */
export const isCancelledRequest = (error) => error?.name === 'AbortError'

/** No provider is configured on this deployment — hide AI features rather than erroring. */
export const isAiUnavailable = (error) => {
  const { status, data } = error || {}
  // Older deployments answer 503 without a code; a coded 503 may be a provider outage.
  // ai_insights_off: an admin switched AI insights off; the form shows no AI guidance, quietly.
  return status === 503 && (!data?.code || data.code === 'ai_unavailable' || data.code === 'ai_insights_off')
}

/**
 * Why a check failed, as one of:
 *   invalid_token         the draft token is unknown; the draft hook fetches a new one
 *   provider_unavailable  the model provider is out of credit or overloaded
 *   quota_exceeded        this applicant's daily check limit is used up
 *   file_too_large        over the upload cap
 *   timeout               no answer in time, or the connection dropped
 *   failed                anything else
 */
export const aiFailureReason = (error) => {
  // Status 0: the client got no answer (timed out or unreachable).
  const status = error?.status
  if (!status) return 'timeout'
  const code = error.data?.code
  if (status === 401) return 'invalid_token'
  if (code === 'provider_unavailable' || code === 'quota_exceeded' || code === 'file_too_large' || code === 'timeout') {
    return code
  }
  if (status === 413) return 'file_too_large'
  if (status === 429) return 'quota_exceeded'
  if (status === 504) return 'timeout'
  return 'failed'
}

const FAILURE_MESSAGES = {
  invalid_token: 'Reconnecting so this can be checked…',
  provider_unavailable: 'Automatic checks are unavailable right now.',
  quota_exceeded: 'You’ve reached today’s limit for automatic checks.',
  file_too_large: 'This file is too large to check automatically.',
  timeout: 'The check timed out or the connection dropped.',
  failed: 'We couldn’t check this automatically.',
}

export const aiFailureMessage = (reason) => FAILURE_MESSAGES[reason] || FAILURE_MESSAGES.failed

/** Worth offering "Try again" for. A token problem resolves by itself; the others will not change on retry. */
export const isRetryableAiFailure = (reason) => ['provider_unavailable', 'timeout', 'failed'].includes(reason)

/** Failures that will hit every request the same way, so further calls are paused until a retry. */
export const pausesAiChecks = (reason) => reason === 'provider_unavailable' || reason === 'quota_exceeded'
