import { day, expect, one, paper, sql, test, unique } from './office.js'
import { act, audits, card, closeLoan, confirmPayment, emailsTo, loansOf, money, openMine, openSettlements, pay, payOut, payTopUp, paymentTo, paymentsOf, prove, readyToPay, refused, startPayment, statusOf, verifyLoan } from './steps.js'

/* What can go wrong between an approval and the money arriving. */

test.beforeEach(({ office }) => office.switchedOn())

// Scenario 10.
test('a settlement that changed after the approval is approved again, and the applicant agrees', async ({ office, applicant }) => {
  const filed = await readyToPay(office, applicant, { topUp: true, amount: 10000, settlement: 5000 })
  const before = (await office.call('admin', 'GET', `/applications/${filed.id}/obligations`)).split
  // The bank now asks for more.
  const verifier = await openSettlements(office, 'verifier', filed.id)
  await verifyLoan(verifier, filed.loan, { ...filed, settlement: 5400, balance: 5400, comments: 'Interest added since the quotation' })
  await expect(verifier.getByText('The split changed after the approval')).toBeVisible()

  const officer = await openSettlements(office, 'officer', filed.id)
  await expect(card(officer, filed.loan).getByRole('button', { name: /^Start payment/ })).toBeHidden()
  const { buyouts } = await office.call('officer', 'GET', `/applications/${filed.id}/obligations`)
  const blocked = await office.ask('officer', 'POST', `/applications/${filed.id}/settlements`, { component: 'settlement', buyoutId: buyouts[0].id, idempotencyKey: `early-${unique()}` })
  expect([blocked.status, blocked.body.code]).toEqual([409, 'reapproval_needed'])

  await act(officer, officer.locator('body'), 'Ask for approval of the new split', { reason: 'The bank added interest' }, 'Ask for approval')
  // Whoever asked can't decide, though the role may.
  await refused(officer, officer.getByRole('list', { name: 'Requests to approve a changed split' }), 'Decide', { decision: { choice: 'Approve' }, note: 'Fine' }, 'Save decision', /different person|somebody else|someone else/i)
  const approver = await openSettlements(office, 'approver', filed.id)
  await act(approver, approver.getByRole('list', { name: 'Requests to approve a changed split' }), 'Decide', { decision: { choice: 'Approve' }, note: 'Still within policy' }, 'Save decision')
  await expect(approver.getByText('Approved; waiting for the applicant')).toBeVisible()
  expect((await one('SELECT status FROM loan_reapprovals WHERE application_id=$1', [filed.id])).status).toBe('awaiting_applicant')

  // They get less than they signed for, so they are asked.
  await openMine(applicant, filed.who, filed.amount)
  await expect(applicant.getByRole('heading', { name: 'The amount you receive has changed' })).toBeVisible()
  await applicant.getByRole('button', { name: `Accept ${money(Number(before.additionalFunds) - 400)}` }).click()
  await expect(applicant.getByRole('heading', { name: 'The amount you receive has changed' })).toBeHidden()
  expect((await one('SELECT status FROM loan_reapprovals WHERE application_id=$1', [filed.id])).status).toBe('approved')

  const { checker } = await pay(office, filed.id, filed.loan, filed.account)
  await payTopUp(office, filed.id)
  expect((await paymentsOf(filed.id)).map(({ component, confirmed_amount: amount }) => [component, Number(amount)])).toEqual([
    ['settlement', 5400],
    ['top_up', Number(before.additionalFunds) - 400],
  ])
  await openSettlements(office, 'checker', filed.id)
  await expect(checker.getByText(`was paid`)).toBeHidden()
  const stages = (await sql('SELECT stage FROM affordability_assessments WHERE application_id=$1', [filed.id])).map(({ stage }) => stage)
  expect(stages).toContain('reapproval')
  expect(await emailsTo(filed.who.email)).toEqual(expect.arrayContaining([expect.stringContaining('The amount you will receive has changed')]))
})

// Scenario 11.
test('a payment that failed is started again, and the first stays on file', async ({ office, applicant }) => {
  const filed = await readyToPay(office, applicant)
  const officer = await openSettlements(office, 'officer', filed.id)
  await startPayment(officer, filed.loan)
  await act(officer, paymentTo(officer, filed.account), 'It failed', { reason: 'The bank returned it: wrong branch code' }, 'Record as failed')
  await expect(paymentTo(officer, filed.account).getByText('Failed', { exact: true })).toBeVisible()
  await expect(officer.getByText('Payments that need attention')).toBeVisible()
  expect(await statusOf(filed.id)).toBe('accepted')
  expect((await loansOf(filed.id))[0].status).toBe('active')

  await pay(office, filed.id, filed.loan, filed.account)
  expect((await paymentsOf(filed.id)).map(({ status, failure_reason: reason }) => [status, reason])).toEqual([
    ['failed', 'The bank returned it: wrong branch code'],
    ['confirmed', null],
  ])
  expect(await audits(filed.id)).toEqual(expect.arrayContaining(['settlement_failed', 'settlement_confirmed']))
  expect(await emailsTo(filed.who.email)).toEqual(expect.arrayContaining([expect.stringContaining('A payment for your loan is delayed')]))
})

