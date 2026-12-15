/**
 * One-line description of a failed request (src/shared/api/client.js) for the console: the
 * status (or "timeout" / "network" when no answer came back), the server's reason code and its
 * message. Full error objects dump the stack, which buries the one fact worth reading.
 */
export const describeRequestError = (error) => {
  const status = error?.status || (error?.code === 'timeout' ? 'timeout' : 'network')
  const code = error?.data?.code
  const message = error?.data?.message || error?.message || 'unknown error'
  return [status, code, message].filter(Boolean).join(' · ')
}

/** The draft token the request carried is unknown to the server (expired or lost). */
export const isInvalidTokenError = (error) => error?.status === 401
