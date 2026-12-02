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
 * Early offer acceptance: a document marked "Signing it accepts the offer" (Settings →
 * Documents), sent and signed before approval, accepts the offer at Offer Issuance when the
 * approved terms are the ones it was signed on; otherwise the Offer letter goes out as usual.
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
    { id: 'offer', label: 'Offer Issuance', type: 'offer', offer: { onAccept: 'disbursement' }, actions: [] },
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
})

describe('the document that accepts the offer', () => {
  it('is marked in Settings → Documents, one at most, and only one that is signed', async () => {
    const two = await admin.put('/settings/documents', {
      kinds: [
        { label: 'Loan offer', requiresSignature: true, acceptsOffer: true },
        { label: 'Second offer', requiresSignature: true, acceptsOffer: true },
      ],
    })
    expect(two.status).toBe(400)
    const saved = await admin.put('/settings/documents', {
      kinds: [
        { label: 'Loan offer', requiresSignature: true, acceptsOffer: true },
        { label: 'Info sheet', requiresSignature: false, acceptsOffer: true },
      ],
    })
    expect(saved.status, JSON.stringify(saved.body)).toBe(200)
    expect(saved.body.documents.kinds.map(({ key, acceptsOffer }) => [key, acceptsOffer])).toEqual([
      ['loan_offer', true],
      ['info_sheet', false],
    ])
    await saveDraftWorkflow(FLOW, 'Early offer', { id: null })
    await publishDraftWorkflow({ id: null }, 'Early offer')
  })
})

describe('a Loan Offer signed at prescreening', () => {
  it('stops at the offer for staff to approve, without sending the Offer letter, when the terms are the same', async () => {
    const email = 'early-same@example.com'
    const prescreened = await atPrescreening(email)
    await signLoanOffer(prescreened, email)
    sent.length = 0
    await approve(prescreened.id)

    // Never on its own: it waits at the offer, Approve offered, and the customer has nothing to accept.
    let body = await caseOf(prescreened.id)
    expect(body.application.state).toBe('offer')
    expect(body.earlyOffer).toMatchObject({ label: 'Loan offer' })
    expect(offerLetterEmailed(prescreened.reference)).toBe(false)
    const customer = await customerFor(email)
    expect((await customer.get(`/me/applications/${prescreened.id}`)).body.application.offer.byStaff).toBe(true)

    expect((await officer.post(`/applications/${prescreened.id}/offer/accept-signed`, {})).status).toBe(200)
    body = await caseOf(prescreened.id)
    expect(body.application.state).toBe('disbursement')
    expect(body.application.status).toBe('accepted')
    expect(body.application.acceptedAt).toBeTruthy()
    expect(body.events.some((event) => event.message === 'Offer accepted: the customer signed the Loan offer on these terms' && event.visibleToCustomer)).toBe(true)
    expect(body.consents.find((consent) => consent.type === 'offer')).toMatchObject({ method: 'early_offer_signed', granted: true })
    expect(offerLetterEmailed(prescreened.reference)).toBe(false)
  })

  it('sends the Offer letter as usual when the approval changed the terms', async () => {
    const email = 'early-changed@example.com'
    const prescreened = await atPrescreening(email)
    await signLoanOffer(prescreened, email)
    sent.length = 0
    const { application } = await approve(prescreened.id, { amount: 4000 })
    expect(application.approvedAmount).toBe(4000)

    const body = await caseOf(prescreened.id)
    expect(body.application).toMatchObject({ state: 'offer', status: 'approved' })
    expect(body.earlyOffer).toMatchObject({ matches: false, reason: expect.stringMatching(/K5,000 over 6 months; the approval is K4,000/) })
    expect((await officer.post(`/applications/${prescreened.id}/offer/accept-signed`, {})).status).toBe(409)
    await waitFor(() => offerLetterEmailed(prescreened.reference))
  })

  it('matches a Loan Offer made before terms were kept on amount and tenure', async () => {
    const email = 'early-older@example.com'
    const prescreened = await atPrescreening(email)
    await signLoanOffer(prescreened, email)
    // As made before this change: no terms kept with it.
    const { getDb, schema } = await import('../api/_lib/db/client.js')
    const { eq } = await import('drizzle-orm')
    const db = await getDb()
    const [row] = await db.select().from(schema.applicationDocuments).where(eq(schema.applicationDocuments.id, prescreened.loanOffer.id))
    const { terms: _terms, ...meta } = row.meta
    await db.update(schema.applicationDocuments).set({ meta }).where(eq(schema.applicationDocuments.id, row.id))
    await approve(prescreened.id)
    expect((await caseOf(prescreened.id)).earlyOffer).toMatchObject({ label: 'Loan offer' })
  })

  it('goes by amount and tenure, not a total the loan terms worked out again since', async () => {
    const email = 'early-total@example.com'
    const prescreened = await atPrescreening(email)
    await signLoanOffer(prescreened, email)
    await approve(prescreened.id)
    // The loan terms priced it afresh at approval: a different total repayable, same amount and tenure.
    const { getDb, schema } = await import('../api/_lib/db/client.js')
    const { eq } = await import('drizzle-orm')
    await (await getDb()).update(schema.applications).set({ totalRepayable: 6123.45 }).where(eq(schema.applications.id, prescreened.id))
    expect((await caseOf(prescreened.id)).earlyOffer).toMatchObject({ label: 'Loan offer', matches: true })
    expect((await officer.post(`/applications/${prescreened.id}/offer/accept-signed`, {})).status).toBe(200)
  })

  it('offers Approve once it is signed while the offer is waiting, and still waits for it', async () => {
    const email = 'early-later@example.com'
    const prescreened = await atPrescreening(email)
    await approve(prescreened.id)
    expect((await caseOf(prescreened.id)).application.state).toBe('offer')

    await signLoanOffer(prescreened, email)
    const body = await caseOf(prescreened.id)
    expect(body.application.state).toBe('offer')
    expect(body.earlyOffer).toMatchObject({ label: 'Loan offer' })
  })

  it('lets staff accept from a signed Loan Offer when it wasn’t accepted on its own', async () => {
    const setAccepts = (on) => admin.put('/settings/documents', { kinds: [{ key: 'loan_offer', label: 'Loan offer', requiresSignature: true, acceptsOffer: on }, { key: 'info_sheet', label: 'Info sheet', requiresSignature: false }] })
    expect((await setAccepts(false)).status).toBe(200)
    const email = 'early-staff@example.com'
    const prescreened = await atPrescreening(email)
    await signLoanOffer(prescreened, email)
    await approve(prescreened.id)
    let body = await caseOf(prescreened.id)
    expect(body.application.state).toBe('offer')
    expect(body.earlyOffer).toBeNull()

    expect((await setAccepts(true)).status).toBe(200)
    body = await caseOf(prescreened.id)
    expect(body.earlyOffer).toMatchObject({ label: 'Loan offer' })
    const accepted = await officer.post(`/applications/${prescreened.id}/offer/accept-signed`, {})
    expect(accepted.status, JSON.stringify(accepted.body)).toBe(200)
    expect(accepted.body.application).toMatchObject({ state: 'disbursement', status: 'accepted' })
    // Once accepted, there's nothing left to accept.
    expect((await officer.post(`/applications/${prescreened.id}/offer/accept-signed`, {})).status).toBe(409)
  })
})
