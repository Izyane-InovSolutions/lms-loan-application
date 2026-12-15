/*
 * Server data in the query cache belongs to whoever was signed in when it was read: many keys
 * (['cases', 'applications', q], ['notifications', 'list'], …) don't name the user. So the cache
 * is emptied whenever the signed-in person changes — sign-in, sign-out, a demo role switch, an
 * expired session — before the next person's pages render.
 */

const keyOf = (user) => (user ? `${user.id}:${user.role}` : null)

/**
 * True when `next` is not the same signed-in identity as `prev`: another account, signing in or
 * out, or the same account in another role (permissions differ, so does what the server returns).
 */
export function identityChanged(prev, next) {
  return keyOf(prev) !== keyOf(next)
}

// Who each query client last held data for. Kept beside the client rather than in AuthProvider's
// state so a remount of the staff workspace (leaving /admin and coming back) compares with the
// person the cache was filled for.
const holder = new WeakMap()

/** Empties the cache (signing out). The next person to sign in counts as a change. */
export function forgetServerData(queryClient) {
  holder.set(queryClient, null)
  queryClient.clear()
}

/** Empties the cache if `user` (null when nobody is signed in) is not who it was filled for; true if it did. */
export function forgetServerDataIfUserChanged(queryClient, user) {
  const changed = identityChanged(holder.get(queryClient) ?? null, user)
  if (changed) forgetServerData(queryClient)
  holder.set(queryClient, user ? { id: user.id, role: user.role } : null)
  return changed
}
