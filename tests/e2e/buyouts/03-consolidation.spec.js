import { borrower, expect, ownLoan, sql, test, unique } from './office.js'
import { apply, caseOf, choosePurpose, closeLoan, fillCreditorLoan, loansOf, openSettlements, pay, payOut, payTopUp, paymentsOf, recordFigures, statusOf, take, tickOwnLoan, toAccepted, verifyLoan } from './steps.js'

/* Several loans combined into one. */

test.beforeEach(({ office }) => office.switchedOn())

/** The name our own loan goes by on the Settlements tab, which is the number it has in our records or the LMS. */
const nameOf = (loan) => new RegExp(`^Our loan .*(${loan.reference}|${loan.lms_reference})`)

// Scenario 5.
test('two loans with us are combined into one', async ({ office, applicant }) => {
  const who = borrower('Natasha', 'Mwale')
  const olds = [await ownLoan(who, { amount: 3000 }), await ownLoan(who, { amount: 4000 })]
  // Somebody else's loan is never listed, whatever it is called.
  const stranger = await ownLoan(borrower('Somebody', 'Else'))
  const reference = await apply(applicant, who, {
    amount: 5200,
    commitments: 700,
    purpose: async (page) => {
      await choosePurpose(page, 'Combine several loans into one')
      await tickOwnLoan(page, olds[0].reference)
      await expect(page.getByText(stranger.reference)).toBeHidden()
      // One loan isn't a consolidation.
      await page.getByRole('button', { name: /^Continue/ }).click()
      await expect(page.getByRole('alert').filter({ hasText: /at least 2/ }).first()).toBeVisible()
      await tickOwnLoan(page, olds[1].reference)
    },
  })
  const { id } = await caseOf(reference)
  await take(office, id)
  const officer = await openSettlements(office, 'officer', id)
  await recordFigures(officer, nameOf(olds[0]), { settlement: 2000, repayment: 300 })
  await recordFigures(officer, nameOf(olds[1]), { settlement: 3000, repayment: 400 })
  const verifier = await openSettlements(office, 'verifier', id)
  await verifyLoan(verifier, nameOf(olds[0]), { settlement: 2000, repayment: 300, ours: true })
  await verifyLoan(verifier, nameOf(olds[1]), { settlement: 3000, repayment: 400, ours: true })
  await toAccepted(office, applicant, who, { id, amount: 5200 })

  const { checker } = await pay(office, id, nameOf(olds[0]), olds[0].reference, { creditor: false })
  // One of two is paid: the loan isn't paid out yet.
  const early = await office.ask('officer', 'POST', `/applications/${id}/actions`, { action: 'transition', actionId: 'pay_out', version: (await caseOf(reference)).version })
  expect(early.status).toBe(409)
  expect(await statusOf(id)).toBe('accepted')
  await pay(office, id, nameOf(olds[1]), olds[1].reference, { creditor: false })
  await openSettlements(office, 'checker', id)
  await closeLoan(checker, nameOf(olds[0]))
  await closeLoan(checker, nameOf(olds[1]))
  expect((await loansOf(id)).map(({ status }) => status)).toEqual(['settled', 'settled'])
  expect((await paymentsOf(id)).reduce((sum, payment) => sum + Number(payment.confirmed_amount), 0)).toBe(5000)
  // The loan was a little more than they took. That is the applicant's, so the case can't close over it.
  const { split } = await office.call('admin', 'GET', `/applications/${id}/obligations`)
  expect(Number(split.additionalFunds)).toBeGreaterThan(0)
  await openSettlements(office, 'officer', id)
  await expect(officer.getByRole('button', { name: 'Mark as paid out' })).toBeDisabled()
  await payTopUp(office, id)
  await payOut(office, id)
})

// Scenario 6.
test('a loan with us and one elsewhere are combined into one', async ({ office, applicant }) => {
  const who = borrower('Luyando', 'Tembo')
  const old = await ownLoan(who, { amount: 3000 })
  const account = `ZB-${unique()}`
  const reference = await apply(applicant, who, {
    amount: 5200,
    commitments: 800,
    purpose: async (page) => {
      await choosePurpose(page, 'Combine several loans into one')
      await page.getByRole('button', { name: 'Add a loan at another institution' }).click()
      await fillCreditorLoan(page, 0, { account, settlement: 3000, repayment: 500 })
      await tickOwnLoan(page, old.reference)
    },
  })
  const { id } = await caseOf(reference)
  expect((await loansOf(id)).map(({ kind }) => kind).sort()).toEqual(['external', 'internal'])
  await take(office, id)
  const theirs = `Zambezi Bank, ${account}`
  await recordFigures(await openSettlements(office, 'officer', id), nameOf(old), { settlement: 2000, repayment: 300 })
  const verifier = await openSettlements(office, 'verifier', id)
  await verifyLoan(verifier, nameOf(old), { settlement: 2000, repayment: 300, ours: true })
  await verifyLoan(verifier, theirs, { settlement: 3000, repayment: 500 })
  await toAccepted(office, applicant, who, { id, amount: 5200 })
  await pay(office, id, theirs, account)
  const { checker } = await pay(office, id, nameOf(old), old.reference, { creditor: false })
  await closeLoan(checker, theirs)
  await closeLoan(checker, nameOf(old))
  await payTopUp(office, id)
  await payOut(office, id)
  // What counted as a commitment went down as each creditor was paid, and not before.
  const { affordability } = await office.call('admin', 'GET', `/applications/${id}/obligations`)
  expect(Number(affordability.views.current.commitments)).toBe(800)
  expect(Number(affordability.views.actual.commitments)).toBe(0)
  expect(await sql("SELECT 1 FROM loan_buyouts WHERE application_id=$1 AND status='active'", [id])).toEqual([])
})
