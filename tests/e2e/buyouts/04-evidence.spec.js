import { borrower, day, expect, one, paper, sql, test, unique } from './office.js'
import { act, apply, audits, card, caseOf, choosePurpose, emailsTo, fileExternal, fillReportedAccount, openMine, openSettlements, payOut, recommend, refused, statusOf, take, toAccepted, approve, verifyLoan } from './steps.js'

/* Clearance letters and quotations: verified, rejected, replaced and out of date. */

test.beforeEach(({ office }) => office.switchedOn())

const CONFIRMED = { method: { option: 'phone' }, contact: 'Records office', confirmedOn: day(), comments: 'Called the issuer' }

/** Applies with a reported account and its letter, and has the officer take the case. */
const fileClearance = async (office, page, { amount = 5000, letter = {} } = {}) => {
  const who = borrower('Bwalya', 'Mumba')
  const account = `KF-${unique()}`
  const reference = await apply(page, who, {
    amount,
    purpose: async () => {
      await choosePurpose(page, 'Apply with a clearance letter')
      await expect(page.getByText(/A clearance letter doesn’t approve the loan/)).toBeVisible()
      await fillReportedAccount(page, 0, { account, letter })
    },
  })
  const { id } = await caseOf(reference)
  await take(office, id)
  return { who, id, reference, amount, account, name: `Kafue Finance, ${account}` }
}

// Scenario 7.
test('a non-performing account holds the approval until its letter is verified and the risk is assessed', async ({ office, applicant }) => {
  const filed = await fileClearance(office, applicant)
  const officer = await openSettlements(office, 'officer', filed.id)
  await expect(card(officer, filed.name).getByText('Letter waiting to be verified').first()).toBeVisible()
  await expect(officer.getByRole('list', { name: 'Still needed' })).toContainText('holds approval')
  expect((await one('SELECT status FROM clearance_letters WHERE application_id=$1', [filed.id])).status).toBe('PENDING_VERIFICATION')

  // Recommending or approving past it is refused by the server.
  await expect(recommend(office, filed.id).then(() => approve(office, filed.id))).rejects.toThrow()
  expect(['in_review', 'pending_approval']).toContain(await statusOf(filed.id))

  const verifier = await openSettlements(office, 'verifier', filed.id)
  await act(verifier, card(verifier, filed.name), 'Verify letter', { decision: { choice: 'Verified' }, ...CONFIRMED }, 'Save decision')
  await expect(card(verifier, filed.name).getByText('Cleared by a verified letter')).toBeVisible()
  // A verified letter isn't an approval: the case is where it was.
  expect(['in_review', 'pending_approval']).toContain(await statusOf(filed.id))
  await openSettlements(office, 'officer', filed.id)
  await act(officer, card(officer, filed.name), 'Assess the risk', { outcome: { choice: 'Acceptable' }, note: 'Settled in full, with a letter from the issuer' }, 'Save assessment')
  await toAccepted(office, applicant, filed.who, filed)
  await payOut(office, filed.id)
  expect(await audits(filed.id)).toEqual(expect.arrayContaining(['clearance_letter_verification']))
  expect(await emailsTo(filed.who.email)).toEqual(expect.arrayContaining([expect.stringContaining('Your clearance letter is verified')]))
})

// Scenario 8.
test('a rejected letter is replaced by the applicant, and both stay on file', async ({ office, applicant }) => {
  const filed = await fileClearance(office, applicant)
  const verifier = await openSettlements(office, 'verifier', filed.id)
  await act(verifier, card(verifier, filed.name), 'Verify letter', { decision: { choice: 'Rejected' }, comments: 'The issuer has no record of it' }, 'Save decision')
  await expect(card(verifier, filed.name).getByText('Letter rejected')).toBeVisible()

  // The applicant sees the decision, not the officer's comment, and sends another letter.
  await openMine(applicant, filed.who, filed.amount)
  await expect(applicant.getByText('Not accepted')).toBeVisible()
  await expect(applicant.getByText('The issuer has no record of it')).toBeHidden()
  const form = applicant.locator('form').filter({ has: applicant.getByRole('button', { name: /letter/i }) })
  await form.locator('input[type=file]').setInputFiles(paper('second-letter'))
  const text = form.getByRole('textbox')
  await text.first().fill('KF/CL/99')
  const months = form.getByRole('spinbutton', { name: 'Month' })
  for (const [index, iso] of [day(-2), day(-9)].entries()) {
    const [year, month, date] = iso.split('-')
    await months.nth(index).click()
    await applicant.keyboard.type(`${month}${date}${year}`)
  }
  await form.getByRole('button', { name: /letter/i }).last().click()
  await expect(applicant.getByText('We are checking it')).toBeVisible()
  expect((await sql('SELECT status FROM clearance_letters WHERE application_id=$1 ORDER BY created_at', [filed.id])).map(({ status }) => status)).toEqual(['REJECTED', 'PENDING_VERIFICATION'])
  expect(await emailsTo(filed.who.email)).toEqual(expect.arrayContaining([expect.stringContaining('We couldn’t accept your clearance letter')]))

  await openSettlements(office, 'verifier', filed.id)
  await expect(card(verifier, filed.name).getByText('Replaced by a newer letter')).toBeVisible()
  await act(verifier, card(verifier, filed.name), 'Verify letter', { decision: { choice: 'Verified' }, ...CONFIRMED }, 'Save decision')
  await toAccepted(office, applicant, filed.who, filed)
})

