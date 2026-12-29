import { borrower, day, expect, one, ownLoan, sql, test, unique } from './office.js'
import { apply, approve, acceptOffer, audits, card, choosePurpose, fileExternal, fillCreditorLoan, loansOf, openMine, openSettlements, paymentsOf, prove, paymentTo, recommend, refused, statusOf, submitApplication, tickOwnLoan, verifyLoan, versionOf } from './steps.js'

/* Who may do what, what can't be skipped, and two people at the same moment. Pages hide what somebody can't do; here the server is asked anyway. */

test.beforeEach(({ office }) => office.switchedOn())

const WINDOW = { viewport: { width: 1280, height: 1000 }, geolocation: { latitude: -15.4167, longitude: 28.2833, accuracy: 25 }, permissions: ['geolocation'] }
const codeOf = ({ status, body }) => [status, body?.code]

// Scenario 15.
test('two applications for the same loan, sent at the same moment: one is filed and the other is told why', async ({ applicant, browser }) => {
  const account = `ZB-${unique()}`
  const other = await browser.newPage({ ...WINDOW, baseURL: process.env.E2E_SITE_URL })
  const people = [
    [applicant, borrower('Mwila', 'Chanda')],
    [other, borrower('Towela', 'Chanda')],
  ]
  for (const [page, who] of people) {
    await apply(page, who, {
      amount: 10000,
      commitments: 700,
      submit: false,
      purpose: async () => {
        await choosePurpose(page, 'Settle loans and borrow more')
        await page.getByRole('button', { name: 'Add a loan at another institution' }).click()
        await fillCreditorLoan(page, 0, { account, settlement: 5000, repayment: 700 })
      },
    })
  }
  const refusal = 'Another open application already settles this loan.'
  const sent = await Promise.all(
    people.map(([page]) =>
      Promise.race([
        submitApplication(page).then((reference) => ({ reference })),
        page
          .getByText(refusal)
          .first()
          .waitFor({ timeout: 240000 })
          .then(() => ({ refused: true })),
      ])
    )
  )
  expect(sent.filter(({ reference }) => reference)).toHaveLength(1)
  expect(sent.filter(({ refused }) => refused)).toHaveLength(1)
  expect(await sql('SELECT application_id FROM loan_buyouts WHERE account_reference=$1', [account])).toHaveLength(1)
  // The one that was refused left nothing behind.
  const loser = people[sent.findIndex(({ refused }) => refused)][1]
  expect(await sql('SELECT id FROM applications WHERE applicant_email=$1', [loser.email])).toHaveLength(0)
  await other.close()
})

test('one of our own loans that another application settles can’t be chosen again', async ({ applicant, browser }) => {
  const who = borrower('Lushomo', 'Moonga')
  const loan = await ownLoan(who)
  await apply(applicant, who, {
    amount: 8000,
    purpose: async (page) => {
      await choosePurpose(page, 'Settle a loan you have with us')
      await tickOwnLoan(page, loan.reference)
    },
  })
  const again = await browser.newPage({ ...WINDOW, baseURL: process.env.E2E_SITE_URL })
  await apply(again, who, {
    submit: false,
    purpose: async (page) => {
      await choosePurpose(page, 'Settle a loan you have with us')
      const listed = page.getByRole('listitem').filter({ hasText: loan.reference })
      await expect(listed).toContainText('Another open application already settles this loan.')
      await expect(listed.getByRole('checkbox')).toBeDisabled()
      await choosePurpose(page, 'New loan')
    },
  })
  await again.close()
})

