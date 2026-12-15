/**
 * Client for the backend. The session travels as an httpOnly cookie, so there is no token
 * to store or attach — requests just need to stay same-origin. Pass `token` for the few
 * endpoints that use a bearer token, `base` for paths outside /api/v1, and `timeout` (ms)
 * to give up on a request the server never answers.
 *
 * Failures throw an Error carrying `status` (0 for network and timeout), the server's
 * `code` ("invalid_token", "email_taken", … or "network" / "timeout"), `errors` and the
 * parsed body as `data`, so callers can branch on the reason and show `message` as-is.
 * A caller's own abort rethrows the AbortError unchanged.
 */
export async function api(path, { method = 'GET', body, signal, timeout, token, base = '/api/v1', headers } = {}) {
  const isForm = typeof FormData !== 'undefined' && body instanceof FormData
  const allHeaders = { ...headers }
  if (body !== undefined && !isForm) allHeaders['Content-Type'] = 'application/json'
  if (token) allHeaders.Authorization = `Bearer ${token}`

  // One local controller, aborted by the caller's signal or by our timer. (AbortSignal.any is
  // missing from Safari before 17.4.)
  const controller = new AbortController()
  let timedOut = false
  let timer
  const onCallerAbort = () => controller.abort()
  if (signal) {
    if (signal.aborted) controller.abort()
    else signal.addEventListener('abort', onCallerAbort)
  }
  if (timeout) {
    timer = setTimeout(() => {
      timedOut = true
      controller.abort()
    }, timeout)
  }
  const abortError = (error) =>
    timedOut && !signal?.aborted
      ? Object.assign(new Error('The server took too long to respond. Please try again.'), { status: 0, code: 'timeout' })
      : error
  const cleanup = () => {
    clearTimeout(timer)
    signal?.removeEventListener('abort', onCallerAbort)
  }

  try {
    let response
    try {
      response = await fetch(`${base}${path}`, {
        method,
        credentials: 'same-origin',
        signal: controller.signal,
        headers: Object.keys(allHeaders).length ? allHeaders : undefined,
        body: body === undefined ? undefined : isForm ? body : JSON.stringify(body),
      })
    } catch (error) {
      if (error.name === 'AbortError') throw abortError(error)
      throw Object.assign(new Error('We couldn’t reach the server. Check your connection and try again.'), {
        status: 0,
        code: 'network',
      })
    }

    // A timeout or abort while the body is still arriving must not read as an empty body.
    const data = await response.json().catch((error) => {
      if (controller.signal.aborted) throw abortError(error)
      return {}
    })
    if (!response.ok) {
      throw Object.assign(new Error(data.message || 'Something went wrong. Please try again.'), {
        status: response.status,
        code: data.code,
        // Field-by-field messages, where the server gives them (invalid_terms).
        errors: data.errors,
        data,
      })
    }
    return data
  } finally {
    cleanup()
  }
}

/** Builds a query string from an object, skipping empty values. */
export const toQuery = (params) => {
  const search = new URLSearchParams()
  Object.entries(params).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== '' && value !== 'all') search.set(key, value)
  })
  const encoded = search.toString()
  return encoded ? `?${encoded}` : ''
}
