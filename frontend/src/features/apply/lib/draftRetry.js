// When the application draft is saved and how its requests are repeated (useApplicationDraft):
// the save debounces, which failures are worth retrying, the upload backoff, and the serial runner.

export const LOCAL_SAVE_DEBOUNCE_MS = 800
export const REMOTE_SAVE_DEBOUNCE_MS = 5000
const RETRY_DELAYS_MS = [1000, 3000]
const UPLOAD_BACKOFF_BASE_MS = 30 * 1000
const UPLOAD_BACKOFF_MAX_MS = 5 * 60 * 1000

// No status at all means the request never got an answer (offline, DNS, timeout) —
// the transient case worth repeating. A 4xx is a verdict on this specific request
// (file too large, bad token, no draft) and will fail identically however often it
// is sent, so repeating it just triples the noise and delays the error the applicant
// needs to see.
const isRetryable = (error) => {
  const status = error?.response?.status
  return status === undefined || status >= 500
}

// Same verdict for a document, minus the statuses that mean "not now" rather than "no".
// 401 is handled before this is asked (the token is recovered and the file re-sent).
export const isPermanentUploadFailure = (error) => {
  const status = error?.response?.status
  return status !== undefined && status >= 400 && status < 500 && status !== 408 && status !== 429
}

/** How long to wait before re-sending a document after its `attempts`-th transient failure. */
export const uploadRetryDelay = (attempts) =>
  Math.min(UPLOAD_BACKOFF_BASE_MS * 2 ** Math.max(0, attempts - 1), UPLOAD_BACKOFF_MAX_MS)

// Upstash is reached over HTTP, so a cold start, rate limit or dropped connection
// fails the whole write rather than queueing it. Retrying twice turns the common
// transient case back into a successful sync instead of a missing server copy.
export const withRetry = async (operation) => {
  for (let attempt = 0; ; attempt += 1) {
    try {
      return await operation()
    } catch (error) {
      if (attempt >= RETRY_DELAYS_MS.length || !isRetryable(error)) throw error
      await new Promise((resolve) => setTimeout(resolve, RETRY_DELAYS_MS[attempt]))
    }
  }
}

/**
 * Runs `run` one call at a time. A call made while one is in flight gets a single
 * trailing run, shared by every caller that asked in the meantime and started only once
 * the current one settles — so it reads the newest state, and a caller awaiting it gets
 * a result that includes what they had when they asked.
 *
 * Draft saves need this: the step checkpoint, the debounce and Submit could all overlap,
 * a retried older payload could land after a newer one, and two saves without a token
 * would each POST and mint a token of their own.
 */
export function createSerialRunner(run) {
  let inflight = null
  let queued = null
  const start = () => {
    const current = new Promise((resolve) => resolve(run())).finally(() => {
      if (inflight === current) inflight = null
    })
    inflight = current
    return current
  }
  return () => {
    // Checked first: between the running call settling and the queued one starting,
    // `inflight` is already clear, and starting a third here would run two at once.
    if (queued) return queued
    if (!inflight) return start()
    queued = inflight
      .catch(() => {})
      .then(() => {
        queued = null
        return start()
      })
    return queued
  }
}
