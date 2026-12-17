import { beforeAll, describe, expect, it, vi } from 'vitest'
import { createMemoryKv, client, draftPreparer, emailCode, signaturePng } from './helpers.js'

const kv = createMemoryKv()
vi.mock('../api/_lib/kv.js', () => ({ default: kv }))

const sent = []
vi.mock('nodemailer', () => ({
  default: {
    createTransport: () => ({
      sendMail: async (message) => {
        sent.push(message)
        return { messageId: String(sent.length) }
      },
    }),
  },
}))

const { default: handler } = await import('../api/v1/[...path].js')
const { putBlob } = await import('../api/_lib/blob.js')
const { saveDraftWorkflow, publishDraftWorkflow } = await import('../api/_lib/workflowVersions.js')
const { settleBackgroundTasks } = await import('../api/_lib/after.js')

/*
 * Offer Issuance as an ordinary stage: Approve once the documents it needs are done (one
 * signed at an earlier stage counts, on the same terms), or Reject.
 */

const prepareDraft = draftPreparer(kv, putBlob)
const admin = client(handler)
const officer = client(handler)
const applicant = client(handler)

const waitFor = async (check, attempts = 80) => {
  for (let index = 0; index < attempts; index += 1) {
    const value = await check()
    if (value) return value
    await new Promise((resolve) => setTimeout(resolve, 50))
  }
  throw new Error('Timed out waiting')
}

const caseOf = async (id) => (await admin.get(`/applications/${id}`)).body
const act = async (who, id, action, extra = {}) => who.post(`/applications/${id}/actions`, { action, version: (await caseOf(id)).application.version, ...extra })
const move = (who, id, actionId, extra = {}) => act(who, id, 'transition', { actionId, ...extra })
const signature = () => ({ name: 'Ada Banda', method: 'drawn', image: `data:image/png;base64,${signaturePng().toString('base64')}` })

const submit = async (email) => {
  const { token, body } = await prepareDraft(email)
  body.data.personalInfo.email = email
  const response = await applicant.post('/applications', body, { authorization: `Bearer ${token}` })
  expect(response.status, JSON.stringify(response.body)).toBe(200)
  return response.body
}

const customerFor = async (email) => {
  const customer = client(handler)
  await emailCode(kv, 'login', email, '101010')
  await customer.post('/auth/customer', { email, code: '101010' })
  return customer
}

const FLOW = {
  start: 'intake',
  checklist: [{ key: 'identity', label: 'Identity verified', requiredToApprove: true }],
  states: [
    { id: 'intake', label: 'Intake', type: 'work', actions: [{ id: 'prescreen', label: 'Send to prescreening', kind: 'move', to: 'prescreening', options: { claim: true } }] },
    {
      id: 'prescreening',
      label: 'Prescreening',
      type: 'work',
      documents: [{ kind: 'loan_offer', required: false }],
      actions: [{ id: 'underwrite', label: 'Send to underwriting', kind: 'recommend', to: 'underwriting', options: { checks: ['identity'] } }],
    },
    { id: 'underwriting', label: 'Underwriting', type: 'work', actions: [{ id: 'approve', label: 'Approve', kind: 'approve', to: 'offer' }] },
    { id: 'offer', label: 'Offer Issuance', type: 'offer', offer: { onAccept: 'disbursement' }, documents: [{ kind: 'loan_offer', required: true }], actions: [] },
    { id: 'disbursement', label: 'Disbursement', type: 'work', actions: [{ id: 'pay', label: 'Mark as paid out', kind: 'pay_out', to: 'paid_out' }] },
    { id: 'paid_out', label: 'Paid out', type: 'final', actions: [] },
    { id: 'declined', label: 'Declined', type: 'final', actions: [] },
    { id: 'withdrawn', label: 'Withdrawn', type: 'final', actions: [] },
    { id: 'expired', label: 'Offer expired', type: 'final', actions: [] },
  ],
}

/** Submitted and at prescreening, with the Loan Offer sent; returns ids and the customer. */
const atPrescreening = async (email) => {
  const { id, reference } = await submit(email)
  expect((await move(officer, id, 'prescreen')).status).toBe(200)
  await act(officer, id, 'check', { check: 'identity', done: true, note: 'NRC seen' })
  const customer = await customerFor(email)
  const loanOffer = await waitFor(async () => (await customer.get(`/me/applications/${id}`)).body.stageDocuments?.find((document) => document.kind === 'loan_offer'))
  return { id, reference, customer, loanOffer }
}