// Scenario 18.
test('people without the right can’t see or change settlements, whatever they send', async ({ office, applicant, browser }) => {
  const filed = await fileExternal(office, applicant, { settlement: 5000 })
  const [loan] = await loansOf(filed.id)
  const path = `/applications/${filed.id}`
  const decision = { decision: 'VERIFIED', settlementAmount: 1, balance: 1, monthlyRepayment: 0, method: 'phone', contact: 'Nobody', confirmedOn: day(), comments: 'Not allowed' }
  const start = { component: 'settlement', buyoutId: loan.id, idempotencyKey: `nobody-${unique()}` }

  // The officer prepares the case; somebody else verifies the figures.
  const officer = await openSettlements(office, 'officer', filed.id)
  await expect(card(officer, filed.loan).getByText('Waiting to be verified').first()).toBeVisible()
  await expect(card(officer, filed.loan).getByRole('button', { name: /^Verify/ })).toBeHidden()
  expect(codeOf(await office.ask('officer', 'POST', `${path}/buyouts/${loan.id}/decision`, decision))).toEqual([403, 'forbidden'])

  // The verification officer verifies, and does nothing else.
  const verifier = await openSettlements(office, 'verifier', filed.id)
  await expect(card(verifier, filed.loan).getByRole('button', { name: /^Verify/ })).toBeVisible()
  for (const name of ['Change the purpose', 'Add a loan', 'Start payment']) await expect(verifier.getByRole('button', { name: new RegExp(`^${name}`) })).toBeHidden()
  expect(codeOf(await office.ask('verifier', 'POST', `${path}/settlements`, start))).toEqual([403, 'forbidden'])
  expect(codeOf(await office.ask('verifier', 'PUT', `${path}/purpose`, { purpose: 'NORMAL_LOAN' }))).toEqual([403, 'forbidden'])
  expect(codeOf(await office.ask('verifier', 'PUT', '/settings/loanPurposes', {}))).toEqual([403, 'forbidden'])
  expect((await office.ask('officer', 'POST', '/settings/loanPurposes/activation', { enabled: false, note: 'No' })).status).toBe(403)

  // A sales agent has no part in it at all.
  const agent = await office.page('agent')
  await agent.goto('/admin')
  await expect(agent.getByRole('navigation').first()).toBeVisible()
  await expect(agent.getByRole('link', { name: 'Settlements' })).toHaveCount(0)
  await agent.goto('/admin/settlements')
  await expect(agent.getByRole('button', { name: 'Export CSV' })).toHaveCount(0)
  for (const [method, where, body] of [
    ['GET', `${path}/obligations`],
    ['POST', `${path}/buyouts/${loan.id}/decision`, decision],
    ['POST', `${path}/settlements`, start],
    ['GET', '/reports/obligations'],
  ])
    expect([403, 404], `${method} ${where}`).toContain((await office.ask('agent', method, where, body)).status)

  // Another applicant, signed in to their own applications, can't reach this one.
  const stranger = borrower('Emeldah', 'Zulu')
  await ownLoan(stranger)
  const other = await browser.newPage({ ...WINDOW, baseURL: process.env.E2E_SITE_URL })
  await openMine(other, stranger, 20000)
  const mine = `/api/v1/me/applications/${filed.id}`
  expect((await other.request.get(`${mine}/obligations`)).status()).toBe(404)
  expect((await other.request.post(`${mine}/buyouts/${loan.id}/quotation`, { multipart: { file: { name: 'q.pdf', mimeType: 'application/pdf', buffer: Buffer.from('%PDF-1.4\n%%EOF\n') }, settlementAmount: '1', quotationIssuedOn: day() } })).status()).toBe(404)
  await other.context().clearCookies()
  for (const where of [`${mine}/obligations`, `/api/v1${path}/obligations`, '/api/v1/reports/obligations', '/api/v1/settings/loanPurposes']) expect((await other.request.get(where)).status(), where).toBe(401)
  await other.close()

  expect(await loansOf(filed.id)).toEqual([loan])
  expect(await paymentsOf(filed.id)).toHaveLength(0)
  expect(await audits(filed.id)).not.toContain('settlement_verification')
})

