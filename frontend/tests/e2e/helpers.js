import path from 'node:path'
import { expect } from '@playwright/test'

/*
 * Shared steps for the browser tests. Fields are found by the ids the wizard derives
 * from its validation keys (src/shared/lib/fieldId.js), so tests fill exactly what validation
 * checks.
 */

export const fieldId = (key) => `#field-${key.replace(/[^a-zA-Z0-9_-]+/g, '-')}`

/** A stored one-time code, read from the backend's Redis (E2E_REDIS_URL): the key holds a JSON record. */
const storedCode = async (key) => {
  const { Redis } = await import('ioredis')
  const redis = new Redis(process.env.E2E_REDIS_URL, { lazyConnect: true, maxRetriesPerRequest: 1 })
  try {
    await redis.connect()
    const raw = await redis.get(key)
    return raw ? JSON.parse(raw)?.code || null : null
  } finally {
    redis.disconnect()
  }
}

/**
 * The latest code emailed to an address for `purpose` (resume, login, consent, offer,
 * sign — backend/core/security/otp.py), read from the backend's Redis.
 */
export const emailedCode = async (email, purpose) => {
  let code = null
  await expect
    .poll(async () => {
      code = await storedCode(`otp:${purpose}:${email}`).catch(() => null)
      return code
    }, { message: `no ${purpose} code emailed to ${email}` })
    .not.toBeNull()
  return code
}

export const SAMPLE_PDF = path.resolve('tests/e2e/fixtures/sample.pdf')

export const fill = (page, key, value) => page.locator(fieldId(key)).fill(value)
export const choose = (page, key) => page.locator(fieldId(key)).selectOption({ index: 1 })

/** Fills the nth date input on the page from an MMDDYYYY string (sent to the input as YYYY-MM-DD). */
export const typeDate = async (page, mmddyyyy, nth = 0) => {
  const [, month, day, year] = /^(\d{2})(\d{2})(\d{4})$/.exec(mmddyyyy)
  await page.locator('input[type=date]').nth(nth).fill(`${year}-${month}-${day}`)
}

/** Continues to the next step and waits until the step counter has moved on. */
export const next = async (page) => {
  const before = await page.getByText(/Step \d of \d/).first().textContent()
  await page.getByRole('button', { name: /^Continue/ }).click()
  await expect(page.getByText(/Step \d of \d/).first()).not.toHaveText(before)
}

/** Attaches the sample PDF to every document input on the step (not the camera input). */
export const attachAll = async (page) => {
  const inputs = page.locator('input[type=file]:not([capture])')
  await inputs.first().waitFor({ state: 'attached' })
  const count = await inputs.count()
  for (let index = 0; index < count; index += 1) await inputs.nth(index).setInputFiles(SAMPLE_PDF)
  // Each attachment is uploaded to draft storage in the background.
  await page.waitForTimeout(1500)
}

/** Accepts the terms dialog and waits for the confirmation; returns the reference. */
export const acceptTermsAndSubmit = async (page) => {
  await page.getByRole('button', { name: /Submit application/ }).click()
  await page.getByLabel(/I have read and accept/).check()
  await page.getByRole('button', { name: 'Accept and submit' }).click()
  await expect(page.getByText('Application submitted')).toBeVisible({ timeout: 60000 })
  return (await page.getByText(/LOS-\d{4}-\d{6}/).first().textContent()).match(/LOS-\d{4}-\d{6}/)[0]
}

/**
 * Starts an application from the landing page's loan finder: the loan category, its sub
 * category, a monthly income above every default policy band (creditRules.js NET_PAY_BANDS /
 * REVENUE_BANDS), then the product's start button. Leaves "First, confirm it’s you" open (confirmStart).
 */
export const startFromFinder = async (page, { category, subcategory, income, product }) => {
  await page.getByRole('radiogroup', { name: 'Loan category' }).getByRole('radio', { name: new RegExp(category) }).click()
  await page.getByRole('radio', { name: subcategory, exact: true }).click()
  await page.locator('#qualify-income').fill(String(income))
  await page.getByRole('button', { name: `Start a ${product.toLowerCase()}` }).click()
  await expect(page.getByRole('region', { name: 'First, confirm it’s you' })).toBeVisible()
}

/**
 * "First, confirm it’s you" at the start of the form (backend/accounts/verification.py): the email,
 * the code it is sent (read from the backend's Redis, purpose "start"), then on to the form.
 */
export const confirmStart = async (page, email) => {
  const panel = page.getByRole('region', { name: 'First, confirm it’s you' })
  await panel.getByRole('textbox', { name: 'Email address' }).fill(email)
  await panel.getByRole('button', { name: 'Send the code' }).click()
  await panel.getByRole('textbox', { name: 'Code' }).fill(await emailedCode(`email:${email}`, 'start'))
  await panel.getByRole('button', { name: 'Confirm' }).click()
  await expect(panel).toBeHidden()
}

export const signInAs = async (page, roleLabel) => {
  await page.goto('/admin/login')
  await page.getByRole('button', { name: new RegExp(roleLabel) }).click()
  await page.waitForURL('**/admin')
}

/** Signs a customer in on /my-applications with their emailed code. */
export const customerSignIn = async (page, email) => {
  await page.goto('/my-applications')
  await page.locator('#my-email').fill(email)
  await page.getByRole('button', { name: 'Send me a code' }).click()
  await page.locator('#my-code').fill(await emailedCode(email, 'login'))
  await page.getByRole('button', { name: 'Sign in' }).click()
}
