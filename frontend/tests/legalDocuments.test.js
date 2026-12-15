import { afterEach, describe, expect, it } from 'vitest'
import { QueryClient, QueryObserver } from '@tanstack/react-query'
import { keys, legalDocumentsQuery, legalDocumentsState } from '../src/features/apply/api/queries.js'

// The terms dialog (TermsModal) is a consent screen: each time it opens it must read the terms
// afresh and show "Loading…" (Accept disabled) until they arrive, never the copy from last time.

let reads = 0
const documents = () => ({ terms: { title: 'Terms', body: `v${reads}` }, privacy: { title: 'Privacy', body: 'p' } })
// The real options, with the two GETs replaced by a counter.
const options = (open) => ({ ...legalDocumentsQuery(open), queryFn: async () => (reads++, documents()) })
const settle = () => new Promise((resolve) => setTimeout(resolve, 5))

let unsubscribe = () => {}
afterEach(() => {
  unsubscribe()
  reads = 0
})

describe('the terms dialog’s read', () => {
  it('shows “Loading…”, not the earlier copy, while a reopened dialog reads again', async () => {
    const client = new QueryClient()
    const observer = new QueryObserver(client, options(true)) // opened
    unsubscribe = observer.subscribe(() => {})
    await settle()
    expect(legalDocumentsState(observer.getCurrentResult()).status).toBe('ready')

    observer.setOptions(options(false)) // closed: TermsModal stays mounted, so the hook keeps observing
    await settle()
    observer.setOptions(options(true)) // reopened
    expect(observer.getCurrentResult().isFetching).toBe(true)
    expect(legalDocumentsState(observer.getCurrentResult())).toEqual({ status: 'loading' })

    await settle()
    expect(reads).toBe(2)
    expect(legalDocumentsState(observer.getCurrentResult())).toMatchObject({ status: 'ready', terms: { body: 'v2' } }) // the second read's copy
  })

  it('keeps no copy once nothing shows it', async () => {
    const client = new QueryClient()
    const observer = new QueryObserver(client, options(true))
    unsubscribe = observer.subscribe(() => {})
    await settle()
    expect(client.getQueryData(keys.legal)).toBeDefined()
    unsubscribe()
    await settle()
    expect(client.getQueryData(keys.legal)).toBeUndefined()
  })

  it('still reports a failure once the read has ended', () => {
    expect(legalDocumentsState({ isError: true, isFetching: false })).toEqual({ status: 'error' })
    expect(legalDocumentsState({ isError: true, isFetching: true })).toEqual({ status: 'loading' })
  })
})
