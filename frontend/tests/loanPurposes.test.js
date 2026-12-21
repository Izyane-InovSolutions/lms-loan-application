import { describe, expect, it } from 'vitest'
import { CLEARANCE, NORMAL, NO_PURPOSES, blankAccount, blankLoan, changePurpose, estimateBody, estimateProblem, purposeBody, purposeChoices, purposeErrors, purposeIsOpen, purposeSlots, settlesLoans } from '../src/domain/loanPurposes.js'
import { acceptsPhotos, readDocument, removePurposeEntry, writeDocument } from '../src/domain/documentSlots.js'
import { slotFromDraftPath } from '../src/domain/applications.js'
import { extractFiles, injectFiles } from '../src/features/apply/lib/fileTree.js'

const TODAY = '2026-12-16'
const entry = (key, settles, products = ['personal']) => ({ key, label: `The ${key}`, description: '', settles, products })
const CATALOG = {
  enabled: true,
  purposes: [
    entry(NORMAL, []),
    entry('INTERNAL_LOAN_BUYOUT', ['internal']),
    entry('EXTERNAL_LOAN_BUYOUT', ['external']),
    entry('BUYOUT_WITH_TOPUP', ['internal', 'external']),
    entry('LOAN_CONSOLIDATION', ['internal', 'external']),
    entry(CLEARANCE, []),
    entry('NON_PERFORMING_ACCOUNT_BUYOUT', ['non_performing'], ['business']),
  ],
  maximumLoans: 3,
  minimumConsolidation: 2,
  topUp: ['BUYOUT_WITH_TOPUP'],
  documents: { EXTERNAL_LOAN_BUYOUT: ['Account statement'] },
  clearanceLetters: { maximumFileKb: 2048, fileTypes: ['application/pdf'], validityDays: 90 },
}
const external = (changes = {}) => ({
  ...blankLoan('external'),
  institution: 'Zambezi Bank',
  accountReference: 'ZB-100200',
  contactPhone: '0211000000',
  originalAmount: '90,000',
  outstandingBalance: '64000.50',
  settlementAmount: '65000',
  monthlyRepayment: '3000',
  remainingTenure: '18',
  quotationIssuedOn: '2026-12-14',
  ...changes,
})
const account = (changes = {}) => ({ ...blankAccount(), institution: 'Kafue Finance', accountReference: '1064567579', hasLetter: 'no', ...changes })
const check = (purpose, changes = {}) => purposeErrors({ catalog: CATALOG, purpose, productId: 'personal', productName: 'Personal loan', documents: {}, ownLoans: null, today: TODAY, ...changes })

describe('which purposes are offered', () => {
  it('offers nothing where the feature is off or unknown, so the form is the ordinary one', () => {
    expect(purposeChoices(NO_PURPOSES, 'personal')).toEqual([])
    expect(purposeChoices({ ...CATALOG, enabled: false }, 'personal')).toEqual([])
    expect(purposeChoices(undefined, 'personal')).toEqual([])
    // Only a new loan is open to this one: there is nothing to choose.
    expect(purposeChoices(CATALOG, 'match-personal')).toEqual([])
    expect(purposeBody(undefined)).toBeUndefined()
    expect(purposeBody({ type: NORMAL, loans: [] })).toBeUndefined()
    expect(check(undefined)).toEqual({})
  })

  it('offers each loan its own purposes, and says when one chosen earlier no longer fits', () => {
    expect(purposeChoices(CATALOG, 'personal').map((choice) => choice.key)).not.toContain('NON_PERFORMING_ACCOUNT_BUYOUT')
    expect(purposeChoices(CATALOG, 'business').map((choice) => choice.key)).toEqual([NORMAL, 'NON_PERFORMING_ACCOUNT_BUYOUT'])
    const purpose = { type: 'EXTERNAL_LOAN_BUYOUT', loans: [external()] }
    expect(purposeIsOpen(CATALOG, purpose, 'business')).toBe(false)
    expect(Object.keys(check(purpose, { productId: 'business' }))).toEqual(['purpose.type'])
    expect(Object.keys(check(purpose, { catalog: NO_PURPOSES }))).toEqual(['purpose.type'])
    expect(settlesLoans(CATALOG, purpose)).toBe(true)
    expect(settlesLoans(CATALOG, { type: CLEARANCE })).toBe(false)
  })
})

