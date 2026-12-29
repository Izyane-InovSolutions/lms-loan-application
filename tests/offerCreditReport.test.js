import fs from 'node:fs'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { createMemoryKv, client, draftPreparer, takeCase } from './helpers.js'

/*
 * A pre-approved offer needs a usable latest credit report (api/_lib/crb/usable.js). Every case
 * goes through POST /applications/:id/actions. The cases are shared with Django, whose
 * backend/tests/test_offer_credit_report.py must give the same answers.
 */
const { nrc: NRC, answers, cases } = JSON.parse(fs.readFileSync(new URL('./fixtures/offerCreditReport.json', import.meta.url), 'utf8'))

const kv = createMemoryKv()
vi.mock('../api/_lib/kv.js', () => ({ default: kv }))

const { default: handler } = await import('../api/v1/[...path].js')
const { putBlob } = await import('../api/_lib/blob.js')
const { getDb, schema } = await import('../api/_lib/db/client.js')
const { desc, eq } = await import('drizzle-orm')
const { productDefaults } = await import('../src/config/loanProducts.js')
const { settleBackgroundTasks } = await import('../api/_lib/after.js')
const { buildStoredReport } = await import('../api/_lib/crb/normalize.js')
const { crbProviderFor } = await import('../api/_lib/crb/index.js')

const prepareDraft = draftPreparer(kv, putBlob)
const admin = client(handler)
const officer = client(handler)
const partnerUser = client(handler)
const applicant = client(handler)
let db

const row = async (id) => (await db.select().from(schema.applications).where(eq(schema.applications.id, id)))[0]
const reportsOf = (id) => db.select().from(schema.crbReports).where(eq(schema.crbReports.applicationId, id)).orderBy(desc(schema.crbReports.createdAt))
const auditOf = async (id) => (await db.select().from(schema.auditLog).where(eq(schema.auditLog.entityId, id))).filter((entry) => /pre_approval|issue_offer/.test(entry.action))
const act = async (who, id, action, body = {}) => who.post(`/applications/${id}/actions`, { action, version: (await row(id)).version, ...body })

const storedReport = async (name) => {
  if (name === 'sample') return { provider: 'demo', ...(await crbProviderFor({ provider: 'demo' }).fetchReport({ nrc: NRC })) }
  if (name !== 'testPerson') return { provider: 'product109', ...buildStoredReport(answers[name], { nrc: NRC }) }
  // As product109.js files it: asked about, and answered for, the bureau's own test person.
  const test = '390791/99/9'
  const { personalProfile, ...rest } = answers.fullProfile.reportData
  const built = buildStoredReport({ reportData: { personalProfile: { ...personalProfile, nationalID: test }, ...rest } }, { nrc: test })
  return { provider: 'product109', score: built.score, report: { ...built.report, testIdentity: { nrc: test, applicantNrc: NRC } } }
}

/** Files these reports as the case's only ones, oldest first, as credit checks a minute apart would. */
const fileReports = async (id, names) => {
  await db.delete(schema.crbReports).where(eq(schema.crbReports.applicationId, id))
  for (const [index, name] of names.entries()) {
    await db.insert(schema.crbReports).values({ applicationId: id, ...(await storedReport(name)), createdAt: new Date(Date.now() - (names.length - index) * 60000) })
  }
}

