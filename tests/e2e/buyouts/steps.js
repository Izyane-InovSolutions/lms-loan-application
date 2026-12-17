// What applicants and staff do on the pages in the loan buyout scenarios. The stages of a case that have nothing to
// do with buyouts (terms, documents, recommendation) go through the API as the officer; the first scenario walks
// them on the pages too.
import { attachAll, choose, confirmStart, customerSignIn, fieldId, fill, next, startFromFinder, typeDate } from '../helpers.js'
import { borrower, day, expect, forgetLimits, one, paper, sql, unique } from './office.js'

/** "65000.00" or 65000 as the pages write it: K65,000.00. */
export const money = (value) => `K${Number(value).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`

// ---------------------------------------------------------------------------
// The applicant
// ---------------------------------------------------------------------------

/** A date in one of the application form's own fields (src/components/form/DateField.jsx). */
export const typeDay = async (page, key, iso) => {
  const [year, month, date] = iso.split('-')
  await page.locator(`div:has(> label[for="${fieldId(key).slice(1)}"])`).getByRole('spinbutton', { name: 'Month' }).click()
  await page.keyboard.type(`${month}${date}${year}`)
}

export const choosePurpose = (page, label) => page.getByRole('radiogroup', { name: 'What is this loan for?' }).getByRole('radio', { name: new RegExp(`^${label}`) }).click()

/** Ticks one of their own loans with us. */
export const tickOwnLoan = async (page, reference) => {
  const loan = page.getByRole('listitem').filter({ hasText: reference })
  await loan.getByRole('checkbox').check()
  return loan
}

/** Another institution's loan, as its quotation says. `index` counts every loan chosen, their own with us included. */
export const fillCreditorLoan = async (page, index, { institution = 'Zambezi Bank', account, settlement = 3000, balance = settlement, repayment = 400, issued = day(-2), expires = day(20), quotation = paper('quotation') }) => {
  const at = `purpose.loans.${index}`
  await fill(page, `${at}.institution`, institution)
  await fill(page, `${at}.accountReference`, account)
  await fill(page, `${at}.originalAmount`, '9000')
  await fill(page, `${at}.outstandingBalance`, String(balance))
  await fill(page, `${at}.monthlyRepayment`, String(repayment))
  await fill(page, `${at}.remainingTenure`, '10')
  await fill(page, `${at}.settlementAmount`, String(settlement))
  await typeDay(page, `${at}.quotationIssuedOn`, issued)
  if (expires) await typeDay(page, `${at}.quotationExpiresOn`, expires)
  await fill(page, `${at}.contactName`, 'Settlements desk')
  await fill(page, `${at}.contactPhone`, '0211000000')
  await page.locator(fieldId(`documents.buyout.${index}.quotation`)).setInputFiles(quotation)
}

/** An account still on the credit report, with its clearance letter unless `letter` is null. */
export const fillReportedAccount = async (page, index, { institution = 'Kafue Finance', account, balance = 7388, letter = {} }) => {
  const at = `purpose.accounts.${index}`
  await fill(page, `${at}.institution`, institution)
  await fill(page, `${at}.accountReference`, account)
  await fill(page, `${at}.balance`, String(balance))
  await fill(page, `${at}.classification`, 'Written off')
  await page.locator(fieldId(`${at}.hasLetter`)).getByText(letter ? 'Yes, I can upload it' : 'Not yet').click()
  if (!letter) return
  await fill(page, `${at}.letterReference`, letter.reference || 'KF/CL/88')
  await typeDay(page, `${at}.letterIssuedOn`, letter.issued || day(-5))
  await typeDay(page, `${at}.letterClearedOn`, letter.cleared || day(-9))
  await page.locator(fieldId(`documents.npa.${index}.letter`)).setInputFiles(letter.file || paper('letter'))
}

/**
 * Sends the application from its summary and returns the reference. This stack runs background work before it
 * answers (a worker does it in production), so on a busy computer the staff's emails alone can take minutes.
 */