const signLoanOffer = async ({ id, customer, loanOffer }, email) => {
  const signed = await customer.post(`/me/applications/${id}/stage-documents/${loanOffer.id}/sign`, { agreed: true, signature: signature() })
  expect(signed.status, JSON.stringify(signed.body)).toBe(200)
}

const approve = async (id, extra = {}) => {
  expect((await move(officer, id, 'underwrite', { verdict: 'approve', rationale: 'Affordable' })).status).toBe(200)
  const approved = await move(admin, id, 'approve', { rationale: 'Agreed', ...extra })
  expect(approved.status, JSON.stringify(approved.body)).toBe(200)
  await settleBackgroundTasks()
  return approved.body
}

const offerLetterEmailed = (reference) => sent.some((message) => message.subject?.includes(reference) && (message.attachments || []).some((file) => file.filename?.startsWith('offer-letter')))

beforeAll(async () => {
  await admin.post('/auth/demo', { role: 'admin' })
  await officer.post('/auth/demo', { role: 'loan_officer' })
  await admin.put('/settings/workflow', { requireSecondApproval: false, slaDays: 3, requireLegalReview: false })
  // A Loan Offer of their own, signed; it doesn't accept the offer by itself here.
  expect((await admin.put('/settings/documents', { kinds: [{ label: 'Loan offer', requiresSignature: true, acceptsOffer: false }] })).status).toBe(200)
  await saveDraftWorkflow(FLOW, 'Offer stage', { id: null })
  await publishDraftWorkflow({ id: null }, 'Offer stage')
})

const approveOffer = async (who, id) => act(who, id, 'approve_offer')
const documentsAt = async (id, stage) => (await caseOf(id)).stageDocuments.filter((document) => document.stage === stage)

describe('the offer stage', () => {
  it('approves on a Loan Offer signed at prescreening, without making or sending it again', async () => {
    const email = 'offer-same@example.com'
    const prescreened = await atPrescreening(email)
    await signLoanOffer(prescreened, email)
    sent.length = 0
    await approve(prescreened.id)
    let body = await caseOf(prescreened.id)
    expect(body.application.state).toBe('offer')
    expect(await documentsAt(prescreened.id, 'offer')).toEqual([])
    expect(offerLetterEmailed(prescreened.reference)).toBe(false)
    expect(body.workflow.offer).toMatchObject({ canApprove: true, outstanding: [] })

    // Only whoever holds the case approves.
    expect((await approveOffer(admin2(), prescreened.id)).status).not.toBe(200)
    const approved = await approveOffer(officer, prescreened.id)
    expect(approved.status, JSON.stringify(approved.body)).toBe(200)
    body = await caseOf(prescreened.id)
    expect(body.application).toMatchObject({ state: 'disbursement', status: 'accepted' })
    expect(body.consents.find((consent) => consent.type === 'offer')).toMatchObject({ method: 'staff_approved' })
  })

  it('sends a fresh Loan Offer on the new terms when the approval changed them, and waits for it', async () => {
    const email = 'offer-changed@example.com'
    const prescreened = await atPrescreening(email)
    await signLoanOffer(prescreened, email)
    await approve(prescreened.id, { amount: 4000 })
    const fresh = await waitFor(async () => (await documentsAt(prescreened.id, 'offer')).find((document) => document.kind === 'loan_offer'))
    expect(fresh.done).toBe(false)
    expect((await caseOf(prescreened.id)).workflow.offer).toMatchObject({ canApprove: false, outstanding: ['Loan offer'] })
    expect((await approveOffer(officer, prescreened.id)).body.code).toBe('documents_outstanding')

    await signLoanOffer({ ...prescreened, loanOffer: fresh }, email)
    expect((await approveOffer(officer, prescreened.id)).status).toBe(200)
  })

  it('rejects: the customer turned the offer down', async () => {
    const email = 'offer-reject@example.com'
    const prescreened = await atPrescreening(email)
    await signLoanOffer(prescreened, email)
    await approve(prescreened.id)
    const rejected = await act(officer, prescreened.id, 'withdraw', { reason: 'Turned down the offer' })
    expect(rejected.status, JSON.stringify(rejected.body)).toBe(200)
    expect(rejected.body.application.status).toBe('withdrawn')
  })
})