// Scenario 12.
test('a payment that arrived in part leaves the rest to be paid', async ({ office, applicant }) => {
  const filed = await readyToPay(office, applicant, { settlement: 5000 })
  const officer = await openSettlements(office, 'officer', filed.id)
  await startPayment(officer, filed.loan)
  await prove(officer, paymentTo(officer, filed.account))
  const checker = await openSettlements(office, 'checker', filed.id)
  // More than was due can't have arrived.
  await refused(checker, paymentTo(checker, filed.account), 'Confirm payment', { paymentReference: 'X-1', paymentDate: day(), confirmedAmount: 5001, confirmationReference: 'C-1' }, 'Confirm payment', /can’t be confirmed/)
  await confirmPayment(checker, paymentTo(checker, filed.account), { reference: `PART-${unique()}`, amount: 3000 })
  await expect(card(checker, filed.loan).getByText(`${money(3000)}, ${money(2000)} still owing`)).toBeVisible()
  await expect(card(checker, filed.loan).getByRole('button', { name: /^Close the old loan/ })).toBeHidden()
  const early = await office.ask('checker', 'POST', `/applications/${filed.id}/buyouts/${(await loansOf(filed.id))[0].id}/close`, { reference: 'GL-1', note: 'Trying early' })
  expect(early.status).toBe(409)

  await pay(office, filed.id, filed.loan, filed.account)
  expect((await paymentsOf(filed.id)).map(({ status, amount, confirmed_amount: arrived }) => [status, Number(amount), Number(arrived)])).toEqual([
    ['partial', 5000, 3000],
    ['confirmed', 2000, 2000],
  ])
  await openSettlements(office, 'checker', filed.id)
  await closeLoan(checker, filed.loan)
  expect((await loansOf(filed.id))[0].status).toBe('settled')
})

// Scenario 13.
test('a payment that came back opens the old loan again and holds everything after it', async ({ office, applicant }) => {
  const filed = await readyToPay(office, applicant, { topUp: true, amount: 10000, settlement: 5000 })
  const { checker } = await pay(office, filed.id, filed.loan, filed.account)
  await closeLoan(checker, filed.loan)
  await act(checker, paymentTo(checker, filed.account), 'It came back', { reason: 'Recalled by the bank' }, 'Record as reversed')
  await expect(paymentTo(checker, filed.account).getByText('Reversed', { exact: true })).toBeVisible()
  expect((await loansOf(filed.id))[0]).toMatchObject({ status: 'active', closed_at: null })
  const early = await office.ask('officer', 'POST', `/applications/${filed.id}/settlements`, { component: 'top_up', idempotencyKey: `early-${unique()}` })
  expect([early.status, early.body.code]).toEqual([409, 'settlement_incomplete'])
  // Affordability counts the loan again, as it is owed again.
  const { affordability } = await office.call('admin', 'GET', `/applications/${filed.id}/obligations`)
  expect(Number(affordability.views.actual.commitments)).toBe(filed.repayment)

  await pay(office, filed.id, filed.loan, filed.account)
  await openSettlements(office, 'checker', filed.id)
  await closeLoan(checker, filed.loan)
  await payTopUp(office, filed.id)
  expect((await paymentsOf(filed.id)).map(({ component, status }) => [component, status])).toEqual([
    ['settlement', 'reversed'],
    ['settlement', 'confirmed'],
    ['top_up', 'confirmed'],
  ])
  await payOut(office, filed.id)
})

// Scenario 14.
test('the same payment or confirmation sent again changes nothing', async ({ office, applicant }) => {
  const filed = await readyToPay(office, applicant)
  const [loan] = await loansOf(filed.id)
  const path = `/applications/${filed.id}/settlements`
  const started = { component: 'settlement', buyoutId: loan.id, idempotencyKey: `twice-${unique()}` }
  const answers = await Promise.all([1, 2, 3].map(() => office.ask('officer', 'POST', path, started)))
  expect(answers.map(({ status }) => status)).toEqual([200, 200, 200])
  expect(new Set(answers.map(({ body }) => body.payment.id)).size).toBe(1)
  expect(answers.filter(({ body }) => !body.duplicate)).toHaveLength(1)
  // Another key doesn't start a second payment either, while the first is on its way.
  const other = await office.ask('officer', 'POST', path, { ...started, idempotencyKey: `other-${unique()}` })
  expect([other.status, other.body.code]).toEqual([409, 'in_progress'])
  expect(await paymentsOf(filed.id)).toHaveLength(1)

  const [payment] = await paymentsOf(filed.id)
  for (const kind of ['payment_proof', 'settlement_confirmation']) {
    const officer = await office.page('officer')
    const answer = await officer.request.post(`/api/v1${path}/${payment.id}/documents?kind=${kind}`, { multipart: { file: paper(kind) } })
    expect(answer.ok(), await answer.text()).toBe(true)
  }
  const confirmed = { paymentReference: `BANK-${unique()}`, paymentDate: day(), confirmationReference: 'ZB-1' }
  const said = await Promise.all([1, 2, 3].map(() => office.ask('checker', 'POST', `${path}/${payment.id}/confirm`, confirmed)))
  expect(said.map(({ status }) => status)).toEqual([200, 200, 200])
  expect((await sql("SELECT 1 FROM obligation_reviews WHERE application_id=$1 AND subject='payment' AND to_status='confirmed'", [filed.id])).length).toBe(1)
  expect((await audits(filed.id)).filter((action) => action === 'settlement_confirmed')).toHaveLength(1)
  expect((await emailsTo(filed.who.email)).filter((subject) => subject.includes('Your loan has been settled'))).toHaveLength(1)
  // A confirmation that says something else isn't the same one.
  const changed = await office.ask('checker', 'POST', `${path}/${payment.id}/confirm`, { ...confirmed, confirmedAmount: 4000 })
  expect(changed.status).toBe(409)
  const page = await openSettlements(office, 'officer', filed.id)
  await expect(paymentTo(page, filed.account).getByText('Paid in full')).toBeVisible()
  await expect(page.getByRole('article', { name: /^Settlement to/ })).toHaveCount(1)
})