describe('what the form asks for', () => {
  it('asks for every figure of another institution’s loan, its quotation and the purpose’s own documents', () => {
    const errors = check({ type: 'EXTERNAL_LOAN_BUYOUT', loans: [blankLoan('external')] })
    expect(Object.keys(errors)).toEqual([
      ...['institution', 'accountReference', 'contactPhone', 'originalAmount', 'outstandingBalance', 'monthlyRepayment', 'remainingTenure', 'settlementAmount', 'quotationIssuedOn'].map((field) => `purpose.loans.0.${field}`),
      'documents.buyout.0.quotation',
      'documents.buyout.0.support0',
    ])
    const documents = { buyout: [{ quotation: { name: 'q.pdf' }, support0: { name: 's.pdf' } }] }
    expect(check({ type: 'EXTERNAL_LOAN_BUYOUT', loans: [external()] }, { documents })).toEqual({})
  })

  it('refuses an expired, future-dated or back-to-front quotation', () => {
    const one = (changes) => check({ type: 'BUYOUT_WITH_TOPUP', loans: [external(changes)] }, { documents: { buyout: [{ quotation: {} }] } })
    expect(one({ quotationExpiresOn: '2026-12-15' })['purpose.loans.0.quotationExpiresOn']).toMatch(/expired/)
    expect(one({ quotationIssuedOn: '2026-12-17' })['purpose.loans.0.quotationIssuedOn']).toMatch(/future/)
    expect(one({ quotationIssuedOn: TODAY, quotationExpiresOn: TODAY })).toEqual({})
    expect(one({ contactPhone: '', contactEmail: 'nobody' })['purpose.loans.0.contactEmail']).toMatch(/valid email/)
    expect(one({ settlementAmount: '0' })['purpose.loans.0.settlementAmount']).toBeTruthy()
    expect(one({ settlementAmount: '65000.505' })['purpose.loans.0.settlementAmount']).toBeTruthy()
  })

  it('keeps to the number of loans, and lists each loan once', () => {
    expect(check({ type: 'LOAN_CONSOLIDATION', loans: [{ kind: 'internal', loanId: 'a' }] })['purpose.loans']).toMatch(/at least 2/)
    expect(check({ type: 'INTERNAL_LOAN_BUYOUT', loans: [] })['purpose.loans']).toBeTruthy()
    expect(check({ type: 'LOAN_CONSOLIDATION', loans: ['a', 'b', 'c', 'd'].map((loanId) => ({ kind: 'internal', loanId })) })['purpose.loans']).toMatch(/up to 3/)
    const twice = check({ type: 'BUYOUT_WITH_TOPUP', loans: [external(), external({ institution: 'zambezi  bank', accountReference: 'zb 100200' })] })
    expect(twice['purpose.loans.1.accountReference']).toMatch(/already listed/)
  })

  it('refuses a loan of ours that another application settles, or that is gone', () => {
    const purpose = { type: 'INTERNAL_LOAN_BUYOUT', loans: [{ kind: 'internal', loanId: 'a' }] }
    expect(check(purpose)).toEqual({})
    expect(check(purpose, { ownLoans: [{ id: 'a', available: true }] })).toEqual({})
    expect(check(purpose, { ownLoans: [{ id: 'a', available: false, unavailableReason: 'Taken.' }] })).toEqual({ 'purpose.loans': 'Taken.' })
    expect(check(purpose, { ownLoans: [] })['purpose.loans']).toMatch(/no longer/)
  })

  it('asks for a clearance letter only from someone who has one', () => {
    expect(check({ type: CLEARANCE, accounts: [] })).toHaveProperty(['purpose.accounts'])
    expect(check({ type: CLEARANCE, accounts: [account()] })).toEqual({})
    expect(check({ type: CLEARANCE, accounts: [account({ hasLetter: '' })] })).toHaveProperty(['purpose.accounts.0.hasLetter'])
    expect(Object.keys(check({ type: CLEARANCE, accounts: [account({ hasLetter: 'yes', letterClearedOn: '2027-01-01' })] }))).toEqual([
      'purpose.accounts.0.letterReference',
      'purpose.accounts.0.letterIssuedOn',
      'purpose.accounts.0.letterClearedOn',
      'documents.npa.0.letter',
    ])
  })
})

