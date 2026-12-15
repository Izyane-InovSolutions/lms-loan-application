import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '../src/shared/api/client.js'
import { draftConflictCode, extractDraftErrorMessage, isVerificationRequired } from '../src/features/apply/api/draftApi.js'
import { aiFailureReason, isAiUnavailable, isCancelledRequest } from '../src/features/apply/api/aiApi.js'
import { extractApiError } from '../src/features/apply/api/applicationsApi.js'
import { isPermanentUploadFailure, isRetryable } from '../src/features/apply/lib/draftRetry.js'
import { describeRequestError, isInvalidTokenError } from '../src/shared/lib/requestError.js'

// The wizard's error helpers read the errors the shared client throws (src/shared/api/client.js):
// `status` (0 when no answer came back), `code` ('network', 'timeout' or the server's), `message`
// and `data` (the parsed body). These build each kind of failure through the client itself.

const TIMEOUT_MESSAGE = 'The server took too long to respond. Please try again.'
const NETWORK_MESSAGE = 'We couldn’t reach the server. Check your connection and try again.'

let realFetch
beforeEach(() => {
  realFetch = globalThis.fetch
})
afterEach(() => {
  globalThis.fetch = realFetch
})

const caught = (promise) => promise.then(
  () => {
    throw new Error('expected the request to fail')
  },
  (error) => error,
)

/** The server answers `status` with `body`. */
const refusal = (status, body = {}) => {
  globalThis.fetch = vi.fn().mockResolvedValue({ ok: false, status, json: async () => body })
  return caught(api('/x', { base: '/api' }))
}

/** The server is unreachable. */
const unreachable = () => {
  globalThis.fetch = vi.fn().mockRejectedValue(new TypeError('Failed to fetch'))
  return caught(api('/x', { base: '/api' }))
}

const hanging = () =>
  vi.fn(
    (_url, { signal }) =>
      new Promise((_resolve, reject) => {
        signal.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')))
      }),
  )

/** The server never answers. */
const timedOut = () => {
  globalThis.fetch = hanging()
  return caught(api('/x', { base: '/api', timeout: 10 }))
}

/** The caller gave up on the request. */
const cancelled = () => {
  globalThis.fetch = hanging()
  const controller = new AbortController()
  const pending = caught(api('/x', { base: '/api', signal: controller.signal, timeout: 5000 }))
  controller.abort()
  return pending
}

describe('the apply error helpers (the brief’s cases)', () => {
  it('describes a timeout as "The server took too long to respond. Please try again."', async () => {
    expect(extractDraftErrorMessage({ status: 0, code: 'timeout' })).toBe(TIMEOUT_MESSAGE)
    expect(extractDraftErrorMessage(await timedOut())).toBe(TIMEOUT_MESSAGE)
  })

  it('reads a draft conflict code from the error', async () => {
    expect(draftConflictCode({ status: 409, data: { code: 'draft_exists' } })).toBe('draft_exists')
    expect(draftConflictCode(await refusal(409, { code: 'email_in_use', message: 'Taken' }))).toBe('email_in_use')
  })

  it('treats 401 as an invalid draft token', async () => {
    expect(isInvalidTokenError({ status: 401 })).toBe(true)
    expect(isInvalidTokenError(await refusal(401, { code: 'invalid_token' }))).toBe(true)
  })

  it('leaves a cancelled document check silent', async () => {
    const error = await cancelled()
    expect(error.name).toBe('AbortError')
    expect(isCancelledRequest(error)).toBe(true)
    expect(isAiUnavailable(error)).toBe(false)
    // Nothing else is a cancellation, so every real failure is still reported.
    expect(isCancelledRequest(await timedOut())).toBe(false)
    expect(isCancelledRequest(await unreachable())).toBe(false)
    expect(isCancelledRequest(await refusal(500))).toBe(false)
  })
})

describe('isVerificationRequired', () => {
  it('is true for the server’s verification_required code (401 on POST /draft, 409 at submit)', async () => {
    expect(isVerificationRequired(await refusal(401, { code: 'verification_required' }))).toBe(true)
    expect(isVerificationRequired(await refusal(409, { code: 'verification_required' }))).toBe(true)
  })

  it('is false for any other failure', async () => {
    expect(isVerificationRequired(await refusal(401, { code: 'invalid_token' }))).toBe(false)
    expect(isVerificationRequired(await unreachable())).toBe(false)
    expect(isVerificationRequired(await timedOut())).toBe(false)
    expect(isVerificationRequired(new Error('local'))).toBe(false)
    expect(isVerificationRequired(undefined)).toBe(false)
  })
})

