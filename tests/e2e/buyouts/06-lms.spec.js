import { borrower, day, expect, lms, one, ownLoan, paper, sql, test, unique } from './office.js'
import { act, apply, card, caseOf, choosePurpose, closeLoan, openMine, openSettlements, money, pay, payOut, payTopUp, readyToPay, refused, take, tickOwnLoan, toAccepted, verifyLoan } from './steps.js'

/*
 * Booking the new loan in the LMS, against a simulator that fails the way an LMS can
 * (backend/tests/lms_simulator.py). Nothing here says anything about the lender's real LMS.
 */

const METHODS = { login: '/api/method/simulator.login', upload: '/api/method/simulator.upload', create: '/api/method/simulator.create', byEmail: '/api/method/simulator.by_email' }
const BALANCE = { loansMethod: '/api/method/simulator.loans', balanceMethod: '/api/method/simulator.balance' }
const connection = (changes = {}) => ({
  enabled: true,
  provider: 'frappe',
  baseUrl: process.env.E2E_LMS_URL,
  authMethod: 'token',
  apiKey: 'simulator-key',
  apiSecret: 'simulator-secret',
  timeoutSeconds: 5,
  methods: METHODS,
  referenceField: 'los_reference',
  statusField: 'status',
  disbursedStatuses: ['Disbursed'],
  ...changes,
})

test.beforeEach(async ({ office }) => {
  await office.switchedOn()
  await lms('reset', {})
  // The simulator starts numbering again, and the real one wouldn't: a number another case has is refused.
  await sql("UPDATE applications SET lms_reference=lms_reference || '-' || left(id::text, 8) WHERE lms_reference ~ '^SIM-[0-9]+$'")
  await sql("UPDATE lms_manual_bookings SET lms_reference=lms_reference || '-' || left(id::text, 8) WHERE lms_reference ~ '^SIM-[0-9]+$'")
  await office.call('admin', 'PUT', '/settings/lmsConnection', connection())
})
test.afterEach(async ({ office }) => {
  await office.call('admin', 'PUT', '/settings/lmsConnection', connection({ enabled: false }))
})

const syncOf = (id) => one('SELECT lms_sync_status AS status, lms_reference AS reference FROM applications WHERE id=$1', [id])
const bookings = async (reference) => (await lms('state')).booked.filter((row) => Object.values(row).includes(reference))

/** The Workflow tab's card about the LMS, where a loan is sent. */
const openLms = async (office, id) => {
  const officer = await office.page('officer')
  await officer.goto(`/admin/applications/${id}`)
  await officer.getByRole('navigation', { name: 'Case sections' }).getByRole('button', { name: 'Workflow' }).click()
  return officer
}

// Scenarios 16 and 17.
test('a booking the LMS refuses holds the top-up until it succeeds, and then everything is paid', async ({ office, applicant }) => {
  const filed = await readyToPay(office, applicant, { topUp: true, amount: 10000, settlement: 5000 })
  // Nothing is sent to the LMS while the old loan is still owed.
  expect(await bookings(filed.reference)).toHaveLength(0)
  await lms('fail', { operation: 'create', how: 'refuse', times: 5 })
  const { checker } = await pay(office, filed.id, filed.loan, filed.account)
  await expect.poll(async () => (await syncOf(filed.id)).status).toBe('failed')
  expect(await bookings(filed.reference)).toHaveLength(0)

  const officer = await openSettlements(office, 'officer', filed.id)
  await expect(officer.getByText('Not booked: the LMS refused it')).toBeVisible()
  await expect(officer.getByRole('button', { name: 'Start the top-up' })).toBeHidden()
  const early = await office.ask('officer', 'POST', `/applications/${filed.id}/settlements`, { component: 'top_up', idempotencyKey: `early-${unique()}` })
  expect([early.status, early.body.code]).toEqual([409, 'not_booked'])
  // The creditor's payment stands: it isn't asked for again.
  await expect(card(officer, filed.loan).getByText('Paid in full')).toBeVisible()

  await lms('fail', { operation: 'create', how: 'refuse', times: 0 })
  await openLms(office, filed.id)
  await officer.getByRole('button', { name: 'Try again' }).click()
  await expect.poll(async () => (await syncOf(filed.id)).status).toBe('synced')
  const [booked] = await bookings(filed.reference)
  expect((await syncOf(filed.id)).reference).toBe(booked.name)

  // Scenario 17: the top-up, its reconciliation and the case's last step.
  await payTopUp(office, filed.id)
  await openSettlements(office, 'checker', filed.id)
  await expect(checker.getByText('Booked', { exact: true })).toBeVisible()
  await act(checker, checker.getByRole('article', { name: /^Top-up to/ }), 'Reconcile', { reference: 'GL-77', note: 'Agrees with the bank statement' }, 'Mark as reconciled')
  await closeLoan(checker, filed.loan)
  await payOut(office, filed.id)
  const { split } = await office.call('admin', 'GET', `/applications/${filed.id}/obligations`)
  const payments = await sql("SELECT component, confirmed_amount, reconciled_at FROM loan_settlements WHERE application_id=$1 AND status='confirmed' ORDER BY initiated_at", [filed.id])
  expect(payments.map((payment) => Number(payment.confirmed_amount))).toEqual([5000, Number(split.additionalFunds)])
  expect(payments.every((payment) => payment.reconciled_at)).toBe(true)
  // Every kwacha of the loan went somewhere: the bank, the charges or the applicant.
  expect(5000 + Number(split.deductionsTotal) + Number(split.additionalFunds)).toBe(filed.amount)
  await openMine(applicant, filed.who, filed.amount)
  await expect(applicant.getByText(`${money(split.additionalFunds)} was paid to you on`)).toBeVisible()
  expect(await bookings(filed.reference)).toHaveLength(1)
})

