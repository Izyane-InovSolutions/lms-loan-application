import { describe, expect, it } from 'vitest'
import { createQueryClient } from '../src/shared/api/queryClient.js'

const defaults = () => createQueryClient().getDefaultOptions()

describe('query client', () => {
  it('does not refetch on window focus', () => {
    expect(defaults().queries.refetchOnWindowFocus).toBe(false)
  })

  it('does not refetch on reconnect (forms keep their edits)', () => {
    expect(defaults().queries.refetchOnReconnect).toBe(false)
  })

  it('retries a failed read at most once, and never a 4xx', () => {
    const { retry } = defaults().queries
    expect(retry(0, { status: 500 })).toBe(true)
    expect(retry(1, { status: 500 })).toBe(false)
    expect(retry(0, { status: 404 })).toBe(false)
  })

  it('does not retry mutations', () => {
    expect(defaults().mutations.retry).toBe(false)
  })
})
