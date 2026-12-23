import { expect, test } from '@playwright/test'
import { acceptTermsAndSubmit, attachAll, choose, confirmStart, fieldId, emailedCode, fill, next, signInAs, startFromFinder, typeDate } from './helpers.js'

/** Fills the two business steps; the documents step and after are left to the caller. */
const fillBusiness = async (page, { email, company, selfService = false }) => {
  // On their own, applicants are told up front that staff may help them finish.
  if (selfService) await expect(page.getByText('Help with finishing')).toBeVisible()
  await fill(page, 'businessInfo.companyName', company)
  await fill(page, 'businessInfo.tpin', '1002003004')
  // A limited company: directors, Form 2 and a board resolution are asked for.
  await page.locator(fieldId('businessInfo.businessType')).selectOption('Limited Liability Company (LLC)')
  await typeDate(page, '03012015')
  await fill(page, 'businessInfo.natureOfBusiness', 'Retail')
  await fill(page, 'businessInfo.registeredOffice', 'Cairo Road, Lusaka')
  await fill(page, 'businessInfo.purposeOfLoan', 'Fund a supply order')
  await next(page)

  await fill(page, 'directorInfo.directors[0].name', 'Mutale Chanda')
  await fill(page, 'directorInfo.directors[0].phone', '971234569')
  await fill(page, 'directorInfo.directors[0].email', 'mutale.chanda@example.com')
  await fill(page, 'directorInfo.directors[0].nrc', '234567891')
  await fill(page, 'directorInfo.applicantFirstName', 'Mutale')
  await fill(page, 'directorInfo.applicantLastName', 'Chanda')
  await fill(page, 'directorInfo.applicantPhone', '971234569')
  // Confirmed at the start ("First, confirm it’s you"), the applicant's email is filled in and read-only.
  if (selfService) await expect(page.locator(fieldId('directorInfo.applicantEmail'))).toHaveValue(email)
  else await fill(page, 'directorInfo.applicantEmail', email)
  await page.locator(fieldId('directorInfo.applicantNationality')).selectOption('Zambia')
  await fill(page, 'directorInfo.applicantNrc', '234567891')
  await typeDate(page, '06011985')
  await choose(page, 'directorInfo.applicantGender')
  await choose(page, 'directorInfo.applicantMaritalStatus')
  await fill(page, 'directorInfo.applicantAddress', 'Roma, Lusaka')
  await page.locator(fieldId('directorInfo.applicantPosition')).selectOption('Director')
  await next(page)

  // The loan chosen in the finder is shown alone on the Loan type step; an agent's choice is a selected option.
  if (selfService) await expect(page.getByRole('heading', { name: 'Your loan', exact: true })).toBeVisible()
  else await expect(page.getByRole('radio', { checked: true })).toBeVisible()
  await next(page)

  await attachAll(page)
  await next(page)
  // Revenue decides what the business qualifies for; the finder fills it in, an agent types it here.
  await fill(page, 'loanData.income', '150000')
  await next(page)
}

test('a business applies online and the case shows its directors and documents', async ({ page, browser }) => {
  await page.goto('/')
  await startFromFinder(page, { category: 'Business loans', subcategory: 'Working capital', income: 150000, product: 'Business Loan' })
  await confirmStart(page, 'mutale@kafueagro.com')
  await page.waitForURL('**/apply/business/business-information')
  await fillBusiness(page, { email: 'mutale@kafueagro.com', company: 'Kafue Agro Supplies', selfService: true })
  const reference = await acceptTermsAndSubmit(page)

  const officer = await browser.newPage()
  await signInAs(officer, 'Loan officer')
  await officer.goto(`/admin/applications?q=${reference}&status=all`)
  await officer.getByRole('link', { name: /KAFUE AGRO SUPPLIES/ }).first().click()
  const sections = officer.getByRole('navigation', { name: 'Case sections' })
  await sections.getByRole('button', { name: 'Details' }).click()
  await expect(officer.getByText('Director 1 NRC').first()).toBeVisible()
  await sections.getByRole('button', { name: /^Documents/ }).click()
  await expect(officer.getByRole('button', { name: /^PACRA certificate/ })).toBeVisible()
  await expect(officer.getByRole('button', { name: /^Director 1 passport photo/ })).toBeVisible()
})

