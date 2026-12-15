import { useMutation, useQuery } from '@tanstack/react-query'
import { api } from '@/shared/api/client'

export const keys = {
  passwordToken: (token) => ['auth', 'passwordToken', token],
}

// The session itself (who is signed in, plus the workspace's roles, stages and workflow) is loaded by
// AuthProvider with these plain functions rather than a query: it is refreshed by hand after every
// sign-in, sign-out and role change, and the app must never flash or lose the signed-in state
// because a refresh failed.

/** Resolves to { user, demoEnabled, features }; user is null when nobody is signed in. */
export const fetchMe = () => api('/auth/me')
/** The workspace's roles; empty when they can't be read. */
export const fetchRoles = () => api('/roles').then((data) => data.roles)
export const fetchStages = () => api('/stages')
/** The published workflow and older versions still in use: pipeline columns, queues. */
export const fetchWorkflow = () => api('/workflow')

/** Resolves to { user } or { twoFactorRequired, challenge }. */
export const login = (email, password) => api('/auth/login', { method: 'POST', body: { email, password } })
export const verifyLogin = (challenge, code) => api('/auth/login/verify', { method: 'POST', body: { challenge, code } })
export const demoLogin = (role) => api('/auth/demo', { method: 'POST', body: { role } })
export const logout = () => api('/auth/logout', { method: 'POST' })

/** Resolves to { message }. */
export const useForgotPassword = () => useMutation({ mutationFn: (email) => api('/auth/password/forgot', { method: 'POST', body: { email } }) })

/** What an invitation or reset link is for; resolves to { purpose, name, email, role }. Never cached: a link works once. */
export function usePasswordToken(token) {
  return useQuery({
    queryKey: keys.passwordToken(token),
    queryFn: ({ signal }) => api(`/auth/password/token?token=${encodeURIComponent(token)}`, { signal }),
    staleTime: 0,
    gcTime: 0,
    retry: false,
    refetchOnReconnect: false,
  })
}

/** Resolves to { twoFactorRequired, challenge } or the session that started. */
export const useSetPassword = () => useMutation({ mutationFn: ({ token, password }) => api('/auth/password/set', { method: 'POST', body: { token, password } }) })
