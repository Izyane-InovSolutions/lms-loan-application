import { describe, expect, it } from 'vitest'
import { chargesToCome, customerPayment, customerStages, exactMoney, hasObligations } from '../src/domain/obligations.js'
import { POLICY_FIELDS, bodyOf, changeLabel, formOf } from '../src/domain/loanPolicy.js'
import { navFor } from '../src/app/staff/navigation.js'
import {
  addLoanForm,
  confirmPaymentForm,
  failPaymentForm,
  formData,
  kindsForPurpose,
  loanIsOpen,
  missingFields,
  obligationRights,
  startPaymentForm,
  topUpState,
  verifyLoanForm,
  whyNotPayable,
} from '../src/features/cases/case/obligationActions.js'

const person = (...permissions) => ({ id: 'u1', role: 'loan_officer', permissions })
const loan = (changes = {}) => ({
  id: 'b1',
  kind: 'external',
  status: 'active',
  institution: 'Sample Bank',
  accountReference: 'SB-1001',
  stated: { balance: '9000.00', settlement: '9500.00', repayment: '800.00' },
  recorded: null,
  verification: { status: 'VERIFIED' },
  stage: 'pending',
  owing: '9500.00',
  ...changes,
})
const view = (changes = {}) => ({
  applicationId: 'a1',
  status: 'accepted',
  purpose: 'EXTERNAL_LOAN_BUYOUT',
  rules: { requireCreditorConfirmation: true, requireIssuerConfirmation: true },
  buyouts: [loan()],
  accounts: [],
  payments: [],
  drift: null,
  conditions: [],
  split: { amount: '20000.00', settlements: '9500.00', deductions: [], additionalFunds: '10500.00', complete: true, problem: null },
  ...changes,
})

describe('what staff are offered on a case', () => {
  const rights = (changes, user, may, held) => obligationRights({ view: view(changes), user, may: { work: false, disburse: false, ...may }, held })

  it('lets an officer change loans only until the case is recommended', () => {
    const officer = person('cases.work')
    expect(rights({ status: 'in_review' }, officer, { work: true })).toMatchObject({ change: true, work: true, verify: false, pays: false })
    expect(rights({ status: 'pending_approval' }, officer, { work: true })).toMatchObject({ change: false, work: true })
    expect(rights({ status: 'in_review' }, officer, { work: false })).toMatchObject({ change: false, work: false })
  })

  it('offers verification without holding the case, and nothing on a closed or held one', () => {
    const verifier = person('obligations.verify')
    expect(rights({ status: 'in_review' }, verifier, {}).verify).toBe(true)
    expect(rights({ status: 'declined' }, verifier, {}).verify).toBe(false)
    expect(rights({ status: 'in_review' }, verifier, {}, true).verify).toBe(false)
  })

  it('lets a second payer confirm without holding the case, but not start a payment', () => {
    const payer = person('cases.disburse')
    expect(rights({}, payer, { disburse: false })).toMatchObject({ start: false, pays: true })
    expect(rights({}, payer, { disburse: true })).toMatchObject({ start: true, pays: true })
    // Where somebody else holds the case, the page says why there is no start button.
    expect(rights({}, payer, { disburse: false }).notHolder).toBe(true)
    expect(rights({}, payer, { disburse: true }).notHolder).toBe(false)
    expect(rights({}, person('cases.work'), { disburse: false }).notHolder).toBe(false)
    expect(rights({ status: 'approved' }, payer, { disburse: true }).start).toBe(false)
    // Paid out, and then a payment came back.
    expect(rights({ status: 'disbursed' }, payer, { disburse: false })).toMatchObject({ start: true, figures: true, work: false })
  })
})

describe('when a creditor or the applicant can be paid', () => {
  it('waits for the offer, the approval of a changed split and verified figures', () => {
    expect(whyNotPayable(view(), loan())).toBeNull()
    expect(whyNotPayable(view({ status: 'approved' }), loan())).toMatch(/accepted the offer/)
    expect(whyNotPayable(view({ drift: {} }), loan())).toMatch(/approved again/)
    expect(whyNotPayable(view(), loan({ verification: { status: 'EXPIRED' } }))).toMatch(/verified/)
  })

  it('treats a loan with a payment on its way as closed for changes, and opens it again when that fails', () => {
    const payment = (status) => view({ payments: [{ buyoutId: 'b1', component: 'settlement', status }] })
    expect(loanIsOpen(payment('initiated'), loan())).toBe(false)
    expect(loanIsOpen(payment('failed'), loan({ stage: 'failed' }))).toBe(true)
    expect(loanIsOpen(view(), loan({ stage: 'confirmed_full' }))).toBe(false)
    expect(loanIsOpen(view(), loan({ stage: 'confirmed_partial' }))).toBe(true)
  })

  it('offers the top-up once, and says what it waits for', () => {
    const condition = { key: 'creditors_paid', label: 'Every creditor has confirmed full payment', met: false }
    expect(topUpState(view({ conditions: [condition] }))).toEqual({ amount: 10500, waiting: [condition.label] })
    expect(topUpState(view({ payments: [{ component: 'top_up', status: 'initiated' }] }))).toBeNull()
    expect(topUpState(view({ payments: [{ component: 'top_up', status: 'reversed' }] }))).toEqual({ amount: 10500, waiting: [] })
    expect(topUpState(view({ split: { ...view().split, additionalFunds: '0.00' } }))).toBeNull()
    expect(topUpState(view({ split: { ...view().split, complete: false } }))).toBeNull()
  })
})