test('a letter used for somebody else is only accepted with a reason', async ({ office, applicant, browser }) => {
  const same = paper('same-letter')
  const first = await fileClearance(office, applicant, { letter: { file: same } })
  const verifier = await openSettlements(office, 'verifier', first.id)
  await act(verifier, card(verifier, first.name), 'Verify letter', { decision: { choice: 'Verified' }, ...CONFIRMED }, 'Save decision')
  const other = await browser.newPage({ baseURL: process.env.E2E_SITE_URL, geolocation: { latitude: -15.4167, longitude: 28.2833, accuracy: 25 }, permissions: ['geolocation'] })
  const second = await fileClearance(office, other, { letter: { file: same } })
  await other.close()
  await openSettlements(office, 'verifier', second.id)
  await refused(verifier, card(verifier, second.name), 'Verify letter', { decision: { choice: 'Verified' }, ...CONFIRMED }, 'Save decision', /the same .* was used/)
  expect((await one('SELECT status FROM clearance_letters WHERE application_id=$1', [second.id])).status).toBe('PENDING_VERIFICATION')
  await card(verifier, second.name).getByRole('button', { name: /^Verify letter/ }).click()
  const dialog = verifier.getByRole('dialog')
  await dialog.locator('label', { hasText: 'Verified' }).first().click()
  await dialog.locator('#obligation-method').selectOption('phone')
  await dialog.locator('#obligation-contact').fill('Records office')
  await dialog.locator('#obligation-confirmedOn').fill(day())
  await dialog.locator('#obligation-comments').fill('Called the issuer')
  await dialog.getByRole('button', { name: 'Save decision' }).click()
  await dialog.locator('#obligation-reuseReason').fill('One letter covers both members of a joint account')
  await dialog.getByRole('button', { name: 'Save decision' }).click()
  await expect(dialog).toBeHidden()
  const { detail } = await one("SELECT detail FROM obligation_reviews WHERE application_id=$1 AND to_status='VERIFIED'", [second.id])
  expect(detail.concerns.reason).toContain('joint account')
})

// Scenario 9.
test('an expired quotation stops the approval until a new one is verified', async ({ office, applicant }) => {
  const filed = await fileExternal(office, applicant, { settlement: 5000 })
  const verifier = await openSettlements(office, 'verifier', filed.id)
  await verifyLoan(verifier, filed.loan, filed)
  // Time passes: the quotation ran out yesterday.
  await sql('UPDATE loan_buyouts SET quotation_expires_on=$2, verified_until=$2 WHERE application_id=$1', [filed.id, day(-1)])
  const officer = await openSettlements(office, 'officer', filed.id)
  await expect(card(officer, filed.loan).getByText('Expired', { exact: true })).toBeVisible()
  await expect(recommend(office, filed.id).then(() => approve(office, filed.id))).rejects.toThrow()
  expect(await statusOf(filed.id)).not.toBe('approved')

  // The applicant sends a new one, for the same amount; it is verified from the start.
  await openMine(applicant, filed.who, filed.amount)
  await expect(applicant.getByText('Out of date')).toBeVisible()
  const form = applicant.locator('form').filter({ has: applicant.getByRole('button', { name: 'Send the quotation' }) })
  await form.locator('input[type=file]').setInputFiles(paper('new-quotation'))
  await form.getByRole('textbox', { name: /amount/i }).fill('5000')
  const months = form.getByRole('spinbutton', { name: 'Month' })
  for (const [index, iso] of [day(), day(25)].entries()) {
    const [year, month, date] = iso.split('-')
    await months.nth(index).click()
    await applicant.keyboard.type(`${month}${date}${year}`)
  }
  await form.getByRole('button', { name: 'Send the quotation' }).click()
  await expect(applicant.getByText('We are checking it')).toBeVisible()
  expect((await one('SELECT verification_status FROM loan_buyouts WHERE application_id=$1', [filed.id])).verification_status).toBe('PENDING_VERIFICATION')

  await openSettlements(office, 'verifier', filed.id)
  await verifyLoan(verifier, filed.loan, filed)
  await toAccepted(office, applicant, filed.who, filed)
  expect(await statusOf(filed.id)).toBe('accepted')
})