test('an agent fills in an application with a customer, who confirms with a code', async ({ page }) => {
  await signInAs(page, 'Direct sales agent')
  await page.goto('/admin/applications')
  await page.getByRole('button', { name: 'New application' }).first().click()
  await page.waitForURL('**/apply/personal/**')
  await expect(page.getByText(/filling this in for a customer/)).toBeVisible()

  // The agent switches to a business loan by editing the URL's type the way the wizard does.
  await page.goto('/apply/business/business-information')
  const customer = 'owner@chisokonehardware.com'
  await fillBusiness(page, { email: customer, company: 'Chisokone Hardware' })

  await expect(page.getByText('The customer’s agreement')).toBeVisible()
  await page.getByRole('button', { name: 'Email the code' }).click()
  await page.getByLabel('Customer’s code').fill(await emailedCode(customer, 'consent'))
  await page.getByRole('button', { name: /Submit application/ }).click()
  await page.getByLabel(/I have read and accept/).check()
  await page.getByRole('button', { name: 'Accept and submit' }).click()
  await page.getByRole('button', { name: 'Open the case' }).click()
  await page.waitForURL('**/admin/applications/**')
  await expect(page.getByText(/CHISOKONE HARDWARE/).first()).toBeVisible()
  await expect(page.getByText(/direct sales agent/i).first()).toBeVisible()
})

test('an RM can choose a business loan when starting an assisted application', async ({ page }) => {
  await signInAs(page, 'Relationship manager')
  await page.goto('/admin/applications')
  await page.getByRole('button', { name: 'New application' }).first().click()

  await expect(page.getByRole('dialog')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Personal loan' })).toBeVisible()
  await page.getByRole('button', { name: 'Business loan' }).click()
  await page.waitForURL('**/apply/business/business-information')
  await expect(page.getByText(/filling this in for a customer/)).toBeVisible()
})

test('an agent saves a customer’s application as a draft and continues it later', async ({ page }) => {
  await signInAs(page, 'Direct sales agent')
  await page.goto('/admin/applications')
  await page.getByRole('button', { name: 'New application' }).first().click()
  await page.waitForURL('**/apply/personal/**')
  // No up-front notice with an agent: the customer agrees at submit, by code.
  await expect(page.getByText('Help with finishing')).toHaveCount(0)

  await fill(page, 'personalInfo.firstName', 'Chipo')
  await fill(page, 'personalInfo.surname', 'Mwale')
  await fill(page, 'personalInfo.phone', '971234570')
  await fill(page, 'personalInfo.email', 'chipo.mwale@example.com')
  await page.locator(fieldId('employmentInfo.nationality')).selectOption('Zambia')
  await fill(page, 'personalInfo.nrc', '345678912')
  await choose(page, 'personalInfo.gender')
  await choose(page, 'personalInfo.maritalStatus')
  await typeDate(page, '07011992')
  await next(page)

  await page.getByRole('button', { name: 'Save & exit' }).click()
  await page.waitForURL('**/admin/pipeline')
  const card = page.getByRole('button', { name: /CHIPO MWALE/ })
  await expect(card).toBeVisible()
  await expect(card).toContainText('Step 2 of 6')
  await page.screenshot({ path: 'test-results/pipeline-drafts.png', fullPage: true })

  await card.click()
  await expect(page.getByRole('dialog').getByText('By Kelvin Mbewe with the customer')).toBeVisible()
  await page.getByRole('button', { name: 'Continue with the customer' }).click()
  await page.waitForURL('**/apply/personal/residence-employment')
  await expect(page.getByText(/filling this in for a customer/)).toBeVisible()
  await page.getByRole('button', { name: /Previous step/ }).click()
  await expect(page.locator('#field-personalInfo-firstName')).toHaveValue('CHIPO')
})