describe('the forms', () => {
  it('asks a verifier for the figures without filling them in, and for the confirmation only when verified', () => {
    const form = verifyLoanForm(view(), loan())
    expect(form.initial).toBeUndefined()
    expect(Object.keys(missingFields(form.fields, { decision: 'VERIFIED' }))).toEqual(['settlementAmount', 'balance', 'monthlyRepayment', 'method', 'contact', 'confirmedOn', 'comments'])
    expect(Object.keys(missingFields(form.fields, { decision: 'REJECTED' }))).toEqual(['comments'])
    expect(form.body({ decision: 'REJECTED', comments: ' Unsigned ', settlementAmount: '1' })).toEqual({ decision: 'REJECTED', comments: 'Unsigned' })
    expect(form.body({ decision: 'VERIFIED', comments: 'Called', settlementAmount: '9,500.50', balance: '9000', monthlyRepayment: '800', method: 'phone', contact: ' Teller ', confirmedOn: '2026-12-16' })).toEqual({
      decision: 'VERIFIED',
      comments: 'Called',
      settlementAmount: 9500.5,
      balance: 9000,
      monthlyRepayment: 800,
      confirmation: { method: 'phone', contact: 'Teller', reference: null, confirmedOn: '2026-12-16' },
    })
  })

  it('asks for the creditor’s acceptance on a non-performing account', () => {
    const form = verifyLoanForm(view(), loan({ kind: 'non_performing' }))
    expect(missingFields(form.fields, { decision: 'VERIFIED', creditorAccepts: false })).toHaveProperty('creditorAccepts')
    expect(missingFields(form.fields, { decision: 'VERIFIED', creditorAccepts: true })).not.toHaveProperty('creditorAccepts')
  })

  it('keeps one key for a payment form however often it is sent, and never sends an amount', () => {
    const form = startPaymentForm(view(), { loan: loan(), amount: '9500.00', idempotencyKey: 'key-12345678' })
    expect(form.body({})).toEqual({ idempotencyKey: 'key-12345678', component: 'settlement', buyoutId: 'b1' })
    expect(form.body({})).toEqual(form.body({}))
    expect(form.description).toMatch(/moves no money/)
    expect(startPaymentForm(view(), { amount: '10500.00', idempotencyKey: 'key-12345678' }).body({})).toEqual({ idempotencyKey: 'key-12345678', component: 'top_up' })
  })

  it('takes a part payment from a creditor but not for the top-up', () => {
    const payment = { id: 'p1', amount: '9500.00', beneficiary: 'Sample Bank', status: 'initiated' }
    expect(confirmPaymentForm(view(), payment, loan()).fields.map(({ name }) => name)).toContain('confirmedAmount')
    expect(confirmPaymentForm(view(), payment, null).fields.map(({ name }) => name)).not.toContain('confirmedAmount')
  })

  it('records a payment that is on its way as failed and a confirmed one as reversed', () => {
    const payment = (status) => ({ id: 'p1', amount: '9500.00', beneficiary: 'Sample Bank', status })
    expect(failPaymentForm(view(), payment('initiated')).body({ reason: 'Returned' }).outcome).toBe('failed')
    expect(failPaymentForm(view(), payment('partial')).body({ reason: 'Returned' }).outcome).toBe('reversed')
  })

  it('ties a settled account to the one on the credit report', () => {
    const form = addLoanForm(view(), 'non_performing', { id: 'n1', institution: 'Sample Bank', accountReference: 'SB-2', balance: '400.00' })
    expect(form.body({ ...form.initial, originalAmount: '1000', settlementAmount: '400', monthlyRepayment: '0', remainingTenure: '0', contactPhone: '0211000000', quotationIssuedOn: '2026-12-01' })).toMatchObject({
      kind: 'non_performing',
      accountId: 'n1',
      outstandingBalance: 400,
      contact: { phone: '0211000000' },
    })
    expect(kindsForPurpose('NORMAL_LOAN')).toEqual([])
  })

  it('puts the file last and leaves empty fields out', () => {
    const file = new Blob(['x'])
    const form = formData({ file, issuedOn: '2026-12-01', expiresOn: '', amount: null, zero: 0 })
    expect([...form.keys()]).toEqual(['issuedOn', 'zero', 'file'])
  })
})