describe('what is sent', () => {
  it('names a loan of ours without any figure, and another institution’s with what was typed', () => {
    expect(purposeBody({ type: 'BUYOUT_WITH_TOPUP', loans: [{ kind: 'internal', loanId: 'a', settlementAmount: '1' }, external({ contactName: ' Desk ' })] })).toEqual({
      type: 'BUYOUT_WITH_TOPUP',
      loans: [
        { kind: 'internal', loanId: 'a' },
        {
          kind: 'external',
          institution: 'Zambezi Bank',
          accountReference: 'ZB-100200',
          contact: { name: 'Desk', phone: '0211000000' },
          originalAmount: 90000,
          outstandingBalance: 64000.5,
          settlementAmount: 65000,
          monthlyRepayment: 3000,
          remainingTenure: 18,
          quotationIssuedOn: '2026-12-14',
        },
      ],
    })
  })

  it('sends a letter only where there is one, from the account’s institution unless another issued it', () => {
    const letter = { hasLetter: 'yes', letterReference: 'KF/88', letterIssuedOn: '2026-12-10', letterClearedOn: '2026-12-01' }
    const { accounts } = purposeBody({ type: CLEARANCE, accounts: [account({ letterReference: 'left over' }), account(letter), account({ ...letter, letterIssuer: 'Kafue Recoveries' })] })
    expect(accounts[0]).toEqual({ institution: 'Kafue Finance', accountReference: '1064567579' })
    expect(accounts[1].letter).toEqual({ issuer: 'Kafue Finance', referenceNo: 'KF/88', issuedOn: '2026-12-10', clearedOn: '2026-12-01' })
    expect(accounts[2].letter.issuer).toBe('Kafue Recoveries')
  })

  it('asks for an estimate from what is filled in so far, without account numbers or contacts', () => {
    const body = estimateBody({ purpose: { type: 'EXTERNAL_LOAN_BUYOUT', loans: [external({ settlementAmount: '' })] }, productId: 'personal', amount: 70000, tenure: 24, income: '25000', commitments: '' })
    expect(body.loans).toEqual([{ kind: 'external', institution: 'Zambezi Bank', settlementAmount: null, monthlyRepayment: 3000 }])
    expect(JSON.stringify(body)).not.toContain('ZB-100200')
  })
})

describe('the server’s estimate decides', () => {
  const view = (passes, reason = null) => ({ passes, reason, commitments: 0, budget: 0 })
  const ready = (changes = {}) => ({ status: 'ready', data: { problem: null, affordability: { current: view(false, 'Too much.'), projected: view(true), applied: 'projected' }, ...changes } })

  it('stops on a problem or on the affordability the policy applies, and on no answer', () => {
    expect(estimateProblem(ready())).toBeNull()
    expect(estimateProblem(ready({ affordability: { current: view(false, 'Too much.'), projected: view(true), applied: 'current' } }))).toBe('Too much.')
    expect(estimateProblem(ready({ problem: { code: 'settlement_shortfall', message: 'Not enough.' } }))).toBe('Not enough.')
    expect(estimateProblem(ready({ netPayable: 2600, problem: { code: 'settlement_surplus', message: 'Lend less.' } }))).toMatch(/^This is K2,600 more than your loans/)
    expect(estimateProblem({ status: 'loading', data: ready().data })).toMatch(/still working/)
    expect(estimateProblem({ status: 'error', message: 'Offline.' })).toBe('Offline.')
    expect(estimateProblem(undefined)).toMatch(/still working/)
  })
})