describe('extractDraftErrorMessage', () => {
  it('shows the server’s message', async () => {
    expect(extractDraftErrorMessage(await refusal(400, { message: 'Enter a valid email address.' }))).toBe('Enter a valid email address.')
    // The body's message wins over the error's own.
    expect(extractDraftErrorMessage({ status: 400, data: { message: 'From the body' }, message: 'Generic' })).toBe('From the body')
  })

  it('says a timeout took too long', async () => {
    expect(extractDraftErrorMessage(await timedOut())).toBe(TIMEOUT_MESSAGE)
  })

  it('says an unreachable server could not be reached', async () => {
    expect(extractDraftErrorMessage(await unreachable())).toBe(NETWORK_MESSAGE)
  })

  it('falls back to the error’s own message, then a generic one', async () => {
    expect(extractDraftErrorMessage(new Error('Local problem'))).toBe('Local problem')
    expect(extractDraftErrorMessage(await refusal(500))).toBe('Something went wrong. Please try again.')
    expect(extractDraftErrorMessage({})).toBe('Something went wrong. Please try again.')
    expect(extractDraftErrorMessage(undefined)).toBe('Something went wrong. Please try again.')
  })
})

describe('draftConflictCode', () => {
  it('reads draft_exists and email_in_use from a 409', async () => {
    expect(draftConflictCode(await refusal(409, { code: 'draft_exists' }))).toBe('draft_exists')
    expect(draftConflictCode(await refusal(409, { code: 'email_in_use' }))).toBe('email_in_use')
  })

  it('is null for another 409 code, another status, or no answer', async () => {
    expect(draftConflictCode(await refusal(409, { code: 'verification_required' }))).toBeNull()
    expect(draftConflictCode(await refusal(400, { code: 'draft_exists' }))).toBeNull()
    expect(draftConflictCode(await refusal(409))).toBeNull()
    expect(draftConflictCode(await unreachable())).toBeNull()
    expect(draftConflictCode(await timedOut())).toBeNull()
    expect(draftConflictCode(undefined)).toBeNull()
  })
})

describe('isInvalidTokenError', () => {
  it('is true for a 401 only', async () => {
    expect(isInvalidTokenError(await refusal(401))).toBe(true)
    expect(isInvalidTokenError(await refusal(403))).toBe(false)
    expect(isInvalidTokenError(await refusal(404))).toBe(false)
    expect(isInvalidTokenError(await unreachable())).toBe(false)
    expect(isInvalidTokenError(await timedOut())).toBe(false)
    expect(isInvalidTokenError(undefined)).toBe(false)
  })
})

describe('describeRequestError', () => {
  it('gives the status, the server’s code and its message', async () => {
    expect(describeRequestError(await refusal(409, { code: 'draft_exists', message: 'Already in progress' }))).toBe(
      '409 · draft_exists · Already in progress',
    )
    expect(describeRequestError(await refusal(500))).toBe('500 · Something went wrong. Please try again.')
  })

  it('says timeout or network when no answer came back', async () => {
    expect(describeRequestError(await timedOut())).toBe(`timeout · ${TIMEOUT_MESSAGE}`)
    expect(describeRequestError(await unreachable())).toBe(`network · ${NETWORK_MESSAGE}`)
  })

  it('reads anything else as network, with its message', () => {
    expect(describeRequestError(new Error('Local problem'))).toBe('network · Local problem')
    expect(describeRequestError(undefined)).toBe('network · unknown error')
  })
})

