import { describe, expect, it } from 'vitest'

import { caseOwnership } from '../src/features/cases/case/ownership.js'

const reviewing = { phase: 'review', state: { roles: [] } }

describe('whose case it is, for the case page buttons', () => {
  it('a case nobody has taken: only taking it is offered', () => {
    expect(caseOwnership({ status: 'submitted', assignedOfficer: null }, reviewing, 'me')).toMatchObject({ free: true, mine: false, gated: true, ownerMay: false })
  })

  it('my case: its work is mine', () => {
    expect(caseOwnership({ status: 'in_review', assignedOfficer: 'me' }, reviewing, 'me')).toMatchObject({ free: false, mine: true, ownerMay: true })
  })

  it('a colleague’s case: named, and its work is theirs', () => {
    const owned = caseOwnership({ status: 'in_review', assignedOfficer: 'ann', assignedOfficerName: 'Ann Banda' }, reviewing, 'me')
    expect(owned).toMatchObject({ free: false, mine: false, ownerMay: false, ownerName: 'Ann Banda' })
  })

  it('a stage for given roles goes by who took it there, not the officer', () => {
    const flow = { phase: 'review', state: { roles: ['legal'] } }
    expect(caseOwnership({ status: 'in_review', assignedOfficer: 'ann', stateAssignee: 'me' }, flow, 'me').mine).toBe(true)
    expect(caseOwnership({ status: 'in_review', assignedOfficer: 'me', stateAssignee: null }, flow, 'me').free).toBe(true)
  })

  it('holds back after the decision too: the offer and payout are the holder’s', () => {
    const offer = { phase: 'decided', state: { type: 'offer', roles: [] } }
    expect(caseOwnership({ status: 'approved', assignedOfficer: 'ann' }, offer, 'me').ownerMay).toBe(false)
    expect(caseOwnership({ status: 'approved', assignedOfficer: 'me' }, offer, 'me').ownerMay).toBe(true)
    // Taken at the offer by someone else than the officer: theirs there.
    expect(caseOwnership({ status: 'approved', assignedOfficer: 'ann', stateAssignee: 'me' }, offer, 'me').ownerMay).toBe(true)
  })

  it('a closed case has nothing to hold back (it is read-only anyway)', () => {
    expect(caseOwnership({ status: 'declined', assignedOfficer: 'ann' }, { phase: 'closed', state: { type: 'final', roles: [] } }, 'me').ownerMay).toBe(true)
  })

  it('administrators may always; a legal officer once they took the legal checks', () => {
    expect(caseOwnership({ status: 'in_review', assignedOfficer: 'ann' }, reviewing, 'me', { admin: true }).ownerMay).toBe(true)
    const at = { status: 'in_review', state: 'uw', assignedOfficer: 'ann' }
    expect(caseOwnership(at, reviewing, 'me', { legalOnly: true }).ownerMay).toBe(false)
    expect(caseOwnership({ ...at, checks: { legalHolder: { id: 'me', state: 'uw' } } }, reviewing, 'me', { legalOnly: true }).ownerMay).toBe(true)
    // Taken at an earlier stage: not here.
    expect(caseOwnership({ ...at, checks: { legalHolder: { id: 'me', state: 'before' } } }, reviewing, 'me', { legalOnly: true }).ownerMay).toBe(false)
  })
})