describe('files of the loans being settled', () => {
  const file = (name) => ({ name })

  it('keeps each loan’s files with it when another is taken off', () => {
    let documents = writeDocument({ payslips: file('p') }, 'buyout.1.quotation', file('second'))
    expect(documents.buyout).toEqual([{}, { quotation: file('second') }])
    documents = writeDocument(documents, 'buyout.0.support0', file('first'))
    expect(readDocument(documents, 'buyout.1.quotation')).toEqual(file('second'))
    expect(readDocument(documents, 'npa.0.letter')).toBeNull()
    const after = removePurposeEntry(documents, 'buyout', 0)
    expect(readDocument(after, 'buyout.0.quotation')).toEqual(file('second'))
    expect(after.payslips).toEqual(file('p'))
    expect(acceptsPhotos('buyout.0.quotation')).toBe(true)
  })

  it('uses draft paths the server reads as the same slots, and comes back from a saved draft', () => {
    const upload = new File(['x'], 'quote.pdf', { type: 'application/pdf' })
    const { sanitized, files } = extractFiles({ documents: writeDocument({}, 'buyout.1.quotation', upload) }, 'personal')
    expect([...files.keys()]).toEqual(['personal.documents.buyout.1.quotation'])
    expect(slotFromDraftPath([...files.keys()][0])).toBe('buyout.1.quotation')
    expect(readDocument(injectFiles(sanitized, files).documents, 'buyout.1.quotation')).toBe(upload)
  })

  it('names every file to upload', () => {
    const own = [{ id: 'a', productName: 'Personal loan', reference: 'LN-1' }]
    expect(purposeSlots(CATALOG, { type: 'EXTERNAL_LOAN_BUYOUT', loans: [external()] }).map(({ slot, label }) => [slot, label])).toEqual([
      ['buyout.0.quotation', 'Settlement quotation, Zambezi Bank'],
      ['buyout.0.support0', 'Account statement, Zambezi Bank'],
    ])
    expect(purposeSlots({ documents: { INTERNAL_LOAN_BUYOUT: ['Statement'] } }, { type: 'INTERNAL_LOAN_BUYOUT', loans: [{ kind: 'internal', loanId: 'a' }] }, own)[0].label).toBe('Statement, Personal loan LN-1')
  })

  it('keeps the loans another purpose also settles, with their quotations, and drops the rest', () => {
    const before = { type: 'BUYOUT_WITH_TOPUP', loans: [{ kind: 'internal', loanId: 'a' }, external()], accounts: [] }
    const documents = { payslips: file('p'), buyout: [{}, { quotation: file('q'), support0: file('s') }] }
    const next = changePurpose(CATALOG, before, documents, 'EXTERNAL_LOAN_BUYOUT')
    expect(next.purpose.loans).toEqual([before.loans[1]])
    expect(next.documents).toEqual({ payslips: file('p'), buyout: [{ quotation: file('q') }] })
    expect(changePurpose(CATALOG, before, documents, NORMAL)).toEqual({ purpose: null, documents: { payslips: file('p') } })
    expect(changePurpose(CATALOG, null, documents, 'EXTERNAL_LOAN_BUYOUT').purpose.loans).toEqual([blankLoan('external')])
    expect(changePurpose(CATALOG, null, {}, 'LOAN_CONSOLIDATION').purpose.loans).toEqual([])
    expect(changePurpose(CATALOG, before, documents, CLEARANCE).purpose).toEqual({ type: CLEARANCE, loans: [], accounts: [blankAccount()] })
  })
})
