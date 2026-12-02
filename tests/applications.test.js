import crypto from 'node:crypto'
import { beforeAll, describe, expect, it, vi } from 'vitest'
import { PDF, createMemoryKv, client, draftPreparer, emailCode, termsFor, documentVerifier, toDecision, takeCase } from './helpers.js'
import { BUILT_IN_ROLES } from '../src/config/roles.js'

const kv = createMemoryKv()
vi.mock('../api/_lib/kv.js', () => ({ default: kv }))

const { default: handler } = await import('../api/v1/[...path].js')
const { putBlob } = await import('../api/_lib/blob.js')
const { evaluateRules, DEFAULT_RULES } = await import('../src/config/creditRules.js')

const prepareDraft = draftPreparer(kv, putBlob)

const waitFor = async (check, attempts = 50) => {
  for (let index = 0; index < attempts; index += 1) {
    const value = await check()
    if (value) return value
    await new Promise((resolve) => setTimeout(resolve, 50))
  }
  throw new Error('Timed out waiting')
}

describe('credit rules', () => {
  it('refers a high debt-to-income, declines under-age, and passes a clean case', () => {
    const clean = { debt_to_income: 0.2, net_monthly_pay: 9000, applicant_age: 30, documents_wrong_type: 0, location_provided: true }
    expect(evaluateRules(DEFAULT_RULES, clean, 'personal').outcome).toBe('pass')
    expect(evaluateRules(DEFAULT_RULES, { ...clean, debt_to_income: 0.55 }, 'personal').outcome).toBe('refer')
    expect(evaluateRules(DEFAULT_RULES, { ...clean, applicant_age: 17 }, 'personal').outcome).toBe('decline')
    // Unknown net pay is itself a concern, not a silent pass.
    expect(evaluateRules(DEFAULT_RULES, { ...clean, net_monthly_pay: null, debt_to_income: null }, 'personal').outcome).toBe('refer')
  })
})