// Scenario 19.
test('no step can be skipped: not on the pages, not through the API and not in the database', async ({ office, applicant }) => {
  const filed = await fileExternal(office, applicant, { topUp: true, amount: 10000, settlement: 5000 })
  const path = `/applications/${filed.id}`
  const [loan] = await loansOf(filed.id)
  const act = async (who, actionId, more) => codeOf(await office.ask(who, 'POST', `${path}/actions`, { action: 'transition', actionId, version: await versionOf(filed.id), ...more }))
  const start = async (component) => codeOf(await office.ask('officer', 'POST', `${path}/settlements`, { component, ...(component === 'settlement' ? { buyoutId: loan.id } : {}), idempotencyKey: `skip-${unique()}` }))
  const write = (change) => sql(`UPDATE applications SET ${change} WHERE id=$1`, [filed.id])

  // Nothing is paid before an approval, and nothing is approved before the figures are verified.
  expect(await start('settlement')).toEqual([409, 'invalid_state'])
  await recommend(office, filed.id)
  expect(await act('approver', 'approve', { rationale: 'Skipping the checks' })).toEqual([409, 'obligations_open'])
  await expect(write("status='approved', state='approved'")).rejects.toThrow(/can only be approved, booked or paid out once those are checked/)
  await expect(write("lms_sync_status='sending'")).rejects.toThrow(/once those are checked/)
  expect(await statusOf(filed.id)).toBe('pending_approval')

  await verifyLoan(await openSettlements(office, 'verifier', filed.id), filed.loan, filed)
  // Whoever recommended the case can't approve it.
  expect((await act('officer', 'approve', { rationale: 'My own case' }))[0]).toBe(403)
  await approve(office, filed.id)
  expect(await start('settlement')).toEqual([409, 'invalid_state'])
  await acceptOffer(applicant, filed.who, filed.amount)

  // Accepted: the creditor comes first, then the top-up, then the case.
  expect(await start('top_up')).toEqual([409, 'settlement_incomplete'])
  expect((await act('officer', 'pay_out'))[0]).toBe(409)
  await expect(write("status='disbursed'")).rejects.toThrow(/once those are checked/)
  const officer = await openSettlements(office, 'officer', filed.id)
  await expect(officer.getByRole('button', { name: 'Start the top-up' })).toBeHidden()

  // The amount paid is the verified one, whatever is sent with the request.
  const { payment } = await office.call('officer', 'POST', `${path}/settlements`, { component: 'settlement', buyoutId: loan.id, amount: 1, beneficiary: 'Somebody Else', idempotencyKey: `real-${unique()}` })
  expect(await paymentsOf(filed.id)).toMatchObject([{ id: payment.id, amount: '5000.00', status: 'initiated', confirmed_amount: null }])
  const confirm = { paymentReference: `BANK-${unique()}`, paymentDate: day(), confirmationReference: 'ZB-9' }
  expect(codeOf(await office.ask('checker', 'POST', `${path}/settlements/${payment.id}/confirm`, confirm))).toEqual([409, 'proof_missing'])
  await openSettlements(office, 'officer', filed.id)
  await prove(officer, paymentTo(officer, filed.account))
  expect(codeOf(await office.ask('officer', 'POST', `${path}/settlements/${payment.id}/confirm`, confirm))).toEqual([403, 'four_eyes'])
  // On the page the form says who can't, and shows the refusal.
  await refused(officer, paymentTo(officer, filed.account), 'Confirm payment', { paymentReference: confirm.paymentReference, paymentDate: day(), confirmationReference: 'ZB-9' }, 'Confirm payment', /different person/)
  expect(await paymentsOf(filed.id)).toMatchObject([{ status: 'initiated', confirmed_amount: null }])

  // Records of money and of what was checked can't be rewritten, and a case with a payment can't be closed.
  await expect(sql("UPDATE loan_settlements SET amount=1 WHERE application_id=$1", [filed.id])).rejects.toThrow()
  await expect(sql("DELETE FROM obligation_reviews WHERE application_id=$1", [filed.id])).rejects.toThrow()
  await expect(write("status='withdrawn'")).rejects.toThrow(/can not be closed/)
  expect(await start('top_up')).toEqual([409, 'settlement_incomplete'])
  expect(await statusOf(filed.id)).toBe('accepted')
  expect((await one('SELECT count(*)::int AS n FROM loan_settlements WHERE application_id=$1', [filed.id])).n).toBe(1)
})