describe('the words for a case’s progress', () => {
  it('shows an ordinary loan nothing, and never calls an unconfirmed payment paid', () => {
    expect(hasObligations(null)).toBe(false)
    expect(hasObligations({ purpose: 'NORMAL_LOAN', buyouts: [], accounts: [] })).toBe(false)
    expect(hasObligations({ purpose: 'NORMAL_LOAN', buyouts: [], accounts: [{}] })).toBe(true)
    expect(customerPayment({ payment: 'started' })).toMatch(/not confirmed/)
    expect(customerStages([{ stage: 'EXISTING_FACILITY_UPDATED', done: true }, { stage: 'APPROVED', done: false }])).toEqual([{ stage: 'APPROVED', done: false, label: 'Loan approved' }])
    expect(exactMoney(null)).toBe('—')
    expect(exactMoney('1234.5')).toBe('K1,234.50')
  })
})

describe('a split before the loan’s terms are saved', () => {
  it('is before charges only while the server gives a usual charge', () => {
    expect(chargesToCome({ usualCharges: '175.00' })).toBe(175)
    for (const usualCharges of [null, undefined, 0, '0.00']) expect(chargesToCome({ usualCharges })).toBeNull()
    expect(chargesToCome(null)).toBeNull()
  })
})

describe('the policy form', () => {
  const entry = { enabled: true, products: [], approverRoles: [], documents: ['Account statement', 'Payslip'] }
  const policy = {
    enabled: false,
    purposes: { EXTERNAL_LOAN_BUYOUT: entry },
    ...Object.fromEntries(Object.entries(POLICY_FIELDS).map(([section, fields]) => [section, Object.fromEntries(fields.map(({ key, type }) => [key, { toggle: false, roles: [], files: [], text: '', choice: 'none' }[type] ?? 5]))])),
    notices: {},
  }
  policy.nonPerforming = { ...policy.nonPerforming, treatment: {}, products: {} }
  policy.buyouts.maximumTopUp = null

  it('comes back unchanged when nothing was typed', () => {
    const { enabled, ...rules } = policy
    expect(enabled).toBe(false)
    expect(bodyOf(formOf(policy))).toEqual(rules)
  })

  it('reads an emptied number as none, takes spaces and commas, and leaves nonsense for the server to refuse', () => {
    const form = formOf(policy)
    form.buyouts.maximumTopUp = '50 000'
    form.buyouts.verificationDays = ''
    form.buyouts.maximumLoans = 'five'
    form.purposes.EXTERNAL_LOAN_BUYOUT.documents = 'Account statement\n\n  Payslip '
    const body = bodyOf(form, ' Agreed by credit ')
    expect(body.buyouts).toMatchObject({ maximumTopUp: 50000, verificationDays: null, maximumLoans: 'five' })
    expect(body.purposes.EXTERNAL_LOAN_BUYOUT.documents).toEqual(['Account statement', 'Payslip'])
    expect(body.note).toBe('Agreed by credit')
  })

  it('says each change in words', () => {
    const names = { role: (key) => key, product: () => 'Personal loan' }
    expect(changeLabel('buyouts.maximumTopUp', { from: null, to: 50000 }, names)).toEqual({ section: 'Limits and quotations', label: 'Largest top-up', from: 'No limit', to: 'K50,000' })
    expect(changeLabel('affordability.provisionalTreatment', { from: 'none', to: 'after_verification' }, names).to).toBe('Once its settlement figures are verified')
    expect(changeLabel('purposes.EXTERNAL_LOAN_BUYOUT.products', { from: [], to: ['personal'] }, names)).toMatchObject({ from: 'Every product', to: 'Personal loan' })
    expect(changeLabel('nonPerforming.treatment.written_off', { from: 'clear', to: 'refuse' }, names)).toMatchObject({ label: 'Written off', to: 'Refuses approval while it is reported' })
    expect(changeLabel('nonPerforming.products.personal', { from: null, to: { delinquent: 'flag' } }, names)).toMatchObject({ label: 'Personal loan: its own treatment', from: 'As for every product' })
    expect(changeLabel('notices.reminder.enabled', { from: true, to: false }, names, { reminder: { label: 'Reminder' } })).toMatchObject({ label: 'Reminder: sent', to: 'No' })
  })
})

describe('the menu', () => {
  const items = (user, has) => navFor(user, has).flatMap((section) => section.items.map((item) => item.label))
  it('has Settlements only where the server has them and the role may read them', () => {
    expect(items(person('cases.work'))).not.toContain('Settlements')
    expect(items(person('cases.work'), { settlements: true })).toContain('Settlements')
    expect(items(person('applications.note'), { settlements: true })).not.toContain('Settlements')
  })
})
