// People, rules and records for the loan buyout scenarios. Everybody and everything here is made up, and lives in
// a disposable stack (playwright.config.mjs). Staff and a borrower's earlier loans are written to the database;
// all the rest happens through the pages or the API, as it would for real.
import crypto from 'node:crypto'
import { test as base, expect } from '@playwright/test'
import { Redis } from 'ioredis'
import pg from 'pg'

const PASSWORD = 'a-made-up-password-for-tests'
const pool = new pg.Pool({ connectionString: process.env.E2E_DATABASE_URL, max: 3 })
pg.types.setTypeParser(1082, (value) => value) // a date stays the day it is

/** Rows of a query. Money comes back as text ("65000.00"), as Postgres keeps it. */
export const sql = async (text, values = []) => (await pool.query(text, values)).rows
export const one = async (text, values) => (await sql(text, values))[0]

export const unique = () => crypto.randomBytes(4).toString('hex')

/** A day as the forms hold it, so many from today in Lusaka. */
export const day = (offset = 0) => new Intl.DateTimeFormat('en-CA', { timeZone: 'Africa/Lusaka' }).format(new Date(Date.now() + offset * 86400000))

/** A PDF unlike any other, as real letters and receipts are. The same bytes twice would be refused as evidence used before. */
export const paper = (name = 'paper') => ({ name: `${name}.pdf`, mimeType: 'application/pdf', buffer: Buffer.from(`%PDF-1.4\n1 0 obj << /Type /Catalog >> endobj\ntrailer << /Root 1 0 R >>\n%%EOF\n% ${crypto.randomUUID()}\n`) })

/** An address of the test edge or the LMS simulator. */
const tell = async (url, value) => {
  const answer = await fetch(url, value === undefined ? {} : { method: 'POST', body: JSON.stringify(value), headers: { 'content-type': 'application/json' } })
  if (!answer.ok) throw new Error(`${url} answered ${answer.status}`)
  return answer.json()
}
/** Which paths the other backend (once Node; edge.mjs stands in for it) answers from now on; none puts every route back with Django. */
export const nodeAnswers = (paths = []) => tell(`${process.env.E2E_EDGE_URL}/__edge`, { node: paths })
export const edge = () => tell(`${process.env.E2E_EDGE_URL}/__edge`)
export const lms = (what, value) => tell(`${process.env.E2E_LMS_URL}/simulator/${what}`, value)

/** Codes and look-ups are limited by address, and every scenario comes from this computer. */
export const forgetLimits = async () => {
  const redis = new Redis(process.env.E2E_REDIS_URL, { maxRetriesPerRequest: 1 })
  try {
    const keys = await redis.keys('los:*-ip:*')
    if (keys.length) await redis.del(keys)
  } finally {
    redis.disconnect()
  }
}

const hash = (password) => {
  const salt = crypto.randomBytes(16).toString('hex')
  return `${salt}:${crypto.scryptSync(password, salt, 64).toString('hex')}`
}

/** Somebody on the staff, with a name that says what they do here. */
const hire = (name, role) =>
  one('INSERT INTO users (email, name, role, status, password_hash) VALUES ($1,$2,$3,$4,$5) RETURNING id, email, name, role', [`${name.toLowerCase().replace(/[^a-z]+/g, '.')}.${unique()}@staff.example.com`, name, role, 'active', hash(PASSWORD)])

/** A borrower nobody else is: their own address, phone and NRC. */
export const borrower = (firstName = 'Thandiwe', surname = 'Banda') => {
  const digits = String(crypto.randomInt(100000, 999999))
  return { firstName, surname, name: `${firstName} ${surname}`, email: `${firstName}.${unique()}@example.com`.toLowerCase(), phone: `97${crypto.randomInt(1000000, 9999999)}`, nrcDigits: `${digits}101`, nrc: `${digits}/10/1` }
}

/** A loan with us this borrower is already repaying. */
export const ownLoan = async (who, { amount = 20000, lmsReference = `LN-${unique()}`, ...more } = {}) => {
  const data = { personalInfo: { firstName: who.firstName, surname: who.surname, email: who.email, nrc: who.nrc, phone: who.phone }, employmentInfo: { nationality: 'Zambia' }, documents: {}, collateral: { items: [] }, guarantors: [] }
  const { version } = await one("SELECT version FROM workflow_versions WHERE status='published' ORDER BY version DESC LIMIT 1")
  const values = {
    reference: `OLD-${unique()}`,
    submission_key: crypto.randomUUID(),
    loan_type: 'personal',
    product_id: 'personal',
    applicant_email: who.email,
    applicant_name: who.name,
    amount,
    tenure: 12,
    approved_amount: amount,
    approved_tenure: 12,
    total_repayable: amount * 1.2,
    monthly_instalment: ((amount * 1.2) / 12).toFixed(2),
    data: JSON.stringify(data),
    status: 'disbursed',
    state: 'paid_out',
    workflow_version: version,
    lms_reference: lmsReference,
    ...more,
  }
  const names = Object.keys(values)
  return one(`INSERT INTO applications (${names.join(',')}) VALUES (${names.map((_, index) => `$${index + 1}`).join(',')}) RETURNING id, reference, lms_reference`, Object.values(values))
}

