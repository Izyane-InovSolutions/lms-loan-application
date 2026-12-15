import React, { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { demoLogin, fetchMe, fetchRoles, fetchStages, fetchWorkflow, login, logout, verifyLogin } from './api.js'
import { isStaffRole, registerRoles } from '@/domain/roles'
import { registerStatusLabels } from '@/domain/applications'
import { DEFAULT_STAGES_CONFIG } from '@/domain/stages'
import { forgetServerData, forgetServerDataIfUserChanged } from './identity.js'

const AuthContext = createContext(null)

/**
 * Who is signed in, with their role's permissions (`user.permissions`). Loaded once from
 * /auth/me and refreshed after anything that changes the session (sign-in, sign-out,
 * demo role switch) or the roles themselves (Team → Roles).
 *
 * For staff, the workspace's roles and processing stages load too, so custom role names
 * and renamed statuses show wherever roleLabel() and statusLabel() are used.
 *
 * The query cache is emptied whenever the signed-in person (or their role) changes, and on
 * sign-out, so nobody sees what was read for the previous person (identity.js).
 */
export function AuthProvider({ children }) {
  const queryClient = useQueryClient()
  const [state, setState] = useState({ status: 'loading', user: null, demoEnabled: false, features: {}, roles: [], stages: DEFAULT_STAGES_CONFIG, requireAcceptance: true, workflow: null })

  const refresh = useCallback(async () => {
    try {
      const { user, demoEnabled, features = {} } = await fetchMe()
      let roles = []
      let flow = { stages: DEFAULT_STAGES_CONFIG, requireAcceptance: true }
      let workflow = null
      if (user && isStaffRole(user.role)) {
        const [loadedRoles, loadedFlow, loadedWorkflow] = await Promise.all([
          fetchRoles().catch(() => []),
          fetchStages().catch(() => flow),
          // The published workflow and older versions still in use: pipeline columns, queues.
          fetchWorkflow().catch(() => null),
        ])
        roles = loadedRoles
        flow = loadedFlow
        workflow = loadedWorkflow
        registerRoles(roles)
        registerStatusLabels(flow.stages.labels)
      }
      forgetServerDataIfUserChanged(queryClient, user)
      setState({ status: user ? 'signed-in' : 'signed-out', user, demoEnabled, features, roles, stages: flow.stages, requireAcceptance: flow.requireAcceptance, workflow })
      return user
    } catch {
      forgetServerDataIfUserChanged(queryClient, null)
      setState((prev) => ({ ...prev, status: 'signed-out', user: null }))
      return null
    }
  }, [queryClient])

  useEffect(() => {
    refresh()
  }, [refresh])

  /** Returns the user, or { twoFactorRequired, challenge } when a code is needed next. */
  const signIn = useCallback(async (email, password) => {
    const result = await login(email, password)
    if (result.twoFactorRequired) return result
    await refresh()
    return result.user
  }, [refresh])

  const verifyTwoFactor = useCallback(async (challenge, code) => {
    const result = await verifyLogin(challenge, code)
    await refresh()
    return result
  }, [refresh])

  const signInAsDemo = useCallback(async (role) => {
    await demoLogin(role)
    return refresh()
  }, [refresh])

  // After setting a password: the server has started a session; load the full profile.
  const acceptSession = useCallback(() => refresh(), [refresh])

  const signOut = useCallback(async () => {
    await logout().catch(() => {})
    forgetServerData(queryClient)
    setState((prev) => ({ ...prev, status: 'signed-out', user: null }))
  }, [queryClient])

  const value = useMemo(
    () => ({ ...state, refresh, signIn, verifyTwoFactor, signInAsDemo, acceptSession, signOut }),
    [state, refresh, signIn, verifyTwoFactor, signInAsDemo, acceptSession, signOut]
  )
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

export const useAuth = () => {
  const context = useContext(AuthContext)
  if (!context) throw new Error('useAuth must be used inside <AuthProvider>')
  return context
}