let other
const admin2 = () => other
beforeAll(async () => {
  other = client(handler)
  await other.post('/auth/demo', { role: 'sales_manager' })
})

describe('choosing where each document goes, from Settings → Documents', () => {
  it('lists the stages and what each sends', async () => {
    const { status, body } = await admin.get('/admin/workflow/documents')
    expect(status, JSON.stringify(body)).toBe(200)
    expect(body.states.map((state) => state.id)).toContain('offer')
    expect(body.states.some((state) => state.type === 'final')).toBe(false)
    expect(body.sending.loan_offer).toEqual(expect.arrayContaining([{ stateId: 'prescreening', required: false }, { stateId: 'offer', required: true }]))
  })

  it('sends a document at the stages chosen, publishing the workflow, and says what it can’t do', async () => {
    expect((await officer.put('/admin/workflow/documents/loan_offer', { stages: [] })).status).toBe(403)
    // A stage that isn't in the workflow is refused.
    expect((await admin.put('/admin/workflow/documents/offer_letter', { stages: [{ stateId: 'nowhere', required: false }] })).status).toBe(400)

    const saved = await admin.put('/admin/workflow/documents/loan_offer', { stages: [{ stateId: 'prescreening', required: true }] })
    expect(saved.status, JSON.stringify(saved.body)).toBe(200)
    expect(saved.body.sending.loan_offer).toEqual([{ stateId: 'prescreening', required: true }])
    const { published } = (await admin.get('/admin/workflow')).body
    expect(published.definition.states.find((state) => state.id === 'offer').documents).toEqual([])
    expect(published.definition.states.find((state) => state.id === 'prescreening').documents).toEqual([{ kind: 'loan_offer', required: true }])
    expect(saved.body).toHaveProperty('openOnOlder')
  })

  it('waits while someone has a workflow draft open, so it isn’t lost', async () => {
    const { published } = (await admin.get('/admin/workflow')).body
    await admin.put('/admin/workflow/draft', { definition: published.definition })
    const refused = await admin.put('/admin/workflow/documents/loan_offer', { stages: [] })
    expect(refused.status).toBe(409)
    expect(refused.body.code).toBe('draft_open')
    await admin.del('/admin/workflow/draft')
  })
})

describe('the offer letter sent at prescreening', () => {
  it('is made there on the requested terms, signed there, and stands at the offer: Approve, nothing sent again', async () => {
    // Prescreening sends the offer letter; the offer stage keeps its default (the offer letter).
    const definition = { ...FLOW, states: FLOW.states.map((state) => (state.id === 'prescreening' ? { ...state, documents: [{ kind: 'offer_letter', required: false }] } : state.id === 'offer' ? (({ documents: _d, ...rest }) => rest)(state) : state)) }
    await saveDraftWorkflow(definition, 'Offer letter early', { id: null })
    await publishDraftWorkflow({ id: null }, 'Offer letter early')

    const email = 'letter-early@example.com'
    const { id, reference } = await submit(email)
    expect((await move(officer, id, 'prescreen')).status).toBe(200)
    await act(officer, id, 'check', { check: 'identity', done: true, note: 'NRC seen' })
    const customer = await customerFor(email)
    const letter = await waitFor(async () => (await customer.get(`/me/applications/${id}`)).body.stageDocuments?.find((document) => document.kind === 'offer_letter'))
    expect(letter).toMatchObject({ requiresSignature: true, stageLabel: 'Prescreening' })
    expect((await customer.post(`/me/applications/${id}/stage-documents/${letter.id}/sign`, { agreed: true, signature: signature() })).status).toBe(200)

    sent.length = 0
    await approve(id)
    const body = await caseOf(id)
    expect(body.application.state).toBe('offer')
    expect(offerLetterEmailed(reference)).toBe(false)
    expect(body.earlyOffer).toMatchObject({ matches: true })
    expect((await officer.post(`/applications/${id}/offer/accept-signed`, {})).status).toBe(200)
    expect((await caseOf(id)).application.state).toBe('disbursement')
  })
})