export const submitApplication = async (page) => {
  await page.getByRole('button', { name: /Submit application/ }).click()
  await page.getByLabel(/I have read and accept/).check()
  await page.getByRole('button', { name: 'Accept and submit' }).click()
  await expect(page.getByText('Application submitted')).toBeVisible({ timeout: 240000 })
  return (await page.getByText(/LOS-\d{4}-\d{6}/).first().textContent()).match(/LOS-\d{4}-\d{6}/)[0]
}

/**
 * Applies for a personal loan on the application form. `purpose(page)` fills in "What is this loan for?",
 * `terms(page)` looks at the estimate on the Loan terms step, `summary(page)` at the overview.
 * Stops before the last button with `submit: false`. Returns the reference.
 */
export const apply = async (page, who, { amount = 10000, income = 12000, commitments = '', purpose, terms, summary, submit = true }) => {
  await forgetLimits()
  await page.goto('/')
  await startFromFinder(page, { category: 'Personal loans', subcategory: 'Non-asset loans', income, product: 'Personal Loan' })
  await confirmStart(page, who.email)
  await page.waitForURL('**/apply/personal/personal-information')

  await fill(page, 'personalInfo.firstName', who.firstName)
  await fill(page, 'personalInfo.surname', who.surname)
  await fill(page, 'personalInfo.phone', who.phone)
  await page.locator(fieldId('employmentInfo.nationality')).selectOption('Zambia')
  await fill(page, 'personalInfo.nrc', who.nrcDigits)
  await choose(page, 'personalInfo.gender')
  await choose(page, 'personalInfo.maritalStatus')
  await typeDate(page, '05011990')
  await next(page)

  await fill(page, 'employmentInfo.residentialAddress', 'Plot 12, Kabulonga, Lusaka')
  await page.locator(fieldId('employmentInfo.occupation')).selectOption('Civil servant')
  await fill(page, 'employmentInfo.employerName', 'Ministry of Education')
  await fill(page, 'employmentInfo.principalObjectiveOfLoan', 'School fees')
  await fill(page, 'employmentInfo.nextOfKinName', 'Bo Banda')
  await fill(page, 'employmentInfo.nextOfKinPhone', '961234568')
  await fill(page, 'employmentInfo.nextOfKinEmail', 'bo.banda@example.com')
  await choose(page, 'employmentInfo.nextOfKinRelationship')
  await next(page)

  // Loan type, with what the loan is for.
  if (purpose) await purpose(page)
  await next(page)
  await attachAll(page)
  await next(page)

  // Loan terms.
  await page.getByLabel('Enter amount').fill(String(amount))
  if (commitments) await fill(page, 'loanData.commitments', String(commitments))
  if (terms) await terms(page)
  await next(page)
  if (summary) await summary(page)
  return submit ? submitApplication(page) : null
}

export const caseOf = (reference) => one('SELECT * FROM applications WHERE reference=$1', [reference])

/** Their application on "My applications", signed in with an emailed code. */
export const openMine = async (page, who, amount) => {
  await forgetLimits()
  await page.goto('/my-applications')
  const mine = page.getByRole('button', { name: new RegExp(`K${amount.toLocaleString('en-US')} personal loan`) }).first()
  await expect(mine.or(page.locator('#my-email'))).toBeVisible()
  if (!(await mine.isVisible())) await customerSignIn(page, who.email)
  await mine.click()
}

/** Reads the offer, signs it on the page and accepts. */
export const acceptOffer = async (page, who, amount) => {
  await openMine(page, who, amount)
  await expect(page.getByRole('heading', { name: 'Your loan offer' })).toBeVisible()
  await page.getByLabel(/I have read the offer letter/).check()
  await page.locator('#sign-name').fill(who.name)
  const box = page.getByRole('img', { name: /Sign here/ })
  await box.scrollIntoViewIfNeeded()
  const pad = await box.boundingBox()
  await page.mouse.move(pad.x + 40, pad.y + pad.height * 0.6)
  await page.mouse.down()
  for (let step = 1; step <= 12; step += 1) await page.mouse.move(pad.x + 40 + step * 20, pad.y + pad.height * (0.6 - Math.sin(step / 2) * 0.25))
  await page.mouse.up()
  await page.getByRole('button', { name: 'Sign and accept' }).click()
  await expect(page.getByText('Offer accepted').first()).toBeVisible()
}