describe('application lifecycle', () => {
  const applicant = client(handler)
  const admin = client(handler)
  const officer = client(handler)
  const secondOfficer = client(handler)
  const dsa = client(handler)
  const rm = client(handler)
  let applicationId
  let reference
  let adminId
  let officerId
  let secondOfficerId

  beforeAll(async () => {
    adminId = (await admin.post('/auth/demo', { role: 'admin' })).body.user.id
    // Approval without legal sign-off: these tests are about what comes before and after it (tests/legalReview.test.js covers the gate).
    await admin.put('/settings/workflow', { requireSecondApproval: true, slaDays: 3, requireLegalReview: false })
    officerId = (await officer.post('/auth/demo', { role: 'loan_officer' })).body.user.id
    await dsa.post('/auth/demo', { role: 'dsa' })
    await rm.post('/auth/demo', { role: 'rm' })
    const invite = await admin.post('/users', { name: 'Second Officer', email: 'second.officer@example.com', role: 'loan_officer' })
    secondOfficerId = invite.body.user.id
    const token = decodeURIComponent(invite.body.inviteUrl.split('token=')[1])
    await secondOfficer.post('/auth/password/set', { token, password: 'second-officer-pass' })
  })

  it('refuses a submission whose documents are not all uploaded', async () => {
    const { token, body } = await prepareDraft('missing@example.com', { withNrc: false })
    body.data.personalInfo.email = 'missing@example.com'
    const response = await applicant.post('/applications', body, { authorization: `Bearer ${token}` })
    expect(response.status).toBe(400)
    expect(response.body.code).toBe('missing_documents')
    expect(response.body.message).toContain('NRC copy')
  })

  it('files an application once, even when the submit is retried', async () => {
    const { token, body } = await prepareDraft('ada@example.com')
    const first = await applicant.post('/applications', body, { authorization: `Bearer ${token}` })
    expect(first.status).toBe(200)
    expect(first.body.reference).toMatch(/^LOS-\d{4}-\d{6}$/)
    applicationId = first.body.id
    reference = first.body.reference

    // The draft token was used up by the first submit; the key alone finds the application.
    await kv.set(`draftToken:${token}`, 'ada@example.com')
    const retry = await applicant.post('/applications', body, { authorization: `Bearer ${token}` })
    expect(retry.body).toMatchObject({ id: applicationId, duplicate: true })
  })

  it('prescreens with the server’s own document analysis', async () => {
    const detail = await waitFor(async () => {
      const response = await officer.get(`/applications/${applicationId}`)
      return response.body.prescreen ? response.body : null
    })
    expect(detail.prescreen.facts.net_monthly_pay).toBe(10000)
    expect(detail.prescreen.facts.location_provided).toBe(true)
    expect(detail.prescreen.rulesetVersion).toBe(1)
    // By default the credit check is part of every application: the applicant is told, not asked.
    expect(detail.consents.map((consent) => consent.type).sort()).toEqual(['crb_notice', 'data_processing', 'location'])
    expect(detail.documents).toHaveLength(5)
    // Storage URLs never reach the browser.
    expect(JSON.stringify(detail.documents)).not.toContain('url')
  })

  it('limits assignment and taking cases to each officer’s amount band', async () => {
    const tooHigh = await admin.patch(`/users/${officerId}`, { approvalMin: 6000 })
    expect(tooHigh.status).toBe(200)
    let version = (await officer.get(`/applications/${applicationId}`)).body.application.version
    const cannotTake = await officer.post(`/applications/${applicationId}/actions`, { action: 'start_review', version })
    expect(cannotTake.body.code).toBe('outside_approval_range')
    await admin.patch(`/users/${officerId}`, { approvalMin: 0 })

    const { token, body } = await prepareDraft('assignment-limits@example.com')
    body.data.personalInfo.email = 'assignment-limits@example.com'
    const { body: submitted } = await applicant.post('/applications', body, { authorization: `Bearer ${token}` })
    version = (await admin.get(`/applications/${submitted.id}`)).body.application.version
    await admin.patch(`/users/${adminId}`, { approvalMin: 6000 })
    const adminOutsideRange = await admin.post(`/applications/${submitted.id}/actions`, { action: 'assign', officerId: adminId, version })
    expect(adminOutsideRange.body.code).toBe('outside_approval_range')
    await admin.patch(`/users/${adminId}`, { approvalMin: 0 })
    const secondUser = { id: secondOfficerId }

    await admin.patch(`/users/${secondUser.id}`, { approvalMin: 6000, approvalMax: 7000 })
    const belowMinimum = await admin.post(`/applications/${submitted.id}/actions`, { action: 'assign', officerId: secondUser.id, version })
    expect(belowMinimum.body.code).toBe('outside_approval_range')
    await admin.patch(`/users/${secondUser.id}`, { approvalMin: 0, approvalMax: 4000 })
    const aboveMaximum = await admin.post(`/applications/${submitted.id}/actions`, { action: 'assign', officerId: secondUser.id, version })
    expect(aboveMaximum.body.code).toBe('outside_approval_range')

    await admin.patch(`/users/${secondUser.id}`, { approvalMin: 4000, approvalMax: 6000 })
    const officersResponse = await admin.get('/officers')
    expect(officersResponse.status).toBe(200)
    expect(officersResponse.body).toHaveProperty('officers')
    expect(officersResponse.body.officers.find((person) => person.id === secondUser.id)).toMatchObject({ approvalMin: 4000, approvalMax: 6000 })
    const assigned = await admin.post(`/applications/${submitted.id}/actions`, { action: 'assign', officerId: secondUser.id, version })
    expect(assigned.status).toBe(200)
    expect(assigned.body.application.assignedOfficer).toBe(secondUser.id)
  })

  it('offers, and allows, assigning a case only to people who can act at its stage', async () => {
    const { token, body } = await prepareDraft('stage-assignees@example.com')
    body.data.personalInfo.email = 'stage-assignees@example.com'
    const { body: submitted } = await applicant.post('/applications', body, { authorization: `Bearer ${token}` })
    const { body: listed } = await admin.get(`/applications/${submitted.id}/assignees`)
    const ids = listed.people.map((person) => person.id)
    // Loan officers work on a newly submitted case; an administrator takes it themselves, an agent can't act here.
    expect(listed.stage).toBeTruthy()
    expect(ids).toEqual(expect.arrayContaining([officerId, secondOfficerId]))
    expect(ids).not.toContain(adminId)
    const agentId = (await dsa.get('/auth/me')).body.user.id
    expect(ids).not.toContain(agentId)
    expect(listed.people.find((person) => person.id === officerId)).toMatchObject({ roleLabel: expect.any(String), openCases: expect.any(Number) })
    // Only those who may assign see the list.
    expect((await dsa.get(`/applications/${submitted.id}/assignees`)).status).toBe(403)

    const version = (await admin.get(`/applications/${submitted.id}`)).body.application.version
    const toAgent = await admin.post(`/applications/${submitted.id}/actions`, { action: 'assign', officerId: agentId, version })
    expect(toAgent.status).toBe(400)
    expect(toAgent.body.code).toBe('invalid_officer')
    const toOfficer = await admin.post(`/applications/${submitted.id}/actions`, { action: 'assign', officerId, version })
    expect(toOfficer.status).toBe(200)
  })

  it('leaves handing cases out to managers: an officer takes a case, but cannot assign it', async () => {
    const holders = Object.entries(BUILT_IN_ROLES).filter(([, role]) => role.permissions.includes('cases.assign')).map(([key]) => key)
    expect(holders.sort()).toEqual(['admin', 'rm', 'sales_manager'])

    const { token, body } = await prepareDraft('managers-assign@example.com')
    body.data.personalInfo.email = 'managers-assign@example.com'
    const { body: submitted } = await applicant.post('/applications', body, { authorization: `Bearer ${token}` })
    let version = (await officer.get(`/applications/${submitted.id}`)).body.application.version
    const handedOn = await officer.post(`/applications/${submitted.id}/actions`, { action: 'assign', officerId: secondOfficerId, version })
    expect(handedOn.status).toBe(403)
    const taken = await officer.post(`/applications/${submitted.id}/actions`, { action: 'assign', officerId, version })
    expect(taken.status).toBe(200)
    version = taken.body.application.version
    // Nor may an officer see who else could have it.
    expect((await officer.get(`/applications/${submitted.id}/assignees`)).status).toBe(403)
  })

  it('serves documents to staff who may see the case and hides the case from others', async () => {
    const { body } = await officer.get(`/applications/${applicationId}`)
    const document = body.documents[0]
    const file = await officer.get(`/applications/${applicationId}/documents/${document.id}`)
    expect(file.status).toBe(200)
    expect(file.headers['content-type']).toBe('application/pdf')
    // Self-service, so not the agent's or RM's case.
    expect((await dsa.get(`/applications/${applicationId}`)).status).toBe(404)
    expect((await dsa.get(`/applications/${applicationId}/documents/${document.id}`)).status).toBe(404)
    expect((await rm.get('/applications')).body.applications).toHaveLength(0)
  })

  it('credits referred applications to the agent and their RM', async () => {
    const { token, body } = await prepareDraft('referred@example.com')
    body.data.personalInfo.email = 'referred@example.com'
    body.referralCode = 'demodsa'
    const submitted = await applicant.post('/applications', body, { authorization: `Bearer ${token}` })
    expect(submitted.status).toBe(200)
    const forAgent = await dsa.get('/applications')
    expect(forAgent.body.applications.map((row) => row.reference)).toContain(submitted.body.reference)
    expect(forAgent.body.applications[0].channel).toBe('dsa')
    const forRm = await rm.get('/applications')
    expect(forRm.body.applications.map((row) => row.reference)).toContain(submitted.body.reference)
  })

  it('runs the appraisal with four-eyes and a version check', async () => {
    let case_ = (await officer.get(`/applications/${applicationId}`)).body.application
    const act = async (who, action, extra = {}) => {
      const response = await who.post(`/applications/${applicationId}/actions`, { action, version: case_.version, ...extra })
      if (response.status === 200) case_ = response.body.application
      return response
    }

    expect((await act(officer, 'start_review')).status).toBe(200)
    expect(case_.status).toBe('in_review')

    // A stale screen cannot overwrite newer work.
    const stale = await officer.post(`/applications/${applicationId}/actions`, { action: 'note', message: 'late', version: case_.version - 1 })
    expect(stale.body.code).toBe('stale')

    await toDecision((action, extra) => act(officer, action, extra), { terms: termsFor(4500), verify: documentVerifier(officer, applicationId) })
    // Approval needs the checklist first, where the workspace marks items needed to approve.
    const checklist = ['identity', 'documents', 'income'].map((key) => ({ key, label: key, requiredToApprove: true }))
    expect((await admin.put('/settings/stages', { checklist, review: [], approval: [], closing: [] })).status).toBe(200)
    expect((await act(officer, 'recommend', { verdict: 'approve', rationale: 'Looks good' })).body.code).toBe('checks_incomplete')
    for (const check of ['identity', 'documents', 'income']) {
      expect((await act(officer, 'check', { check, done: true, note: 'Seen original' })).status).toBe(200)
    }
    expect((await act(officer, 'recommend', { verdict: 'approve', rationale: 'Affordable', amount: 4500 })).status).toBe(200)
    expect(case_.status).toBe('pending_approval')
    // Nor be handed the decision: the approval stage's people leave out who recommended it.
    expect((await admin.get(`/applications/${applicationId}/assignees`)).body.people.map((person) => person.id)).not.toContain(officerId)

    // The recommender cannot also decide.
    expect((await act(officer, 'decide', { verdict: 'approve', rationale: 'Me again' })).body.code).toBe('four_eyes')
    await admin.patch(`/users/${adminId}`, { approvalMin: 5000 })
    const adminUnderLimit = await act(admin, 'decide', { verdict: 'approve', rationale: 'Agree' })
    expect(adminUnderLimit.body.code).toBe('under_limit')
    await admin.patch(`/users/${adminId}`, { approvalMin: 0, approvalMax: 4000 })
    const adminOverLimit = await act(admin, 'decide', { verdict: 'approve', rationale: 'Agree' })
    expect(adminOverLimit.body.code).toBe('over_limit')
    await admin.patch(`/users/${adminId}`, { approvalMax: 5000 })
    const decided = await act(admin, 'decide', { verdict: 'approve', rationale: 'Agree' })
    expect(decided.status).toBe(200)
    expect(case_.status).toBe('approved')
    expect(case_.approvedAmount).toBe(4500)
    expect(decided.body.appraisals.map((row) => row.kind)).toEqual(['decision', 'recommendation'])
    await admin.patch(`/users/${adminId}`, { approvalMax: null })
  })

  it('lets the customer answer an information request and keeps internal wording private', async () => {
    const { token, body } = await prepareDraft('bo@example.com')
    body.data.personalInfo.email = 'bo@example.com'
    const { body: submitted } = await applicant.post('/applications', body, { authorization: `Bearer ${token}` })
    let version = (await officer.get(`/applications/${submitted.id}`)).body.application.version
    const act = async (payload) => {
      const response = await officer.post(`/applications/${submitted.id}/actions`, { version, ...payload })
      version = response.body.application?.version ?? version
      return response
    }
    await act({ action: 'start_review' })
    await act({ action: 'request_info', message: 'Please send a clearer NRC copy.', documents: ['nrcCopy', 'not-a-slot'] })

    const customer = client(handler)
    await emailCode(kv, 'login', 'bo@example.com', '111222')
    await customer.post('/auth/customer', { email: 'bo@example.com', code: '111222' })
    const mine = await customer.get('/me/applications')
    expect(mine.body.applications.map((row) => row.reference)).toEqual([submitted.reference])
    expect(mine.body.applications[0].infoRequest.message).toContain('clearer NRC')
    // Someone else's application is invisible to this customer.
    expect((await customer.get(`/me/applications/${applicationId}`)).status).toBe(404)

    expect(mine.body.applications[0].infoRequest.documents).toEqual([{ slot: 'nrcCopy', label: 'NRC copy' }])

    // A requested document is filed against its slot; anything else stays "other".
    const pdf = { filename: 'nrc-new.pdf', contentType: 'application/pdf', data: PDF }
    const nrc = await customer.upload(`/me/applications/${submitted.id}/documents`, { ...pdf, fields: { slot: 'nrcCopy' } })
    expect(nrc.body.document).toMatchObject({ slot: 'nrcCopy', label: 'NRC copy', check: { checked: false } })
    const unasked = await customer.upload(`/me/applications/${submitted.id}/documents`, { ...pdf, filename: 'payslip.pdf', fields: { slot: 'payslips' } })
    expect(unasked.body.document.slot).toMatch(/^response\./)

    const reply = await customer.post(`/me/applications/${submitted.id}/respond`, { message: 'Attached a new scan.' })
    expect(reply.status).toBe(200)
    const replied = (await officer.get(`/applications/${submitted.id}`)).body
    const after = replied.application
    expect(after.status).toBe('in_review')
    // The new NRC replaces the original; the stray payslip replaces nothing.
    const nrcCopies = replied.documents.filter((document) => document.slot === 'nrcCopy')
    expect(nrcCopies).toHaveLength(2)
    expect(nrcCopies[0].supersededBy).toBe(nrcCopies[1].id)
    expect(nrcCopies[1].supersededBy).toBeNull()
    expect(replied.documents.find((document) => document.slot === 'payslips').supersededBy).toBeNull()

    // Staff can replace a document too: the rules then read the new copy (unread here, with AI off).
    expect(replied.prescreen?.facts?.net_monthly_pay ?? (await waitFor(async () => (await officer.get(`/applications/${submitted.id}`)).body.prescreen)).facts.net_monthly_pay).toBe(10000)
    const replaced = await officer.upload(`/applications/${submitted.id}/documents`, { ...pdf, filename: 'payslips-new.pdf', fields: { slot: 'payslips' } })
    expect(replaced.body.documents.filter((document) => document.slot === 'payslips' && !document.supersededBy)).toHaveLength(1)
    expect(replaced.body.prescreen.facts.net_monthly_pay).toBeNull()

    version = after.version
    await toDecision((action, extra) => act({ action, ...extra }), { verify: documentVerifier(officer, submitted.id) })
    await act({ action: 'recommend', verdict: 'decline', rationale: 'Internal: suspected fake payslip' })
    const approver = client(handler)
    await approver.post('/auth/demo', { role: 'admin' })
    await approver.post(`/applications/${submitted.id}/actions`, { action: 'decide', verdict: 'decline', rationale: 'Internal: agree, fake payslip', version })
    const view = await customer.get(`/me/applications/${submitted.id}`)
    expect(view.body.application.statusLabel).toBe('Not approved')
    expect(JSON.stringify(view.body)).not.toContain('fake payslip')
  })

  it('holds officers to their approval limit', async () => {
    await admin.patch(`/users/${officerId}`, { approvalMin: 0, approvalMax: 3000 })
    await admin.put('/settings/workflow', { requireSecondApproval: false, slaDays: 3, requireLegalReview: false })
    const { token, body } = await prepareDraft('limit@example.com')
    body.data.personalInfo.email = 'limit@example.com'
    body.loanData.amount = 3000
    const { body: submitted } = await applicant.post('/applications', body, { authorization: `Bearer ${token}` })
    let version = (await officer.get(`/applications/${submitted.id}`)).body.application.version
    const act = async (payload) => {
      const response = await officer.post(`/applications/${submitted.id}/actions`, { version, ...payload })
      version = response.body.application?.version ?? version
      return response
    }
    await act({ action: 'start_review' })
    await toDecision((action, extra) => act({ action, ...extra }), { terms: termsFor(5000), verify: documentVerifier(officer, submitted.id) })
    for (const check of ['identity', 'documents', 'income']) await act({ action: 'check', check, done: true, note: 'Seen original' })
    // The appraised amount is what is decided: over the officer's limit until the limit is raised.
    const over = await act({ action: 'recommend', verdict: 'approve', rationale: 'Fine' })
    expect(over.body.code).toBe('over_limit')
    await admin.patch(`/users/${officerId}`, { approvalMin: 0, approvalMax: 5000 })
    const within = await act({ action: 'recommend', verdict: 'approve', rationale: 'Fine' })
    expect(within.body.application.status).toBe('approved')
    await admin.patch(`/users/${officerId}`, { approvalMin: 0, approvalMax: null })
    await admin.put('/settings/workflow', { requireSecondApproval: true, slaDays: 3, requireLegalReview: false })
  })

  it('pulls a sample credit report only with consent when consent is asked, and re-prescreens', async () => {
    const { crb } = (await admin.get('/settings')).body.settings
    const submitWithoutConsent = async (email) => {
      const { token, body } = await prepareDraft(email)
      body.data.personalInfo.email = email
      body.consents = { dataProcessing: true }
      return (await applicant.post('/applications', body, { authorization: `Bearer ${token}` })).body
    }
    // Asked for consent (Settings → Credit bureau): without it, no bureau check.
    expect((await admin.put('/settings/crb', { ...crb, askConsent: true, autoPull: false })).status).toBe(200)
    expect((await applicant.get('/products')).body.creditCheck).toEqual({ bureau: true, askConsent: true })
    const withoutConsent = await submitWithoutConsent('noconsent@example.com')
    await takeCase(officer, withoutConsent.id)
    expect((await officer.post(`/applications/${withoutConsent.id}/crb`)).body.code).toBe('no_consent')
    // Not asked: the applicant was told, so the check runs without a tick.
    expect((await admin.put('/settings/crb', { ...crb, askConsent: false, autoPull: false })).status).toBe(200)
    expect((await applicant.get('/products')).body.creditCheck).toEqual({ bureau: true, askConsent: false })
    const told = await submitWithoutConsent('told@example.com')
    await takeCase(officer, told.id)
    expect((await officer.post(`/applications/${told.id}/crb`)).status).toBe(200)
    await admin.put('/settings/crb', crb)

    await takeCase(officer, applicationId)
    const response = await officer.post(`/applications/${applicationId}/crb`)
    expect(response.status).toBe(200)
    expect(response.body.crbReports[0].report.sample).toBe(true)
    expect(response.body.prescreen.facts.crb_score).toBe(response.body.crbReports[0].score)
  })

  it('edits, simulates and publishes policy rules', async () => {
    const { body: current } = await admin.get('/rules')
    // Policies group the rules; tighten the debt-to-income rule wherever it lives.
    const tighten = (policies) =>
      policies.map((policy) => ({ ...policy, rules: policy.rules.map((rule) => (rule.fact === 'debt_to_income' ? { ...rule, value: 0.01 } : rule)) }))
    const tightened = tighten(current.published.policies)
    expect(current.published.policies.some((policy) => policy.rules.some((rule) => rule.fact === 'debt_to_income'))).toBe(true)
    const simulation = await admin.post('/rules/simulate', { policies: tightened })
    expect(simulation.status).toBe(200)
    expect(simulation.body.proposed.refer).toBeGreaterThanOrEqual(simulation.body.current.refer)
    expect((await officer.put('/rules/draft', { policies: tightened })).status).toBe(403)
    expect((await admin.put('/rules/draft', { policies: [{ name: 'Broken', product: 'personal', rules: [{ fact: 'nope' }] }] })).body.code).toBe('invalid_rules')
    expect((await admin.put('/rules/draft', { policies: tightened, note: 'Tighter DTI' })).status).toBe(200)
    const published = await admin.post('/rules/publish', {})
    expect(published.body.published.version).toBe(2)
  })

  it('reports dashboards per role', async () => {
    const forAdmin = await admin.get('/dashboard?days=30')
    expect(forAdmin.body.kpis.current.submitted).toBeGreaterThanOrEqual(4)
    expect(forAdmin.body.queue).toBeDefined()
    // The small charts' series agree with the figures they sit under.
    const { decisions, openByStatus, kpis } = forAdmin.body
    expect(decisions.reduce((sum, day) => sum + day.approved, 0)).toBe(kpis.current.approved)
    expect(decisions.reduce((sum, day) => sum + day.declined, 0)).toBe(kpis.current.declined)
    expect(openByStatus.reduce((sum, row) => sum + row.count, 0)).toBe(kpis.pipeline.count)
    const forAgent = await dsa.get('/dashboard')
    expect(forAgent.body.kpis.current.submitted).toBe(1)
    expect(forAgent.body.recent).toHaveLength(1)
  })

  it('shows staff their referral banner and never leaks the full name', async () => {
    const { body } = await client(handler).get('/referrals/DEMODSA')
    expect(body.referrer).toEqual({ firstName: 'Kelvin', role: 'dsa', roleLabel: 'Direct sales agent', code: 'DEMODSA' })
  })

  it('seeds and clears sample data', async () => {
    const seeded = await admin.post('/demo/seed', { count: 12 })
    expect(seeded.body.created).toBe(12)
    const list = await admin.get('/applications?pageSize=200')
    expect(list.body.total).toBeGreaterThanOrEqual(12)
    const cleared = await admin.post('/demo/clear', {})
    expect(cleared.body.removed).toBe(12)
  })

  it('records the case reference in the audit log', async () => {
    const { body } = await admin.get('/audit?action=application.')
    expect(body.entries.some((entry) => entry.detail?.reference === reference)).toBe(true)
  })
})

describe('replaced documents', () => {
  it('keeps each slot’s newest upload and leaves generated documents alone', async () => {
    const { currentDocuments, supersededDocuments } = await import('../src/config/applications.js')
    const documents = [
      { id: 'a', slot: 'payslips', source: 'applicant', createdAt: '2026-01-01T10:00:00Z' },
      { id: 'b', slot: 'payslips', source: 'info_response', createdAt: '2026-01-03T10:00:00Z' },
      { id: 'c', slot: 'nrcCopy', source: 'applicant', createdAt: '2026-01-01T10:00:00Z' },
      { id: 'd', slot: 'offer.letter', source: 'system', createdAt: '2026-01-02T10:00:00Z' },
      { id: 'e', slot: 'offer.letter', source: 'system', createdAt: '2026-01-04T10:00:00Z' },
    ]
    expect(supersededDocuments(documents)).toEqual({ a: 'b' })
    expect(currentDocuments(documents).map((document) => document.id)).toEqual(['b', 'c', 'd', 'e'])
  })
})