let count = 0
/** A pre-approved case its partner confirmed, taken by the officer: only the offer is left to issue. */
const readyCase = async ({ reports = [], applicant: changes = {} } = {}) => {
  count += 1
  const email = `offer${count}@example.com`
  const { token, body } = await prepareDraft(email)
  body.loanData = { amount: 5000, tenure: 6, productId: 'mou-staff', income: 20000 }
  const submitted = await applicant.post('/applications', body, { authorization: `Bearer ${token}` })
  expect(submitted.status, JSON.stringify(submitted.body)).toBe(200)
  await settleBackgroundTasks()
  const { id } = submitted.body
  const confirmed = await partnerUser.post(`/partner/requests/${id}`, { decision: 'confirm', version: (await row(id)).version })
  expect(confirmed.status, JSON.stringify(confirmed.body)).toBe(200)
  await takeCase(officer, id)
  const { nationality, ...personal } = changes
  const { data } = await row(id)
  const changed = { ...data, personalInfo: { ...data.personalInfo, ...personal }, employmentInfo: { ...data.employmentInfo, ...(nationality ? { nationality } : {}) } }
  await db.update(schema.applications).set({ data: changed }).where(eq(schema.applications.id, id))
  await fileReports(id, reports)
  return id
}

beforeAll(async () => {
  db = await getDb()
  await admin.post('/auth/demo', { role: 'admin' })
  await officer.post('/auth/demo', { role: 'loan_officer' })
  await partnerUser.post('/auth/demo', { role: 'partner_staff' })
  await admin.put('/settings/partners', { list: [{ name: 'Mou Partner', mouReference: 'MOU-1', mouEndsOn: '2099-12-31' }] })
  const me = (await partnerUser.get('/auth/me')).body.user.id
  expect((await admin.patch(`/users/${me}`, { partnerId: 'mou-partner' })).status).toBe(200)
  const product = {
    ...productDefaults('personal'),
    name: 'MoU Staff Loan',
    enabled: true,
    documents: productDefaults('personal').documents.filter((document) => ['nrcCopy', 'passportPhoto', 'payslips', 'bankStatements'].includes(document.slot)),
    preApproval: { enabled: true, partnerId: 'mou-partner', maxAmount: 20000 },
  }
  expect((await admin.put('/settings/products', { 'mou-staff': product })).status).toBe(200)
})

afterEach(() => vi.unstubAllEnvs())