// ---------------------------------------------------------------------------
// Staff
// ---------------------------------------------------------------------------

/** The case's Settlements tab, as this person sees it. */
export const openSettlements = async (office, who, id) => {
  const page = await office.page(who)
  await page.goto(`/admin/applications/${id}`)
  await page.getByRole('navigation', { name: 'Case sections' }).getByRole('button', { name: 'Settlements' }).click()
  return page
}

/** A loan to settle, a reported account or a payment, by the name it is shown under. */
export const card = (page, name) => (typeof name === 'string' || name instanceof RegExp ? page.getByRole('article', { name }) : name)

/** The latest payment to the loan with this account number, or the top-up. A payment that failed stays listed below it. */
export const paymentTo = (page, account) => page.getByRole('article', { name: /^Settlement to/ }).filter({ hasText: account }).first()
export const topUp = (page) => page.getByRole('article', { name: /^Top-up to/ }).first()

/** Fills in the open form by field name: a file, a choice's label, a tick or typed text. */
export const fillDialog = async (page, values) => {
  const dialog = page.getByRole('dialog')
  for (const [name, value] of Object.entries(values)) {
    const field = dialog.locator(`#obligation-${name}`)
    if (value?.buffer) await field.setInputFiles(value)
    else if (value === true) await field.check()
    else if (value?.choice) await dialog.locator('label', { has: page.getByRole('radio', { name: new RegExp(`^${value.choice}`) }) }).click()
    else if (value?.option !== undefined) await field.selectOption(value.option)
    else await field.fill(String(value))
  }
  return dialog
}

/** Opens a form from a button, fills it in and sends it; it has to be accepted. */
export const act = async (page, area, button, values, submit) => {
  await area.getByRole('button', { name: new RegExp(`^${button}`) }).first().click()
  const dialog = await fillDialog(page, values)
  await dialog.getByRole('button', { name: submit, exact: true }).click()
  // What the form says, if it doesn't go through, is the first thing to know.
  await expect.poll(async () => ((await dialog.isVisible()) ? (await dialog.getByRole('alert').allTextContents()).join(' ') || 'still open' : 'closed'), { message: `${button} → ${submit}` }).toBe('closed')
}

/** The same, for something the server refuses: the form stays open and says why. */
export const refused = async (page, area, button, values, submit, message) => {
  await area.getByRole('button', { name: new RegExp(`^${button}`) }).first().click()
  const dialog = await fillDialog(page, values)
  await dialog.getByRole('button', { name: submit, exact: true }).click()
  await expect(dialog.getByRole('alert')).toContainText(message)
  await dialog.getByRole('button', { name: 'Cancel' }).click()
  await expect(dialog).toBeHidden()
}

const CONFIRMED = { method: { option: 'phone' }, contact: 'Grace Phiri, settlements desk', confirmedOn: day() }

/** The verification officer confirms what a loan takes to settle, with the institution unless it is ours. */
export const verifyLoan = async (page, name, { settlement, balance = settlement, repayment, ours = false, npa = false, comments = 'Called the settlements desk' }) => {
  await act(
    page,
    card(page, name),
    'Verify',
    { decision: { choice: 'Verified' }, settlementAmount: settlement, balance, monthlyRepayment: repayment, ...(npa ? { creditorAccepts: true } : {}), ...(ours ? {} : CONFIRMED), comments: ours ? 'Looked it up in the LMS' : comments },
    'Save decision'
  )
  await expect(card(page, name).getByText('Verified', { exact: true }).first()).toBeVisible()
}

