import { day, expect, borrower, one, ownLoan, paper, test, unique } from './office.js'
import { act, approve, audits, card, caseOf, apply, choosePurpose, fileExternal, fillReportedAccount, loansOf, openSettlements, readyToPay, recordFigures, statusOf, take, toldApplicant, verifyLoan } from './steps.js'

/* What staff can put right on a case before it is paid: its purpose, its loans, its letters, its rules and its approval. */

test.beforeEach(({ office }) => office.switchedOn())

test('an officer adds and takes off loans, changes the purpose and moves the case to the current rules', async ({ office, applicant }) => {
  const who = borrower('Mutinta', 'Hamoonga')
  const ours = await ownLoan(who)
  const filed = await fileExternal(office, applicant, { who })
  const officer = await openSettlements(office, 'officer', filed.id)
  const body = officer.locator('body')

  const account = `CC-${unique()}`
  const other = `Copperbelt Credit, ${account}`
  const details = { institution: 'Copperbelt Credit', accountReference: account, contactPhone: '0212000000', originalAmount: 4000, outstandingBalance: 2000, settlementAmount: 2000, monthlyRepayment: 250, remainingTenure: 9, quotationIssuedOn: day(-1) }
  await act(officer, body, 'Add a loan elsewhere', details, 'Add loan')
  await expect(card(officer, other)).toContainText('No settlement quotation on file')
  await act(officer, card(officer, other), 'Upload quotation', { file: paper('quotation'), quotationIssuedOn: day(-1) }, 'Upload quotation')
  await verifyLoan(await openSettlements(office, 'verifier', filed.id), other, { settlement: 2000, repayment: 250 })

  // Our own loans can be added only once the purpose takes them, and only the applicant's are offered.
  await openSettlements(office, 'officer', filed.id)
  await expect(officer.getByRole('button', { name: 'Add a loan with us' })).toBeHidden()
  await act(officer, body, 'Change purpose', { purpose: { option: 'LOAN_CONSOLIDATION' }, reason: 'They asked to combine all their loans' }, 'Change purpose')
  expect((await one('SELECT purpose FROM application_purposes WHERE application_id=$1', [filed.id])).purpose).toBe('LOAN_CONSOLIDATION')
  await act(officer, body, 'Add a loan with us', { loanId: { option: ours.id } }, 'Add loan')
  await recordFigures(officer, new RegExp(ours.reference), { settlement: 3000, repayment: 300 })

  await act(officer, card(officer, other), 'Take off', { reason: 'Already repaid by the applicant' }, 'Take it off')
  const loans = await loansOf(filed.id)
  expect(loans.map(({ kind, status }) => [kind, status])).toEqual([['external', 'active'], ['external', 'released'], ['internal', 'active']])

  // New rules leave the case alone until somebody who approves loans moves it.
  const policyOf = async () => (await one('SELECT policy_version FROM application_purposes WHERE application_id=$1', [filed.id])).policy_version
  const filedUnder = await policyOf()
  const days = 20 + Math.floor(Math.random() * 9)
  await office.rules({ buyouts: { verificationDays: days } })
  expect(await policyOf()).toBe(filedUnder)
  const approver = await openSettlements(office, 'approver', filed.id)
  await act(approver, approver.locator('body'), 'Use the current rules', { reason: 'The committee changed the rules this week' }, 'Use the current rules')
  expect(await policyOf()).toBeGreaterThan(filedUnder)
  expect(await audits(filed.id)).toEqual(expect.arrayContaining(['purpose_changed', 'policy_changed']))
  const told = await toldApplicant(filed.id)
  expect(told).toContain('Your loan purpose is now “Combine several loans into one”')
  expect(told).not.toContain('They asked to combine')
  await office.rules({ buyouts: { verificationDays: 30 } })
})

test('an officer adds a reported account and uploads the letter the applicant brought in', async ({ office, applicant }) => {
  const who = borrower('Mwila', 'Chanda')
  const account = `KF-${unique()}`
  const reference = await apply(applicant, who, {
    amount: 5000,
    purpose: async (page) => {
      await choosePurpose(page, 'Apply with a clearance letter')
      await fillReportedAccount(page, 0, { account, letter: null })
    },
  })
  const { id } = await caseOf(reference)
  await take(office, id)
  const officer = await openSettlements(office, 'officer', id)
  const first = `Kafue Finance, ${account}`
  await act(officer, card(officer, first), 'Add a letter', { file: paper('letter'), referenceNo: 'KF/CL/90', issuedOn: day(-4), clearedOn: day(-8) }, 'Upload letter')
  await expect(card(officer, first).getByText('Letter waiting to be verified').first()).toBeVisible()
  const second = `LC-${unique()}`
  await act(officer, officer.locator('body'), 'Add a reported account', { institution: 'Luapula Credit', accountReference: second, balance: 900 }, 'Add account')
  await expect(card(officer, `Luapula Credit, ${second}`)).toBeVisible()
  const letter = await one('SELECT status, uploaded_by_name FROM clearance_letters WHERE application_id=$1', [id])
  expect(letter).toEqual({ status: 'PENDING_VERIFICATION', uploaded_by_name: 'Oscar Officer' })
})

test('an approval is taken back, and nothing is paid until it is given again', async ({ office, applicant }) => {
  const filed = await readyToPay(office, applicant)
  const approver = await openSettlements(office, 'approver', filed.id)
  await act(approver, approver.locator('body'), 'Take the approval back', { reason: 'Approved for the wrong term' }, 'Take it back')
  expect(await statusOf(filed.id)).toBe('pending_approval')
  expect(await audits(filed.id)).toContain('approval_reopened')
  // Nothing can be paid on the approval that was taken back.
  const [loan] = await loansOf(filed.id)
  const early = await office.ask('officer', 'POST', `/applications/${filed.id}/settlements`, { component: 'settlement', buyoutId: loan.id, idempotencyKey: `early-${unique()}` })
  expect(early.status).toBe(409)
  await approve(office, filed.id)
  expect(await statusOf(filed.id)).toBe('approved')
})
