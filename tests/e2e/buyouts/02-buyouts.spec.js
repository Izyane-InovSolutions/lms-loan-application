import { borrower, expect, one, ownLoan, sql, test, unique } from './office.js'
import {
  acceptOffer,
  apply,
  approve,
  audits,
  card,
  caseOf,
  choosePurpose,
  closeLoan,
  emailsTo,
  fileExternal,
  loansOf,
  money,
  openMine,
  openSettlements,
  pay,
  payOut,
  payTopUp,
  paymentsOf,
  recommend,
  recordFigures,
  statusOf,
  take,
  tickOwnLoan,
  toAccepted,
  topUp,
  verifyLoan,
} from './steps.js'

/* Loans settled without anything left for the applicant, and with a top-up. */

test.beforeEach(({ office }) => office.switchedOn())

// Scenario 3.
test('a loan at another institution is bought out, without a top-up', async ({ office, applicant }) => {
  const filed = await fileExternal(office, applicant, { settlement: 5000, repayment: 700 })
  expect(await loansOf(filed.id)).toMatchObject([{ kind: 'external', institution: 'Zambezi Bank', stated_settlement: '5000.00', verification_status: 'PENDING_VERIFICATION' }])
  const { purpose, policy_version: version } = await one('SELECT purpose, policy_version FROM application_purposes WHERE application_id=$1', [filed.id])
  expect(purpose).toBe('EXTERNAL_LOAN_BUYOUT')
  expect(version).toBeGreaterThan(0)

  const verifier = await openSettlements(office, 'verifier', filed.id)
  await verifyLoan(verifier, filed.loan, filed)
  // No terms are saved yet: what is left is the charge to come, which is neither a fault nor the applicant's money.
  await expect(verifier.getByText('The charges aren’t saved yet')).toBeVisible()
  await expect(verifier.getByText('This split can’t be approved or paid')).toBeHidden()
  await toAccepted(office, applicant, filed.who, filed)
  // The amount is exactly the settlement and the product's own charge, so nothing is left.
  const { split } = await office.call('admin', 'GET', `/applications/${filed.id}/obligations`)
  expect(Number(split.settlements) + split.deductions.reduce((sum, charge) => sum + Number(charge.amount), 0) + Number(split.additionalFunds)).toBe(filed.amount)
  expect(Number(split.additionalFunds)).toBeLessThanOrEqual(1)

  const { checker } = await pay(office, filed.id, filed.loan, filed.account)
  await closeLoan(checker, filed.loan)
  expect(await paymentsOf(filed.id)).toMatchObject([{ component: 'settlement', status: 'confirmed', amount: '5000.00', confirmed_amount: '5000.00' }])
  expect((await loansOf(filed.id))[0].status).toBe('settled')
  expect(await audits(filed.id)).toEqual(expect.arrayContaining(['settlement_verification', 'settlement_started', 'settlement_evidence_added', 'settlement_confirmed', 'facility_settled']))

  await openMine(applicant, filed.who, filed.amount)
  await expect(applicant.getByText('Paid and closed')).toBeVisible()
  await expect(applicant.getByText('Confirmed', { exact: true })).toBeVisible()
  expect(await emailsTo(filed.who.email)).toEqual(expect.arrayContaining([expect.stringContaining('settlement quotation is verified'), expect.stringContaining('Your loan has been settled')]))
  await payOut(office, filed.id)
})

// Scenario 1.
test('a loan with us is bought out, without a top-up', async ({ office, applicant }) => {
  const who = borrower('Mutale', 'Phiri')
  const old = await ownLoan(who, { amount: 6000 })
  const reference = await apply(applicant, who, {
    amount: 4175,
    commitments: 600,
    purpose: async (page) => {
      await choosePurpose(page, 'Settle a loan you have with us')
      const listed = await tickOwnLoan(page, old.reference)
      // No balance comes from the LMS here, so the page doesn't make one up.
      await expect(listed.getByText('An officer will confirm what is left to pay.')).toBeVisible()
    },
    terms: (page) => expect(page.getByRole('region', { name: 'What this loan settles' }).getByText('To be confirmed').first()).toBeVisible(),
  })
  const { id } = await caseOf(reference)
  await take(office, id)
  const loan = /^Our loan/

  const officer = await openSettlements(office, 'officer', id)
  await recordFigures(officer, loan, { settlement: 4000, repayment: 600 })
  await expect(card(officer, loan).getByText('Waiting to be verified')).toBeVisible()
  const verifier = await openSettlements(office, 'verifier', id)
  await verifyLoan(verifier, loan, { settlement: 4000, repayment: 600, ours: true })
  expect((await loansOf(id))[0]).toMatchObject({ kind: 'internal', facility_application_id: old.id, verified_settlement: '4000.00', verified_by_name: 'Vera Verifier' })
  await toAccepted(office, applicant, who, { id, amount: 4175 })

  const { checker } = await pay(office, id, loan, '', { creditor: false })
  await closeLoan(checker, loan)
  expect((await loansOf(id))[0]).toMatchObject({ status: 'settled', closed_by_name: 'Chanda Checker' })
  // The old loan's own page says who settled it.
  expect((await sql('SELECT message FROM application_events WHERE application_id=$1', [old.id])).map(({ message }) => message).join()).toContain(`Loan settled by ${reference}`)
  await payOut(office, id)
})