/** An officer copies the LMS figures of one of our own loans, for somebody else to verify. */
export const recordFigures = (page, name, { settlement, balance = settlement, repayment, reference = 'LMS statement' }) =>
  act(page, card(page, name), 'Record LMS figures', { reference, balance, settlementAmount: settlement, monthlyRepayment: repayment }, 'Save figures')

/** Taken by the officer: from here the case's loans are theirs to work on. */
export const take = async (office, id) => {
  await move(office, 'officer', id, 'start_review')
}

export const versionOf = async (id) => (await one('SELECT version FROM applications WHERE id=$1', [id])).version
export const move = async (office, who, id, actionId, more = {}) => office.call(who, 'POST', `/applications/${id}/actions`, { action: 'transition', actionId, version: await versionOf(id), ...more })

/** The officer's own work: the terms, the documents and the recommendation. Nothing, where that is done already. */
export const recommend = async (office, id) => {
  const status = await statusOf(id)
  if (status === 'pending_approval') return
  if (status === 'submitted') await take(office, id)
  await office.call('officer', 'POST', `/applications/${id}/actions`, { action: 'save_terms', version: await versionOf(id) })
  await move(office, 'officer', id, 'appraised')
  const { workflow } = await office.call('officer', 'GET', `/applications/${id}`)
  for (const document of workflow.state.underwriting.documents) await office.call('officer', 'POST', `/applications/${id}/verifications`, { target: 'document', id: document.id, status: 'verified' })
  await move(office, 'officer', id, 'underwritten')
  await move(office, 'officer', id, 'recommend', { verdict: 'approve', rationale: 'Affordable on verified income' })
}

export const approve = (office, id, who = 'approver') => move(office, who, id, 'approve', { rationale: 'Within policy' })

/** Recommended, approved and accepted: ready to be paid. */
export const toAccepted = async (office, page, who, { id, amount }) => {
  await recommend(office, id)
  await approve(office, id)
  await acceptOffer(page, who, amount)
}

/**
 * A loan at Zambezi Bank to settle, applied for on the form and taken by the officer: { who, id, reference, account,
 * loan, amount, settlement }. With `topUp` the applicant borrows more than it takes; without, exactly enough.
 */
export const fileExternal = async (office, page, { settlement = 5000, repayment = 700, topUp = false, amount = topUp ? 10000 : 8000, who = borrower(), account = `ZB-${unique()}`, ...loan } = {}) => {
  const reference = await apply(page, who, {
    amount,
    commitments: repayment,
    purpose: async () => {
      await choosePurpose(page, topUp ? 'Settle loans and borrow more' : 'Settle a loan you have elsewhere')
      if (topUp) await page.getByRole('button', { name: 'Add a loan at another institution' }).click()
      await fillCreditorLoan(page, 0, { account, settlement, repayment, ...loan })
    },
    terms: topUp ? undefined : () => page.getByRole('region', { name: 'What this loan settles' }).getByRole('button', { name: /^Borrow K/ }).click(),
  })
  const row = await caseOf(reference)
  await take(office, row.id)
  return { who, id: row.id, reference, account, loan: `Zambezi Bank, ${account}`, amount: Number(row.amount), settlement, repayment }
}

/** The same, verified, approved, accepted and ready to be paid. */
export const readyToPay = async (office, page, options) => {
  const filed = await fileExternal(office, page, options)
  await verifyLoan(await openSettlements(office, 'verifier', filed.id), filed.loan, filed)
  await toAccepted(office, page, filed.who, filed)
  return filed
}

export const startPayment = (page, name) => act(page, card(page, name), 'Start payment', {}, 'Record as started')

/** The bank's proof that the money left and, for another institution, its own confirmation. */
export const prove = async (page, payment, { creditor = true } = {}) => {
  await act(page, card(page, payment), 'Add proof of payment', { file: paper('proof') }, 'Upload')
  if (creditor) await act(page, card(page, payment), 'Add the creditor’s confirmation', { file: paper('confirmation') }, 'Upload')
}

