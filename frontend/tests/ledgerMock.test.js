import { describe, expect, it } from 'vitest'
import { MOCK_CONNECTIONS, MOCK_JOURNALS, MOCK_POSTING_RULES, connectionGaps, journalSummary, mockTestResult, newConnection, ruleProblem } from '../src/features/settings/lib/ledgerMock.js'

describe('ledger connections (sample data)', () => {
  it('flags posting rules that cannot balance, and ignores rules switched off', () => {
    expect(ruleProblem({ enabled: true, debit: '1200', credit: '1010' })).toBe('')
    expect(ruleProblem({ enabled: true, debit: '1200', credit: '' })).toMatch(/both/)
    expect(ruleProblem({ enabled: true, debit: '1200', credit: '1200' })).toMatch(/differ/)
    expect(ruleProblem({ enabled: false, debit: '', credit: '' })).toBe('')
    expect(MOCK_POSTING_RULES.map(ruleProblem).every((problem) => !problem)).toBe(true)
  })

  it('lists what a connection lacks, accepting only https addresses', () => {
    expect(connectionGaps(newConnection())).toEqual(['name', 'an https address', 'company code', 'client ID', 'client secret'])
    expect(connectionGaps(MOCK_CONNECTIONS[0])).toEqual([])
    expect(connectionGaps({ ...MOCK_CONNECTIONS[0], baseUrl: 'http://ledger.example' })).toEqual(['an https address'])
    expect(connectionGaps({ ...MOCK_CONNECTIONS[2], clientSecret: 'typed now' })).toEqual([])
  })

  it('sums postings per connection and overall', () => {
    expect(journalSummary(MOCK_JOURNALS, 'gl-copperbelt')).toEqual({ posted: 1, pending: 0, failed: 2, postedAmount: 18000 })
    const all = journalSummary(MOCK_JOURNALS)
    expect(all.posted + all.pending + all.failed).toBe(MOCK_JOURNALS.length)
  })

  it('answers a test as the ledger would', () => {
    expect(mockTestResult(MOCK_CONNECTIONS[0]).ok).toBe(true)
    expect(mockTestResult(newConnection())).toEqual({ ok: false, message: expect.stringMatching(/^Missing name/) })
    // The sample Copperbelt token has expired until a new secret is typed.
    const copperbelt = MOCK_CONNECTIONS[1]
    expect(mockTestResult(copperbelt)).toEqual({ ok: false, message: copperbelt.lastError })
    expect(mockTestResult({ ...copperbelt, clientSecret: 'new token' }).ok).toBe(true)
  })
})
