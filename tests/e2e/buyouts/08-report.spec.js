import fs from 'node:fs'
import { fieldId } from '../helpers.js'
import { borrower, expect, sql, test, unique } from './office.js'
import { apply, choosePurpose, fileExternal, fillCreditorLoan, money, openSettlements, verifyLoan } from './steps.js'

/* The Settlements page and its file, a form left half-way, and the form while loan purposes are off. */

test.afterEach(({ office }) => office.switchedOn())

test('the Settlements page counts a case, lists it and exports it', async ({ office, applicant }) => {
  await office.switchedOn()
  const filed = await fileExternal(office, applicant, { settlement: 5000 })
  const page = await office.page('checker')
  await page.goto('/admin')
  await page.getByRole('link', { name: 'Settlements' }).click()
  await expect(page.getByRole('heading', { name: 'Settlements', level: 1 })).toBeVisible()
  const list = (label) => page.getByRole('button', { name: new RegExp(`^${label}`) })
  const countOf = async (key) => (await office.call('checker', 'GET', '/reports/obligations?period=all')).lists.find((entry) => entry.key === key).count

  const waiting = await countOf('pendingVerification')
  await expect(list('Waiting to be verified')).toHaveAccessibleName(new RegExp(`${waiting}$`))
  await list('Waiting to be verified').click()
  const row = page.getByRole('row').filter({ hasText: filed.reference })
  await expect(row).toContainText('Settle a loan you have elsewhere')
  await expect(row).toContainText(money(5000))

  // The file holds every case in the list, with the same figures as the page.
  const [download] = await Promise.all([page.waitForEvent('download'), page.getByRole('button', { name: 'Export CSV' }).click()])
  expect(download.suggestedFilename()).toMatch(/^settlements-pendingVerification-\d{4}-\d{2}-\d{2}\.csv$/)
  const lines = fs.readFileSync(await download.path(), 'utf8').split('\r\n')
  expect(lines[0]).toContain('Waiting to be verified')
  expect(lines).toHaveLength(2 + waiting)
  expect(lines.find((line) => line.includes(filed.reference))).toContain(`"${filed.amount}","","5000","0"`)

  // Filters stay in the address, so a list can be shared; a purpose that doesn't match leaves it out.
  await page.getByLabel('Loan purpose').selectOption({ label: 'Combine several loans into one' })
  await expect(row).toHaveCount(0)
  await page.getByLabel('Loan purpose').selectOption({ label: 'Every purpose' })
  await page.reload()
  await expect(row).toBeVisible()
  await row.getByRole('link', { name: filed.reference }).click()
  await page.waitForURL(`**/admin/applications/${filed.id}`)

  // Verified, it leaves the list.
  await verifyLoan(await openSettlements(office, 'verifier', filed.id), filed.loan, filed)
  expect(await countOf('pendingVerification')).toBe(waiting - 1)
  expect(await sql("SELECT 1 FROM loan_buyouts WHERE application_id=$1 AND verification_status='VERIFIED'", [filed.id])).toHaveLength(1)
})

test('a form left half-way keeps the loans and papers already added', async ({ office, applicant }) => {
  await office.switchedOn()
  const account = `ZB-${unique()}`
  await apply(applicant, borrower('Inonge', 'Sitali'), {
    submit: false,
    amount: 10000,
    commitments: 700,
    purpose: async (page) => {
      await choosePurpose(page, 'Settle loans and borrow more')
      await page.getByRole('button', { name: 'Add a loan at another institution' }).click()
      await fillCreditorLoan(page, 0, { account, settlement: 5000, repayment: 700 })
      await expect(page.getByText('quotation.pdf').first()).toBeVisible()
      // Once the draft is kept on the server, the page is closed and opened again.
      await page.waitForResponse((answer) => answer.url().endsWith('/draft') && answer.request().method() === 'PUT' && answer.ok())
      await page.waitForTimeout(2000)
      await page.reload()
      await page.getByRole('button', { name: 'Resume', exact: true }).click()
      await expect(page.getByRole('radio', { name: 'Settle loans and borrow more' })).toBeChecked()
      await expect(page.locator(fieldId('purpose.loans.0.accountReference'))).toHaveValue(account)
      await expect(page.getByText('quotation.pdf').first()).toBeVisible()
    },
    terms: (page) => expect(page.getByRole('region', { name: 'What this loan settles' })).toContainText(money(5000)),
    summary: async (page) => {
      await expect(page.getByText(account).first()).toBeVisible()
      await expect(page.getByRole('region', { name: 'What this loan settles' }).or(page.getByText('Zambezi Bank')).first()).toBeVisible()
    },
  })
})

test('while loan purposes are off, the form and the case are as they always were', async ({ office, applicant }) => {
  await office.rules()
  const { enabled } = await office.call('admin', 'GET', '/settings/loanPurposes')
  if (enabled) await office.call('admin', 'POST', '/settings/loanPurposes/activation', { enabled: false, note: 'Off for this scenario' })
  const reference = await apply(applicant, borrower('Gift', 'Tembo'), {
    amount: 6000,
    purpose: async (page) => {
      await expect(page.getByRole('heading', { level: 1 }).or(page.getByRole('heading', { level: 2 })).first()).toBeVisible()
      await expect(page.getByRole('radiogroup', { name: 'What is this loan for?' })).toHaveCount(0)
    },
    terms: (page) => expect(page.getByRole('region', { name: 'What this loan settles' })).toHaveCount(0),
  })
  const [{ id }] = await sql('SELECT id FROM applications WHERE reference=$1', [reference])
  expect(await sql('SELECT 1 FROM application_purposes WHERE application_id=$1', [id])).toHaveLength(0)
  const officer = await office.page('officer')
  await officer.goto(`/admin/applications/${id}`)
  const tabs = officer.getByRole('navigation', { name: 'Case sections' })
  await expect(tabs.getByRole('button', { name: 'Workflow' })).toBeVisible()
  await expect(tabs.getByRole('button', { name: 'Settlements' })).toHaveCount(0)
})