describe('a pre-approved offer needs a usable latest credit report', () => {
  it.each(cases)('$name → $refusal', async ({ reports, refusal, applicant: changes, production }) => {
    const id = await readyCase({ reports, applicant: changes })
    const before = { application: await row(id), reports: await reportsOf(id) }
    if (production) vi.stubEnv('VERCEL_ENV', 'production')
    const blocked = (await officer.get(`/applications/${id}`)).body.workflow.preApproval.issueBlocked
    const response = await act(officer, id, 'issue_offer')
    const [audit] = await auditOf(id)

    // The credit checks on file are the evidence: they stay as they were, and no new one is made.
    expect(await reportsOf(id)).toEqual(before.reports)
    if (!refusal) {
      expect(response.status, JSON.stringify(response.body)).toBe(200)
      expect(blocked).toBeNull()
      expect(await row(id)).toMatchObject({ state: 'approved', status: 'approved', preApproval: { stage: 'issued' } })
      expect(audit).toMatchObject({ action: 'application.issue_offer', detail: { creditReportId: before.reports[0].id } })
      return
    }
    expect(response.status).toBe(409)
    expect(response.body).toEqual({ code: 'invalid_state', message: blocked })
    expect(blocked).toMatch(/full review\.$/)
    // The case doesn't move, and nothing is decided on it.
    expect(await row(id)).toEqual(before.application)
    expect(await db.select().from(schema.appraisals).where(eq(schema.appraisals.applicationId, id))).toEqual([])
    expect(audit).toMatchObject({ action: 'application.pre_approval_blocked', actorLabel: expect.any(String), detail: { creditReport: refusal, creditReportId: before.reports[0]?.id ?? null, message: blocked } })
    expect(JSON.stringify(audit.detail)).not.toContain(NRC)
  })

  it('holds when no credit bureau is connected', async () => {
    const id = await readyCase()
    vi.stubEnv('CRB_PROVIDER', 'none')
    expect((await act(officer, id, 'issue_offer')).body.message).toMatch(/credit report isn’t in yet/)
  })

  it('takes nothing about the report from the request', async () => {
    const id = await readyCase({ reports: ['only109'] })
    const response = await act(officer, id, 'issue_offer', { creditReport: null, crbReports: [await storedReport('fullProfile')], report: { found: true, sample: true }, override: true, force: true })
    expect(response.status).toBe(409)
    expect((await act(admin, id, 'issue_offer', { override: true })).status).toBe(409)
  })

  it('leaves the applicant the usual full review, and records why', async () => {
    const id = await readyCase({ reports: ['only109'] })
    expect((await act(officer, id, 'issue_offer')).status).toBe(409)
    const left = await act(officer, id, 'leave_pre_approval', { rationale: 'The bureau sent no profile' })
    expect(left.status, JSON.stringify(left.body)).toBe(200)
    expect((await auditOf(id)).map((entry) => [entry.action, entry.detail.creditReport])).toEqual([
      ['application.pre_approval_blocked', 'no_profile'],
      ['application.leave_pre_approval', 'no_profile'],
    ])
    expect((await act(officer, id, 'start_review')).status).toBe(200)
    expect(await row(id)).toMatchObject({ status: 'in_review', preApproval: { stage: 'review' } })
  })

  it('keeps the rules it had: pre-screening, the pre-approved limit and four eyes', async () => {
    const id = await readyCase({ reports: ['fullProfile'] })
    expect((await act(officer, id, 'issue_offer', { amount: 25000 })).body).toMatchObject({ code: 'invalid_amount' })
    const screened = (outcome) => db.update(schema.prescreens).set({ outcome }).where(eq(schema.prescreens.applicationId, id))
    const [{ outcome }] = await db.select().from(schema.prescreens).where(eq(schema.prescreens.applicationId, id))
    await screened('decline')
    expect((await act(officer, id, 'issue_offer')).body.message).toMatch(/recommend a decline/)
    await screened(outcome)
    const me = (await officer.get('/auth/me')).body.user.id
    await db.update(schema.applications).set({ sourcedBy: me }).where(eq(schema.applications.id, id))
    expect((await act(officer, id, 'issue_offer')).body.code).toBe('four_eyes')
    expect(await auditOf(id)).toEqual([])
  })
})

describe('a workflow whose first stage can approve', () => {
  it('needs the same report there while the case is on the pre-approval route, and not after', async () => {
    const { published } = (await admin.get('/admin/workflow')).body
    const states = published.definition.states.map((state) =>
      state.id === published.definition.start ? { ...state, actions: [...state.actions, { id: 'approve_now', label: 'Approve now', kind: 'approve', to: 'approved', permission: 'cases.decide', options: {} }] } : state
    )
    expect((await admin.put('/admin/workflow/draft', { definition: { ...published.definition, states } })).status).toBe(200)
    const release = await admin.post('/admin/workflow/publish', {})
    expect(release.status, JSON.stringify(release.body)).toBe(200)

    const approve = async (id) => {
      await takeCase(admin, id)
      return act(admin, id, 'transition', { actionId: 'approve_now', rationale: 'Approved without a review' })
    }
    const refused = await readyCase({ reports: ['only109'] })
    expect((await approve(refused)).body).toMatchObject({ code: 'invalid_state', message: expect.stringMatching(/no credit profile/) })
    expect(await auditOf(refused)).toMatchObject([{ action: 'application.pre_approval_blocked', detail: { creditReport: 'no_profile' } }])
    // Off the route it is an ordinary decision, with the rules it always had.
    expect((await act(admin, refused, 'leave_pre_approval', { rationale: 'The bureau sent no profile' })).status).toBe(200)
    const ordinary = await approve(refused)
    expect(ordinary.status, JSON.stringify(ordinary.body)).toBe(200)

    const usable = await approve(await readyCase({ reports: ['fullProfile'] }))
    expect(usable.status, JSON.stringify(usable.body)).toBe(200)
  })
})