/**
 * The staff who settle loans, each signed in on a page of their own when first needed:
 * `office.page('verifier')`, `office.call('officer', 'POST', '/applications/…', body)`.
 */
class Office {
  constructor(browser) {
    this.browser = browser
    this.pages = {}
  }

  async open() {
    // Whoever an earlier run hired leaves: this stack sends every email before it answers, one person at a time.
    await sql("UPDATE users SET status='disabled' WHERE email LIKE '%@staff.example.com'")
    this.people = { admin: await hire('Alice Admin', 'admin'), director: await hire('Derek Director', 'admin') }
    // The verification officer's role is one an administrator makes, as Team → Roles does it.
    const known = await one("SELECT key FROM roles WHERE key='verification_officer'")
    if (!known) await this.call('admin', 'POST', '/roles', { label: 'Verification officer', description: 'Confirms settlement figures and letters', scope: 'all', permissions: ['obligations.verify'] })
    Object.assign(this.people, {
      verifier: await hire('Vera Verifier', 'verification_officer'),
      officer: await hire('Oscar Officer', 'loan_officer'),
      approver: await hire('Anna Approver', 'loan_officer'),
      payer: await hire('Peter Payer', 'loan_officer'),
      checker: await hire('Chanda Checker', 'loan_officer'),
      agent: await hire('Sam Seller', 'dsa'),
    })
    await nodeAnswers()
  }

  async page(who) {
    if (!this.pages[who]) {
      const context = await this.browser.newContext({ baseURL: process.env.E2E_SITE_URL, viewport: { width: 1360, height: 1000 }, geolocation: { latitude: -15.4167, longitude: 28.2833, accuracy: 25 }, permissions: ['geolocation'] })
      const page = await context.newPage()
      const answer = await page.request.post('/api/v1/auth/login', { data: { email: this.people[who].email, password: PASSWORD } })
      expect(answer.ok(), `${who} signs in: ${await answer.text()}`).toBe(true)
      this.pages[who] = page
    }
    return this.pages[who]
  }

  /** The answer to a request as this person: { status, body }. */
  async ask(who, method, path, data) {
    const page = await this.page(who)
    const answer = await page.request.fetch(`/api/v1${path}`, { method, ...(data === undefined ? {} : { data }) })
    return { status: answer.status(), body: await answer.json().catch(() => null) }
  }

  /** The same, for a step that has to work. */
  async call(who, method, path, data) {
    const { status, body } = await this.ask(who, method, path, data)
    expect(status, `${who}: ${method} ${path}: ${JSON.stringify(body)}`).toBeLessThan(300)
    return body
  }

  /** Puts these rules in force: one administrator writes them, another approves them. `sections` go over the starting values. */
  async rules(sections = {}) {
    const { current, loanPurposes } = await this.call('admin', 'GET', '/settings/loanPurposes')
    const { enabled, suspended, ...rules } = loanPurposes // eslint-disable-line no-unused-vars
    const wanted = structuredClone(rules)
    Object.entries(sections).forEach(([section, values]) => Object.entries(values).forEach(([key, value]) => (wanted[section][key] = value && typeof value === 'object' && !Array.isArray(value) ? { ...wanted[section][key], ...value } : value)))
    if (current?.decidedByName && JSON.stringify(wanted) === JSON.stringify(rules)) return
    const { draft } = await this.call('admin', 'PUT', '/settings/loanPurposes', wanted)
    await this.call('director', 'POST', `/settings/loanPurposes/versions/${draft.version}/decision`, { decision: 'approve', note: 'Made-up rules for the browser tests' })
  }

  /** Loan purposes switched on, the way an administrator does it. */
  async switchedOn(sections) {
    await this.rules(sections)
    const { enabled } = await this.call('admin', 'GET', '/settings/loanPurposes')
    if (!enabled) await this.call('admin', 'POST', '/settings/loanPurposes/activation', { enabled: true, note: 'Browser tests on a disposable stack' })
  }

  async close() {
    for (const page of Object.values(this.pages)) await page.context().close()
  }
}

export const test = base.extend({
  office: [
    // eslint-disable-next-line no-empty-pattern
    async ({ browser }, use) => {
      const office = new Office(browser)
      await office.open()
      await use(office)
      await office.close()
    },
    { scope: 'worker' },
  ],
  // An applicant's own window, as nobody is signed in there.
  applicant: async ({ browser }, use) => {
    await forgetLimits()
    const context = await browser.newContext({ baseURL: process.env.E2E_SITE_URL, viewport: { width: 1280, height: 1000 }, geolocation: { latitude: -15.4167, longitude: 28.2833, accuracy: 25 }, permissions: ['geolocation'] })
    await use(await context.newPage())
    await context.close()
  },
})

export { expect }