// Scenario 2.
test('a loan with us is bought out with a top-up', async ({ office, applicant }) => {
  const who = borrower('Chipo', 'Zulu')
  const old = await ownLoan(who, { amount: 6000 })
  const reference = await apply(applicant, who, {
    amount: 9000,
    commitments: 600,
    purpose: async (page) => {
      await choosePurpose(page, 'Settle loans and borrow more')
      await tickOwnLoan(page, old.reference)
    },
  })
  const { id } = await caseOf(reference)
  await take(office, id)
  await recordFigures(await openSettlements(office, 'officer', id), /^Our loan/, { settlement: 4000, repayment: 600 })
  await verifyLoan(await openSettlements(office, 'verifier', id), /^Our loan/, { settlement: 4000, repayment: 600, ours: true })
  await toAccepted(office, applicant, who, { id, amount: 9000 })
  const { split } = await office.call('admin', 'GET', `/applications/${id}/obligations`)

  // Nothing for the applicant before the old loan is paid: not on the page, nor past it.
  const before = await openSettlements(office, 'officer', id)
  await expect(before.getByText('Waits until everything in the list above is done.')).toBeVisible()
  await expect(before.getByRole('button', { name: 'Start the top-up' })).toBeHidden()
  const early = await office.ask('officer', 'POST', `/applications/${id}/settlements`, { component: 'top_up', idempotencyKey: `early-${unique()}` })
  expect([early.status, early.body.code]).toEqual([409, 'settlement_incomplete'])

  await pay(office, id, /^Our loan/, '', { creditor: false })
  const { checker } = await payTopUp(office, id)
  await expect(topUp(checker).getByText('Paid in full')).toBeVisible()
  expect((await paymentsOf(id)).map(({ component, status, amount }) => [component, status, Number(amount)])).toEqual([
    ['settlement', 'confirmed', 4000],
    ['top_up', 'confirmed', Number(split.additionalFunds)],
  ])
  await openMine(applicant, who, 9000)
  await expect(applicant.getByText(`${money(split.additionalFunds)} was paid to you on`)).toBeVisible()
  expect(await emailsTo(who.email)).toEqual(expect.arrayContaining([expect.stringContaining('Your top-up has been paid')]))
})

// Scenario 4, with the whole review on the pages.
test('a loan at another institution is bought out with a top-up, all of it on the pages', async ({ office, applicant }) => {
  const filed = await fileExternal(office, applicant, { topUp: true, amount: 10000, settlement: 5000 })
  await verifyLoan(await openSettlements(office, 'verifier', filed.id), filed.loan, filed)

  const officer = await office.page('officer')
  await officer.goto(`/admin/applications/${filed.id}`)
  const sections = officer.getByRole('navigation', { name: 'Case sections' })
  const stageDone = async () => {
    await officer.getByRole('button', { name: 'Approve', exact: true }).first().click()
    const dialog = officer.getByRole('dialog')
    if (await dialog.isVisible().catch(() => false)) await dialog.getByRole('button', { name: /Approve|Confirm|Move on/ }).last().click()
    await expect(dialog).toBeHidden()
  }
  await sections.getByRole('button', { name: /^Loan terms/ }).click()
  await officer.getByRole('button', { name: 'Save terms' }).click()
  await expect(officer.getByText('Saved.', { exact: true })).toBeVisible()
  await stageDone()
  await sections.getByRole('button', { name: /^Underwriting/ }).click()
  const verify = officer.getByRole('button', { name: 'Verify', exact: true })
  await expect(verify.first()).toBeVisible()
  for (let left = await verify.count(); left > 0; left -= 1) {
    await verify.first().click()
    await expect(verify).toHaveCount(left - 1)
  }
  await stageDone()
  await officer.getByRole('button', { name: 'Recommend' }).click()
  await officer.locator('#action-rationale').fill('Affordable on verified income.')
  await officer.getByRole('dialog').getByRole('button', { name: 'Approve', exact: true }).click()
  await expect(officer.getByText(/a colleague makes the decision/)).toBeVisible()

  // The approver sees the affordability before and after, and where the money goes.
  const approver = await openSettlements(office, 'approver', filed.id)
  await expect(approver.getByRole('row', { name: /As it is today/ })).toContainText(money(700))
  await expect(approver.getByRole('row', { name: /With every loan settled/ })).toContainText(money(0))
  await approver.getByRole('button', { name: 'Decide' }).click()
  await approver.locator('#action-rationale').fill('Agree.')
  await approver.getByRole('dialog').getByRole('button', { name: 'Approve' }).click()
  await expect(approver.getByText(/Waiting for the customer/)).toBeVisible()

  await acceptOffer(applicant, filed.who, filed.amount)
  const { checker } = await pay(office, filed.id, filed.loan, filed.account)
  await payTopUp(office, filed.id)
  await openSettlements(office, 'checker', filed.id)
  await closeLoan(checker, filed.loan)
  await payOut(office, filed.id)
  const kinds = (await sql('SELECT stage FROM affordability_assessments WHERE application_id=$1 ORDER BY created_at', [filed.id])).map(({ stage }) => stage)
  // The sums behind the application and behind the approval are both kept.
  expect(kinds).toEqual(['submission', 'approval'])
})

test('the rules can keep a top-up below a limit', async ({ office, applicant }) => {
  await office.rules({ buyouts: { maximumTopUp: 1000 } })
  try {
    const filed = await fileExternal(office, applicant, { topUp: true, amount: 5900, settlement: 5000 })
    await verifyLoan(await openSettlements(office, 'verifier', filed.id), filed.loan, filed)
    // The creditor now asks for less, which leaves the applicant more than the limit.
    const verifier = await openSettlements(office, 'verifier', filed.id)
    await verifyLoan(verifier, filed.loan, { ...filed, settlement: 4000, balance: 4000 })
    await expect(verifier.getByText('This split can’t be approved or paid')).toBeVisible()
    await expect(recommend(office, filed.id).then(() => approve(office, filed.id))).rejects.toThrow(/top_up_limit|above the limit/)
    expect(await statusOf(filed.id)).not.toBe('approved')
  } finally {
    await office.rules({ buyouts: { maximumTopUp: null } })
  }
})

