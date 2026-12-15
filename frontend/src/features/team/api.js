import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, toQuery } from '@/shared/api/client'
import { useSettings } from '@/features/settings'

export const keys = {
  roles: ['team', 'roles'],
  users: (filters) => ['team', 'users', filters],
  usersAll: ['team', 'users'],
  managers: ['team', 'managers'],
  partners: ['team', 'partners'],
  branchesFallback: ['team', 'branchesFallback'],
  preferences: ['team', 'preferences'],
  sessions: ['team', 'sessions'],
}

// ---- roles ----

/** Every role and the deleted built-in ones that can be restored; resolves to { roles, removed }. */
export function useRoles() {
  return useQuery({
    queryKey: keys.roles,
    queryFn: ({ signal }) => api('/roles', { signal }),
    staleTime: 0,
  })
}

/** A role change reloads the list; the promise a mutation returns waits for that, so callers can await a fresh list. */
function useRolesChange(request) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: request,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: keys.roles, exact: true }),
  })
}

export const useRestoreRole = () => useRolesChange((key) => api(`/roles/${key}/restore`, { method: 'POST' }))
export const useSaveRole = () => useRolesChange(({ key, body }) => api(`/roles/${key}`, { method: 'PATCH', body }))
export const useResetRole = () => useRolesChange((key) => api(`/roles/${key}/reset`, { method: 'POST' }))
export const useDeleteRole = () => useRolesChange((key) => api(`/roles/${key}`, { method: 'DELETE' }))
/** Resolves to { role }. */
export const useCreateRole = () => useRolesChange((body) => api('/roles', { method: 'POST', body }))

// ---- users ----

/** The people matching the filters; resolves to { users }. The previous list stays up while the next loads. */
export function useUsers({ role, status, q }) {
  return useQuery({
    queryKey: keys.users({ role, status, q }),
    queryFn: ({ signal }) => api(`/users${toQuery({ role, status, q })}`, { signal }),
    staleTime: 0,
    placeholderData: keepPreviousData,
  })
}

/** Who a partner-less agent can report to. */
export function useManagers(enabled) {
  const query = useQuery({
    queryKey: keys.managers,
    queryFn: ({ signal }) => api('/users/managers', { signal }),
    enabled,
    staleTime: 0,
  })
  return query.data?.managers ?? NONE
}

/** The MoU partners, for linking a partner's staff member to theirs; empty when they can't be loaded. */
export function usePartners(enabled) {
  const query = useQuery({
    queryKey: keys.partners,
    queryFn: ({ signal }) => api('/partners', { signal }),
    enabled,
  })
  return query.data?.partners ?? NONE
}

/**
 * Every branch, retired ones too (their staff keep the name): Settings has them all, and when the
 * person may not read Settings the public list of active ones does. Empty when neither loads.
 */
export function useBranches() {
  const settings = useSettings()
  const fallback = useQuery({
    queryKey: keys.branchesFallback,
    queryFn: ({ signal }) => api('/products', { signal }),
    enabled: settings.isError,
  })
  if (settings.data) return settings.data.settings?.branches?.list || NONE
  return fallback.data?.branches || NONE
}

const NONE = []

/** After any change to a person, the lists of people and of possible managers load again. */
function useUsersChange(request) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: request,
    onSuccess: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: keys.usersAll }),
        queryClient.invalidateQueries({ queryKey: keys.managers, exact: true }),
      ]),
  })
}

/** Resolves to { user, emailed, inviteUrl }. */
export const useInviteUser = () => useUsersChange((body) => api('/users', { method: 'POST', body }))
export const useUpdateUser = () => useUsersChange(({ id, body }) => api(`/users/${id}`, { method: 'PATCH', body }))
export const useDeleteUser = () => useUsersChange((id) => api(`/users/${id}`, { method: 'DELETE' }))

/** Sends an invitation again or a password reset; resolves to { emailed, purpose, inviteUrl }. Changes nothing listed. */
export const useSendPasswordLink = () => useMutation({ mutationFn: (id) => api(`/users/${id}/password-link`, { method: 'POST' }) })

// ---- the signed-in person's own account (Profile) ----

/** Email preference for notifications. The caller refreshes the signed-in user, which carries it. */
export const useSetEmailPreference = () => useMutation({ mutationFn: (email) => api('/me/preferences', { method: 'PUT', body: { email } }) })

/** Resolves to { secret, otpauthUrl }. */
export const useStartTwoFactor = () => useMutation({ mutationFn: () => api('/auth/2fa/setup', { method: 'POST' }) })
/** Resolves to { recoveryCodes }. */
export const useEnableTwoFactor = () => useMutation({ mutationFn: (code) => api('/auth/2fa/enable', { method: 'POST', body: { code } }) })
export const useDisableTwoFactor = () => useMutation({ mutationFn: (body) => api('/auth/2fa/disable', { method: 'POST', body }) })

/** The browsers the person is signed in on; resolves to { sessions }. */
export function useSessions() {
  return useQuery({
    queryKey: keys.sessions,
    queryFn: ({ signal }) => api('/auth/sessions', { signal }),
    staleTime: 0,
  })
}

/** Signs out one session ({ id }) or the others ({ all: true }); resolves to { revoked }. */
export function useRevokeSessions() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body) => api('/auth/sessions/revoke', { method: 'POST', body }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: keys.sessions, exact: true }),
  })
}
