import crypto from 'node:crypto'
import { borrower, expect, one, sql, test } from './office.js'
import { act, apply, approve, card, caseOf, choosePurpose, fillReportedAccount, openSettlements, recommend, statusOf, take } from './steps.js'

/* What the credit bureau reports, beside what the applicant declared. The bureau's own report never changes. */

test.beforeEach(({ office }) => office.switchedOn())

const reported = (accountNo, accountStatus, balanceAmount) => ({
  accountNo,
  accountStatus,
  balanceAmount,
  currency: 'ZMW',
  accountType: 'Installment',
  arrearAmount: balanceAmount,
  arrearDays: balanceAmount ? 150 : 0,
  worstArrear: 150,
  tradeSector: 'MicroFinance Sector',
  createdDate: '2025-09-19T14:57:00+00:00',
})

/** Files a made-up credit report on the case, in the shape a credit check stores it. */
const fileReport = (id, who, accountList) =>
  sql("INSERT INTO crb_reports (application_id, provider, score, report) VALUES ($1, 'product109', 549, $2)", [
    id,
    {
      product: '109',
      found: true,
      responseCode: 200,
      identity: { requestedNrc: who.nrc, reportedNrc: who.nrc, mismatch: false, reportedName: who.name },
      reportData: { personalProfile: { nationalID: who.nrc, fullName: who.name }, accountList },
    },
  ])

const reportsOf = (id) => sql('SELECT id, report::text AS report FROM crb_reports WHERE application_id=$1 ORDER BY created_at, id', [id])

test('the credit report is compared with what was declared, and stays as it was', async ({ office, applicant }) => {
  const who = borrower('Natasha', 'Phiri')
  const declared = `106${crypto.randomInt(1000, 9999)}579`
  const masked = '106XXXX579'
  const unmentioned = '208XXXX314'
  const reference = await apply(applicant, who, {
    amount: 5000,
    purpose: async (page) => {
      await choosePurpose(page, 'Apply with a clearance letter')
      await fillReportedAccount(page, 0, { account: declared, balance: 7000, letter: null })
    },
  })
  const { id } = await caseOf(reference)
  await take(office, id)
  await fileReport(id, who, [reported(masked, 'WRITTEN OFF', 7388), reported(unmentioned, 'DEFAULT', 2150)])
  const original = (await reportsOf(id)).at(-1)

  const officer = await openSettlements(office, 'officer', id)
  const check = officer.getByRole('button', { name: 'Check the stored report' })
  await check.click()

  // The declared account is recognised under the bureau's masked number, with the bureau's status and balance.
  const first = card(officer, `Kafue Finance, ${declared}`)
  await expect(first).toContainText('K7,388.00')
  await expect(first).toContainText(/written off/i)
  // The one the applicant left out is added, and holds the approval.
  const second = card(officer, new RegExp(unmentioned))
  await expect(second).toContainText('From the credit report')
  await expect(second).toContainText('K2,150.00')
  await expect(officer.getByRole('list', { name: 'Still needed' })).toContainText(unmentioned)
  await expect(officer.getByRole('list', { name: 'Still needed' })).toContainText('holds approval')

  // What staff decide is kept beside the report, and looking twice adds nothing.
  await act(officer, second, 'Assess the risk', { outcome: { choice: 'Acceptable' }, note: 'A disputed fee, seen on the statement' }, 'Save assessment')
  await check.click()
  await expect(officer.getByText('Nothing new on the stored report')).toBeVisible()
  await expect(second).toContainText('Assessed as acceptable')
  expect((await one('SELECT count(*)::int AS count FROM non_performing_accounts WHERE application_id=$1', [id])).count).toBe(2)

  // A newer report that shows the debt paid is a second record. The first says what it always said.
  await fileReport(id, who, [reported(masked, 'PAID UP', 0), reported(unmentioned, 'DEFAULT', 2150)])
  await check.click()
  await expect(first).toContainText('Updated at the bureau')
  await recommend(office, id)
  await approve(office, id)
  expect(await statusOf(id)).toBe('approved')
  const kept = await reportsOf(id)
  expect(kept.length).toBeGreaterThanOrEqual(2)
  expect(kept.find((report) => report.id === original.id)).toEqual(original)
})
