import { describe, expect, it } from 'vitest'
import { QueryClient } from '@tanstack/react-query'
import { forgetServerData, forgetServerDataIfUserChanged, identityChanged } from '../src/features/auth/identity.js'

const ada = { id: 'u-1', role: 'admin', name: 'Ada' }
const ben = { id: 'u-2', role: 'loan_officer', name: 'Ben' }

describe('identityChanged', () => {
  it('is false for the same person in the same role, even with other fields refreshed', () => {
    expect(identityChanged(ada, { ...ada, name: 'Ada L.' })).toBe(false)
    expect(identityChanged(null, null)).toBe(false)
    expect(identityChanged(undefined, null)).toBe(false)
  })

  it('is true when someone else signs in', () => {
    expect(identityChanged(ada, ben)).toBe(true)
  })

  it('is true on signing in and on signing out', () => {
    expect(identityChanged(null, ada)).toBe(true)
    expect(identityChanged(ada, null)).toBe(true)
  })

  it('is true when the same account changes role (a demo switch)', () => {
    expect(identityChanged(ada, { ...ada, role: 'loan_officer' })).toBe(true)
  })
})

describe('forgetting the previous user’s server data', () => {
  const cached = (client) => client.getQueryCache().getAll().length

  it('forgetServerData empties every cached query', () => {
    const client = new QueryClient()
    client.setQueryData(['cases', 'applications', ''], { applications: [1, 2] })
    client.setQueryData(['notifications', 'list'], { items: [] })
    forgetServerData(client)
    expect(cached(client)).toBe(0)
    expect(client.getQueryData(['cases', 'applications', ''])).toBeUndefined()
  })

  it('clears only when the signed-in user changes, per client', () => {
    const client = new QueryClient()
    client.setQueryData(['apply', 'legal'], { terms: {} })
    expect(forgetServerDataIfUserChanged(client, ada)).toBe(true) // nobody → Ada
    expect(cached(client)).toBe(0)

    client.setQueryData(['cases', 'drafts'], ['Ada’s draft'])
    expect(forgetServerDataIfUserChanged(client, { ...ada })).toBe(false) // Ada again (a refresh, a remount)
    expect(client.getQueryData(['cases', 'drafts'])).toEqual(['Ada’s draft'])

    expect(forgetServerDataIfUserChanged(client, ben)).toBe(true) // Ada → Ben
    expect(client.getQueryData(['cases', 'drafts'])).toBeUndefined()

    client.setQueryData(['team', 'sessions'], ['Ben’s sessions'])
    expect(forgetServerDataIfUserChanged(client, null)).toBe(true) // Ben → nobody (expired session)
    expect(cached(client)).toBe(0)

    // Another client keeps its own record.
    const other = new QueryClient()
    other.setQueryData(['x'], 1)
    expect(forgetServerDataIfUserChanged(other, null)).toBe(false)
    expect(other.getQueryData(['x'])).toBe(1)
  })

  it('after an explicit sign-out the next user counts as a change', () => {
    const client = new QueryClient()
    forgetServerDataIfUserChanged(client, ada)
    forgetServerData(client)
    client.setQueryData(['x'], 1)
    expect(forgetServerDataIfUserChanged(client, ada)).toBe(true)
    expect(client.getQueryData(['x'])).toBeUndefined()
  })
})