describe('the draft retry policy', () => {
  it('repeats a request that got no answer, or a 5xx', async () => {
    expect(isRetryable(await unreachable())).toBe(true)
    expect(isRetryable(await timedOut())).toBe(true)
    expect(isRetryable(await refusal(500))).toBe(true)
    expect(isRetryable(await refusal(503))).toBe(true)
    // Not a request failure at all: repeated as before.
    expect(isRetryable(new Error('Local problem'))).toBe(true)
  })

  it('does not repeat a 4xx', async () => {
    for (const status of [400, 401, 404, 408, 409, 413, 429]) {
      expect(isRetryable(await refusal(status)), String(status)).toBe(false)
    }
  })

  it('treats a 4xx upload refusal as permanent, except 408 and 429', async () => {
    for (const status of [400, 401, 404, 409, 413, 415]) {
      expect(isPermanentUploadFailure(await refusal(status)), String(status)).toBe(true)
    }
    expect(isPermanentUploadFailure(await refusal(408))).toBe(false)
    expect(isPermanentUploadFailure(await refusal(429))).toBe(false)
  })

  it('treats a 5xx, a timeout or an unreachable server as transient for an upload', async () => {
    expect(isPermanentUploadFailure(await refusal(500))).toBe(false)
    expect(isPermanentUploadFailure(await refusal(503))).toBe(false)
    expect(isPermanentUploadFailure(await timedOut())).toBe(false)
    expect(isPermanentUploadFailure(await unreachable())).toBe(false)
    expect(isPermanentUploadFailure(new Error('Local problem'))).toBe(false)
  })
})

describe('the AI check failure classifier', () => {
  it('reads no answer (timeout or unreachable) as timeout', async () => {
    expect(aiFailureReason({ status: 0, code: 'timeout' })).toBe('timeout')
    expect(aiFailureReason(await timedOut())).toBe('timeout')
    expect(aiFailureReason(await unreachable())).toBe('timeout')
  })

  it('reads a 504 as timeout', async () => {
    expect(aiFailureReason(await refusal(504))).toBe('timeout')
  })

  it('reads a 401 as an invalid token', async () => {
    expect(aiFailureReason(await refusal(401))).toBe('invalid_token')
  })

  it('reads the server’s codes', async () => {
    expect(aiFailureReason(await refusal(503, { code: 'provider_unavailable' }))).toBe('provider_unavailable')
    expect(aiFailureReason(await refusal(429, { code: 'quota_exceeded' }))).toBe('quota_exceeded')
    expect(aiFailureReason(await refusal(400, { code: 'file_too_large' }))).toBe('file_too_large')
    expect(aiFailureReason(await refusal(502, { code: 'timeout' }))).toBe('timeout')
  })

  it('reads 413 and 429 without a code, and anything else as failed', async () => {
    expect(aiFailureReason(await refusal(413))).toBe('file_too_large')
    expect(aiFailureReason(await refusal(429))).toBe('quota_exceeded')
    expect(aiFailureReason(await refusal(500))).toBe('failed')
    expect(aiFailureReason(await refusal(400, { code: 'bad_doc_type' }))).toBe('failed')
  })

  it('hides AI features on a 503 without a code, ai_unavailable or ai_insights_off', async () => {
    expect(isAiUnavailable(await refusal(503))).toBe(true)
    expect(isAiUnavailable(await refusal(503, { code: 'ai_unavailable' }))).toBe(true)
    expect(isAiUnavailable(await refusal(503, { code: 'ai_insights_off' }))).toBe(true)
    expect(isAiUnavailable(await refusal(503, { code: 'provider_unavailable' }))).toBe(false)
    expect(isAiUnavailable(await refusal(500))).toBe(false)
    expect(isAiUnavailable(await timedOut())).toBe(false)
    expect(isAiUnavailable(await unreachable())).toBe(false)
  })
})

describe('extractApiError (submit, match, consent code)', () => {
  it('shows the server’s message', async () => {
    expect(extractApiError(await refusal(422, { message: 'Your email is not confirmed.' }))).toBe('Your email is not confirmed.')
  })

  it('says something went wrong when the server answered without a message', async () => {
    expect(extractApiError(await refusal(500))).toBe('Something went wrong. Please try again.')
    expect(extractApiError(await refusal(404))).toBe('Something went wrong. Please try again.')
  })

  it('says the server could not be reached when no answer came back', async () => {
    const unreachableMessage = 'We could not reach the server. Check your connection and try again.'
    expect(extractApiError(await unreachable())).toBe(unreachableMessage)
    expect(extractApiError(await timedOut())).toBe(unreachableMessage)
    expect(extractApiError(new Error('Local problem'))).toBe(unreachableMessage)
  })
})