test('a booking whose answer was lost is never sent twice, and can be recorded by two people', async ({ office, applicant }) => {
  const filed = await readyToPay(office, applicant, { topUp: true, amount: 10000, settlement: 5000 })
  await lms('fail', { operation: 'create', how: 'lost', times: 1 })
  await pay(office, filed.id, filed.loan, filed.account)
  await expect.poll(async () => (await syncOf(filed.id)).status).toBe('uncertain')
  const [booked] = await bookings(filed.reference)
  expect(booked).toBeTruthy()

  const officer = await openSettlements(office, 'officer', filed.id)
  await expect(officer.getByText('Not confirmed', { exact: true })).toBeVisible()
  const record = { lmsReference: booked.name, bookedOn: day(), amount: filed.amount, file: paper('lms-screen'), note: 'Found in the LMS' }
  // An amount other than the approved one is refused.
  await refused(officer, officer.locator('body'), 'Record a booking made by hand', { ...record, amount: filed.amount - 1, file: paper('lms-screen') }, 'Record booking', /was approved/)
  await act(officer, officer.locator('body'), 'Record a booking made by hand', record, 'Record booking')
  await refused(officer, officer.locator('body'), 'Check this booking', { decision: { choice: 'It is there' }, note: 'I booked it' }, 'Save', /different person|somebody else|someone else/i)
  expect((await syncOf(filed.id)).status).toBe('uncertain')
  const checker = await openSettlements(office, 'checker', filed.id)
  await act(checker, checker.locator('body'), 'Check this booking', { decision: { choice: 'It is there' }, note: 'Looked it up' }, 'Save')
  expect(await syncOf(filed.id)).toEqual({ status: 'synced', reference: booked.name })
  expect(await bookings(filed.reference)).toHaveLength(1)
  await payTopUp(office, filed.id)
})

test('the balance of our own loan comes from the LMS where it can give one', async ({ office, applicant }) => {
  await office.rules({ lms: BALANCE })
  try {
    const who = borrower('Kondwani', 'Sakala')
    const old = await ownLoan(who, { amount: 6000 })
    await lms('lend', { name: old.lms_reference, id_number: who.nrc, loan_amount: 6000, outstanding_balance: 3900, settlement_amount: 4000, monthly_repayment: 600 })
    const reference = await apply(applicant, who, {
      amount: 9000,
      commitments: 600,
      purpose: async (page) => {
        await choosePurpose(page, 'Settle loans and borrow more')
        const listed = await tickOwnLoan(page, old.reference)
        await expect(listed).toContainText('Settlement today: K4,000')
      },
      terms: (page) => expect(page.getByRole('region', { name: 'What this loan settles' }).getByText(`− ${money(4000)}`)).toBeVisible(),
    })
    const { id } = await caseOf(reference)
    await take(office, id)
    const verifier = await openSettlements(office, 'verifier', id)
    await expect(card(verifier, /^Our loan/).getByText(/The LMS itself/)).toBeVisible()
    await expect(card(verifier, /^Our loan/).getByRole('row', { name: /To settle it/ })).toContainText(money(4000))
    await verifyLoan(verifier, /^Our loan/, { settlement: 4000, balance: 3900, repayment: 600, ours: true })
    await toAccepted(office, applicant, who, { id, amount: 9000 })
  } finally {
    await office.rules({ lms: { loansMethod: '', balanceMethod: '' } })
  }
})