export const confirmPayment = (page, payment, { reference, creditor = true, amount } = {}) =>
  act(page, card(page, payment), 'Confirm payment', { paymentReference: reference, paymentDate: day(), ...(amount ? { confirmedAmount: amount } : {}), ...(creditor ? { confirmationReference: `OK-${reference}` } : {}) }, 'Confirm payment')

export const closeLoan = (page, name) => act(page, card(page, name), 'Close the old loan', { reference: 'GL-2026-118', note: 'Agrees with the ledger' }, 'Mark as settled')

/** One creditor's payment from start to finish: the officer who holds the case starts it, and somebody else confirms it. */
export const pay = async (office, id, loan, account, { creditor = true, reference = `BANK-${unique()}` } = {}) => {
  const officer = await openSettlements(office, 'officer', id)
  await startPayment(officer, loan)
  await prove(officer, paymentTo(officer, account), { creditor })
  const checker = await openSettlements(office, 'checker', id)
  await confirmPayment(checker, paymentTo(checker, account), { reference, creditor })
  await expect(paymentTo(checker, account).getByText('Paid in full')).toBeVisible()
  return { officer, checker, reference }
}

/** What is left for the applicant, started and confirmed by two people. */
export const payTopUp = async (office, id) => {
  const officer = await openSettlements(office, 'officer', id)
  await officer.getByRole('button', { name: 'Start the top-up' }).click()
  await officer.getByRole('dialog').getByRole('button', { name: 'Record as started' }).click()
  await expect(officer.getByRole('dialog')).toBeHidden()
  await prove(officer, topUp(officer), { creditor: false })
  const checker = await openSettlements(office, 'checker', id)
  await confirmPayment(checker, topUp(checker), { reference: `BANK-${unique()}`, creditor: false })
  return { officer, checker }
}

/** The case's own last step, once everything it waits for is done. */
export const payOut = async (office, id) => {
  const officer = await office.page('officer')
  await officer.goto(`/admin/applications/${id}`)
  await officer.getByRole('button', { name: 'Mark as paid out' }).click()
  await officer.getByRole('dialog').getByRole('button', { name: 'Mark as paid out' }).click()
  await expect(officer.getByText('Disbursed').first()).toBeVisible()
  expect((await one('SELECT status FROM applications WHERE id=$1', [id])).status).toBe('disbursed')
}

/** The applicant's own copy of the case: what each loan's payment says, and how the loan is used. */
export const statusOf = async (id) => (await one('SELECT status FROM applications WHERE id=$1', [id])).status

/** A line of a list of labelled figures, such as "Paid to creditors". */
export const figure = (area, label) => area.locator('div').filter({ has: area.page().locator('dt', { hasText: label }) }).locator('dd').last()

// ---------------------------------------------------------------------------
// The records behind the pages
// ---------------------------------------------------------------------------

export const loansOf = (id) => sql('SELECT * FROM loan_buyouts WHERE application_id=$1 ORDER BY created_at, id', [id])
export const paymentsOf = (id) => sql('SELECT * FROM loan_settlements WHERE application_id=$1 ORDER BY initiated_at, id', [id])
export const audits = async (id) => (await sql('SELECT action FROM audit_log WHERE entity_id=$1 ORDER BY id', [id])).map(({ action }) => action.replace('application.', ''))
/** What was said to the applicant on their page. */
export const toldApplicant = async (id) => (await sql("SELECT coalesce(detail->>'customerMessage', message) AS message FROM application_events WHERE application_id=$1 AND visible_to_customer ORDER BY id", [id])).map(({ message }) => message).join('\n')
export const emailsTo = async (address) => {
  const answer = await fetch(`http://127.0.0.1:${58025 + Number(process.env.E2E_SLOT || 9) * 10}/api/v1/search?query=${encodeURIComponent(`to:${address}`)}`)
  return (await answer.json()).messages.map(({ Subject }) => Subject)
}
