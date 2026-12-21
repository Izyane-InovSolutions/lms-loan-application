/**
 * What staff can do about a case's loans to settle, reported accounts and payments
 * (backend/docs/loan-buyouts.md): which actions to offer, and the form each one asks for.
 *
 * Offering an action is only a convenience. The server checks the permission, who holds the
 * case, the second person and every amount again, and its refusal is shown in the form.
 *
 * A form is { title, description, submitLabel, tone, wide, fields, initial, path, method, body(values), message }.
 * `fields`: { name, label, type, hint, required, missing, options, showIf(values) }, drawn by ObligationDialog.
 */
import { hasPermission } from '@/domain/roles'
import { CATEGORIES, KIND_LABELS, dayLabel, exactMoney } from '@/domain/obligations'
import { amountOf } from '@/domain/loanPurposes'

const CLOSED = ['declined', 'withdrawn', 'expired']
/** Before anyone recommends or decides the case: the only time its purpose and its loans change. */
const CHANGEABLE = ['submitted', 'in_review', 'info_requested']
const PAYABLE = ['accepted', 'disbursed']
const LIVE = ['initiated', 'confirmed', 'partial']
const PAID_STAGES = ['confirmed_full', 'reconciled']

/** The kinds of loan each purpose settles. One that settles nothing isn't here. */
const SETTLES = {
  INTERNAL_LOAN_BUYOUT: ['internal'],
  EXTERNAL_LOAN_BUYOUT: ['external'],
  BUYOUT_WITH_TOPUP: ['internal', 'external'],
  LOAN_CONSOLIDATION: ['internal', 'external'],
  NON_PERFORMING_ACCOUNT_BUYOUT: ['non_performing'],
}

export const kindsForPurpose = (purpose) => SETTLES[purpose] || []

/** What this person may be offered. `may` is the case page's own answer, `held` a case waiting for its partner. */
export const obligationRights = ({ view, user, may, held = false }) => {
  const closed = CLOSED.includes(view.status)
  const paidOut = view.status === 'disbursed'
  const pays = !held && !closed && hasPermission(user, 'cases.disburse')
  return {
    change: may.work && CHANGEABLE.includes(view.status),
    work: may.work && !closed && !paidOut,
    // The figures of a loan still to be paid, also after the payout where a payment came back.
    figures: paidOut ? pays : !closed && (may.work || may.disburse),
    verify: !held && !closed && hasPermission(user, 'obligations.verify'),
    decide: !held && !closed && hasPermission(user, 'cases.decide'),
    start: pays && PAYABLE.includes(view.status) && (paidOut || may.disburse),
    // They may pay loans out, but somebody else holds this case: the page says so instead of offering nothing.
    notHolder: pays && view.status === 'accepted' && !may.disburse,
    pays,
    ask: !held && !closed && (hasPermission(user, 'cases.work') || hasPermission(user, 'cases.disburse')),
  }
}

/**
 * Whether a loan is still open: not once it is paid, nor while a payment to its creditor is on its way.
 * Until then its figures can change and, when they are verified, its payment can be started.
 */
export const loanIsOpen = (view, loan) =>
  loan.status === 'active' && !PAID_STAGES.includes(loan.stage) && !view.payments.some((payment) => payment.buyoutId === loan.id && payment.status === 'initiated')

/** Why a creditor can't be paid yet, or null. The server has the last word. */
export const whyNotPayable = (view, loan) => {
  if (!PAYABLE.includes(view.status)) return 'Payments start once the applicant has accepted the offer.'
  if (view.drift) return 'The split changed after the approval and has to be approved again first.'
  if (loan.verification.status !== 'VERIFIED') return 'The settlement figures have to be verified and up to date.'
  return null
}

/** The payment of what is left for the applicant: { amount, waiting } or null when none can be due now. */
export const topUpState = (view) => {
  const amount = Number(view.split?.additionalFunds)
  if (!view.split?.complete || !(amount > 0) || !PAYABLE.includes(view.status) || view.split.problem) return null
  if (view.payments.some((payment) => payment.component === 'top_up' && LIVE.includes(payment.status))) return null
  return { amount, waiting: view.conditions.filter((condition) => !condition.met).map((condition) => condition.label) }
}

const trimmed = (value) => String(value ?? '').trim()
const given = (value) => trimmed(value) !== ''

/** The fields still missing from a form: { name: message }. Only what a person can see they left out. */
export const missingFields = (fields, values) =>
  Object.fromEntries(
    fields
      .filter((field) => field.required && (!field.showIf || field.showIf(values)))
      .filter((field) => (field.type === 'file' ? !values[field.name] : field.type === 'checkbox' ? values[field.name] !== true : !given(values[field.name])))
      .map((field) => [field.name, field.missing || (field.type === 'file' ? 'Choose a file.' : 'Fill this in.')])
  )

/** The whole form as multipart: every field that was filled in, and its file last. */
export const formData = ({ file, ...values }) => {
  const form = new FormData()
  Object.entries(values).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== '') form.append(key, String(value))
  })
  form.append('file', file)
  return form
}

const REASON = { name: 'reason', label: 'Reason', type: 'textarea', required: true, hint: 'Kept in the case’s history.' }

const METHODS = [
  { value: '', label: 'Choose how…' },
  { value: 'phone', label: 'By phone' },
  { value: 'email', label: 'By email' },
  { value: 'visit', label: 'In person' },
  { value: 'portal', label: 'On their portal' },
  { value: 'written', label: 'By letter' },
]

const isVerified = (values) => values.decision === 'VERIFIED'

/** How something was confirmed with the institution itself. Asked for a verified decision only. */
const confirmationFields = (required, who) => [
  {
    name: 'method',
    label: `How you confirmed it with ${who}`,
    type: 'select',
    options: METHODS,
    required,
    hint: required ? 'Use contact details you found yourself, not ones printed on the document.' : 'Optional under the current rules.',
    showIf: isVerified,
  },
  { name: 'contact', label: 'Who you spoke or wrote to there', type: 'text', required, showIf: isVerified },
  { name: 'confirmationReference', label: 'Their reference, if they gave one', type: 'text', showIf: isVerified },
  { name: 'confirmedOn', label: 'Confirmed on', type: 'date', required, latest: 'today', showIf: isVerified },
]

const confirmationBody = (values) =>
  isVerified(values) && given(values.method)
    ? { confirmation: { method: values.method, contact: trimmed(values.contact), reference: trimmed(values.confirmationReference) || null, confirmedOn: values.confirmedOn } }
    : {}

const decisionField = (verifiedHint) => ({
  name: 'decision',
  label: 'Your decision',
  type: 'choice',
  required: true,
  missing: 'Choose a decision.',
  options: [
    { value: 'VERIFIED', label: 'Verified', hint: verifiedHint },
    { value: 'MORE_INFORMATION_REQUIRED', label: 'More information', hint: 'The applicant is asked for a better copy.' },
    { value: 'REJECTED', label: 'Rejected', hint: 'It can’t be relied on.' },
    { value: 'EXPIRED', label: 'Expired', hint: 'It is out of date.' },
  ],
})

const commentsField = { name: 'comments', label: 'What you checked', type: 'textarea', required: true, hint: 'Staff see this. The applicant only sees the decision.' }

const base = (view) => `/applications/${view.applicationId}`
const FILE_HINT = 'A PDF, JPG or PNG.'

/** A reported account by its lender and number. A bureau that names no lender still gives the number. */
export const accountName = (account) => [account.institution || 'an unnamed institution', account.accountReference].filter(Boolean).join(', ')

export const loanTitle = (loan) => (loan.kind === 'internal' ? `Our loan ${loan.accountReference || loan.lmsReference || ''}`.trim() : `${loan.institution}, ${loan.accountReference}`)

export const kindLabel = (loan) => KIND_LABELS[loan.kind] || ''

// ---------------------------------------------------------------------------
// Purpose and loans
// ---------------------------------------------------------------------------

export const changePurposeForm = (view) => ({
  title: 'Change the loan purpose',
  description: 'The applicant is told. Take off any loan that doesn’t go with the new purpose first.',
  submitLabel: 'Change purpose',
  method: 'PUT',
  path: `${base(view)}/purpose`,
  fields: [
    {
      name: 'purpose',
      label: 'New purpose',
      type: 'select',
      required: true,
      options: [{ value: '', label: 'Choose a purpose…' }, ...(view.purposes || []).filter(({ key }) => key !== view.purpose).map(({ key, label }) => ({ value: key, label }))],
    },
    REASON,
  ],
  message: 'Loan purpose changed',
})

export const addOwnLoanForm = (view, ownLoans) => ({
  title: 'Add one of the applicant’s loans with us',
  description: 'These are found by the applicant’s ID and contact details. The balance comes from the LMS, not from here.',
  submitLabel: 'Add loan',
  path: `${base(view)}/buyouts`,
  fields: [
    {
      name: 'loanId',
      label: 'Loan',
      type: 'select',
      required: true,
      options: [
        { value: '', label: 'Choose a loan…' },
        ...ownLoans.map((loan) => ({
          value: loan.id,
          label: `${[loan.reference, loan.productName].filter(Boolean).join(', ')} (${loan.available ? (loan.balance === null || loan.balance === undefined ? 'balance not known yet' : `${exactMoney(loan.balance)} owing`) : 'already being settled'})`,
          disabled: !loan.available,
        })),
      ],
    },
  ],
  body: (values) => ({ kind: 'internal', loanId: values.loanId }),
  message: 'Loan added',
})

/** `account`: a reported account to settle, whose details are already on the case. */
export const addLoanForm = (view, kind, account = null) => ({
  title: kind === 'non_performing' ? 'Settle a non-performing account' : 'Add a loan at another institution',
  description: 'Enter what the applicant or their papers say. None of it is relied on until it is verified with the institution.',
  submitLabel: 'Add loan',
  path: `${base(view)}/buyouts`,
  wide: true,
  initial: account ? { institution: account.institution || '', accountReference: account.accountReference || '', outstandingBalance: account.balance ?? '' } : {},
  fields: [
    { name: 'institution', label: 'Institution', type: 'text', required: true },
    { name: 'accountReference', label: 'Account or loan number', type: 'text', required: true },
    { name: 'contactPhone', label: 'Institution’s phone number', type: 'text', hint: 'A phone number or an email address is needed.' },
    { name: 'contactEmail', label: 'Institution’s email address', type: 'text' },
    { name: 'originalAmount', label: 'Original loan amount', type: 'money', required: true },
    { name: 'outstandingBalance', label: 'Outstanding balance', type: 'money', required: true },
    { name: 'settlementAmount', label: 'Amount to settle it', type: 'money', required: true },
    { name: 'monthlyRepayment', label: 'Monthly repayment', type: 'money', required: true },
    { name: 'remainingTenure', label: 'Months left', type: 'number', required: true },
    { name: 'quotationIssuedOn', label: 'Quotation dated', type: 'date', required: true, latest: 'today' },
    { name: 'quotationExpiresOn', label: 'Quotation expires on', type: 'date', hint: 'Leave empty if it doesn’t say.' },
  ],
  body: (values) => ({
    kind,
    ...(account ? { accountId: account.id } : {}),
    institution: trimmed(values.institution),
    accountReference: trimmed(values.accountReference),
    contact: { ...(given(values.contactPhone) ? { phone: trimmed(values.contactPhone) } : {}), ...(given(values.contactEmail) ? { email: trimmed(values.contactEmail) } : {}) },
    originalAmount: amountOf(values.originalAmount),
    outstandingBalance: amountOf(values.outstandingBalance),
    settlementAmount: amountOf(values.settlementAmount),
    monthlyRepayment: amountOf(values.monthlyRepayment),
    remainingTenure: Number(values.remainingTenure),
    quotationIssuedOn: values.quotationIssuedOn,
    ...(values.quotationExpiresOn ? { quotationExpiresOn: values.quotationExpiresOn } : {}),
  }),
  message: 'Loan added. Upload its settlement quotation next.',
})

export const releaseLoanForm = (view, loan) => ({
  title: `Take off ${loanTitle(loan)}`,
  description: 'This application will no longer settle it. It stays in the history, and another application can settle it.',
  submitLabel: 'Take it off',
  tone: 'destructive',
  path: `${base(view)}/buyouts/${loan.id}/release`,
  fields: [REASON],
  message: 'Loan taken off',
})

export const quotationForm = (view, loan) => ({
  title: `Settlement quotation from ${loan.institution}`,
  description: 'A new quotation is verified from the start.',
  submitLabel: 'Upload quotation',
  path: `${base(view)}/buyouts/${loan.id}/quotation`,
  fields: [
    { name: 'file', label: 'Quotation', type: 'file', required: true, hint: FILE_HINT },
    { name: 'quotationIssuedOn', label: 'Dated', type: 'date', required: true, latest: 'today' },
    { name: 'quotationExpiresOn', label: 'Expires on', type: 'date', hint: 'Leave empty if it doesn’t say.' },
    { name: 'settlementAmount', label: 'Settlement amount on it', type: 'money', hint: `Leave empty if it is still ${exactMoney(loan.stated.settlement)}.` },
  ],
  body: (values) => formData({ ...values, settlementAmount: amountOf(values.settlementAmount) }),
  message: 'Quotation uploaded. It has to be verified next.',
})

export const figuresForm = (view, loan) => ({
  title: `LMS figures for ${loanTitle(loan)}`,
  description: 'Copy what the LMS shows today. Someone else checks it there again.',
  submitLabel: 'Save figures',
  method: 'PUT',
  path: `${base(view)}/buyouts/${loan.id}/figures`,
  initial: { reference: loan.lmsReference || '' },
  fields: [
    { name: 'reference', label: 'LMS loan number or statement', type: 'text', required: true },
    { name: 'balance', label: 'Balance', type: 'money', required: true },
    { name: 'settlementAmount', label: 'Amount to settle it', type: 'money', required: true },
    { name: 'monthlyRepayment', label: 'Monthly repayment', type: 'money', required: true },
  ],
  body: (values) => ({ reference: trimmed(values.reference), balance: amountOf(values.balance), settlementAmount: amountOf(values.settlementAmount), monthlyRepayment: amountOf(values.monthlyRepayment) }),
  message: 'Figures saved. They have to be verified next.',
})

/** The figures aren't filled in for the verifier: typing them from the source is the check. */
export const verifyLoanForm = (view, loan) => {
  const internal = loan.kind === 'internal'
  const shown = internal ? loan.recorded : loan.stated
  const hint = (value) => (value === null || value === undefined ? undefined : `${internal ? 'Recorded' : 'Stated'}: ${exactMoney(value)}`)
  return {
    title: `Verify the settlement of ${loanTitle(loan)}`,
    description: internal ? 'Look this loan up in the LMS yourself before you decide.' : 'Confirm the amount with the institution itself. The quotation alone isn’t proof.',
    submitLabel: 'Save decision',
    path: `${base(view)}/buyouts/${loan.id}/decision`,
    wide: true,
    fields: [
      decisionField(internal ? 'The LMS shows these figures.' : 'The institution confirmed these figures.'),
      { name: 'settlementAmount', label: 'Settlement amount', type: 'money', required: true, hint: hint(shown?.settlement), showIf: isVerified },
      { name: 'balance', label: 'Outstanding balance', type: 'money', required: true, hint: hint(shown?.balance), showIf: isVerified },
      { name: 'monthlyRepayment', label: 'Monthly repayment', type: 'money', required: true, hint: hint(shown?.repayment), showIf: isVerified },
      ...(loan.kind === 'non_performing'
        ? [{ name: 'creditorAccepts', label: 'The creditor accepts this amount to clear the account', type: 'checkbox', required: true, missing: 'Confirm this with the creditor first.', showIf: isVerified }]
        : []),
      ...(internal ? [] : confirmationFields(view.rules.requireCreditorConfirmation, loan.institution)),
      commentsField,
    ],
    body: (values) => ({
      decision: values.decision,
      comments: trimmed(values.comments),
      ...(isVerified(values)
        ? { settlementAmount: amountOf(values.settlementAmount), balance: amountOf(values.balance), monthlyRepayment: amountOf(values.monthlyRepayment), ...(values.creditorAccepts ? { creditorAccepts: true } : {}) }
        : {}),
      ...confirmationBody(values),
    }),
    message: 'Decision saved',
  }
}

export const closeLoanForm = (view, loan) => ({
  title: `Close ${loanTitle(loan)}`,
  description: loan.kind === 'internal' ? 'Do this once the LMS shows the old loan at zero and the books agree. The old loan is then marked settled here.' : 'Do this once the payment agrees with the books.',
  submitLabel: 'Mark as settled',
  path: `${base(view)}/buyouts/${loan.id}/close`,
  fields: [
    { name: 'reference', label: 'Accounting or LMS reference', type: 'text', required: true },
    { name: 'note', label: 'How it was reconciled', type: 'textarea', required: true },
  ],
  message: 'Loan marked as settled',
})

// ---------------------------------------------------------------------------
// Reported accounts and clearance letters
// ---------------------------------------------------------------------------

export const addAccountForm = (view) => ({
  title: 'Add a reported account',
  description: 'For an account the credit report still shows, or will show.',
  submitLabel: 'Add account',
  path: `${base(view)}/non-performing-accounts`,
  initial: { category: 'non_performing' },
  fields: [
    { name: 'institution', label: 'Institution', type: 'text', required: true },
    { name: 'accountReference', label: 'Account or loan number', type: 'text', required: true },
    { name: 'category', label: 'Reported as', type: 'select', options: Object.entries(CATEGORIES).map(([value, label]) => ({ value, label })) },
    { name: 'balance', label: 'Reported balance', type: 'money' },
    { name: 'classifiedOn', label: 'Classified on', type: 'date', latest: 'today' },
  ],
  body: (values) => ({
    institution: trimmed(values.institution),
    accountReference: trimmed(values.accountReference),
    category: values.category,
    ...(given(values.balance) ? { balance: amountOf(values.balance) } : {}),
    ...(values.classifiedOn ? { classifiedOn: values.classifiedOn } : {}),
  }),
  message: 'Account added',
})

export const letterForm = (view, account) => ({
  title: 'Add a clearance letter',
  description: `For ${accountName(account)}. A new letter replaces the last one; both stay on file.`,
  submitLabel: 'Upload letter',
  path: `${base(view)}/non-performing-accounts/${account.id}/letters`,
  accept: view.rules.letterFileTypes,
  fields: [
    { name: 'file', label: 'Clearance letter', type: 'file', required: true, hint: `Up to ${view.rules.letterMaximumKb} KB.` },
    ...(account.institution ? [] : [{ name: 'institution', label: 'Institution the account is with', type: 'text', required: true, hint: 'The credit report doesn’t name it.' }]),
    { name: 'issuer', label: 'Issued by', type: 'text', hint: account.institution ? `Leave empty if it is ${account.institution}.` : 'Leave empty if it is the same institution.' },
    { name: 'referenceNo', label: 'Letter reference', type: 'text', required: true },
    { name: 'issuedOn', label: 'Dated', type: 'date', required: true, latest: 'today' },
    { name: 'clearedOn', label: 'Account cleared on', type: 'date', required: true, latest: 'today' },
  ],
  body: (values) => formData({ ...values, issuer: trimmed(values.issuer) || trimmed(values.institution) }),
  message: 'Letter uploaded. It has to be verified next.',
})

export const verifyLetterForm = (view, account, letter) => ({
  title: 'Verify the clearance letter',
  description: `Letter ${letter.referenceNo} dated ${dayLabel(letter.issuedOn)}, for ${accountName(account)}. Verified means the issuer confirmed it; it isn’t an approval of the loan.`,
  submitLabel: 'Save decision',
  path: `${base(view)}/clearance-letters/${letter.id}/decision`,
  wide: true,
  fields: [decisionField('The issuer confirmed the letter.'), ...confirmationFields(view.rules.requireIssuerConfirmation, letter.issuer || 'the issuer'), commentsField],
  body: (values) => ({ decision: values.decision, comments: trimmed(values.comments), ...confirmationBody(values) }),
  message: 'Decision saved',
})

export const assessAccountForm = (view, account) => ({
  title: 'Assess the risk of this account',
  description: `Your own judgement of ${accountName(account)}. Someone else still approves the case.`,
  submitLabel: 'Save assessment',
  path: `${base(view)}/non-performing-accounts/${account.id}/assessment`,
  fields: [
    {
      name: 'outcome',
      label: 'The risk is',
      type: 'choice',
      required: true,
      missing: 'Choose one.',
      options: [
        { value: 'acceptable', label: 'Acceptable' },
        { value: 'unacceptable', label: 'Unacceptable', hint: 'The case can’t be approved with it.' },
      ],
    },
    { name: 'note', label: 'Why', type: 'textarea', required: true },
  ],
  message: 'Assessment saved',
})

// ---------------------------------------------------------------------------
// The rules, and a split that changed after the approval
// ---------------------------------------------------------------------------

export const currentRulesForm = (view) => ({
  title: `Use version ${view.rules.currentVersion} of the rules`,
  description: `This case follows ${view.rules.version ? `version ${view.rules.version}, the rules in force when it was filed` : 'the rules in force when it was filed'}. Changing them can change what the case still needs.`,
  submitLabel: 'Use the current rules',
  path: `${base(view)}/policy`,
  fields: [REASON],
  message: 'The case now follows the current rules',
})

export const askReapprovalForm = (view) => ({
  title: 'Ask for the new split to be approved',
  description: 'Nothing more is paid until someone who may approve loans has approved the changed amounts. The applicant is asked too if their top-up gets smaller.',
  submitLabel: 'Ask for approval',
  path: `${base(view)}/reapprovals`,
  fields: [REASON],
  message: 'Asked for the new split to be approved',
})

export const decideReapprovalForm = (view, request) => ({
  title: 'Decide on the changed split',
  description: `${request.requestedByName} asked: ${request.reason}`,
  submitLabel: 'Save decision',
  path: `${base(view)}/reapprovals/${request.id}/decision`,
  fields: [
    {
      name: 'decision',
      label: 'Your decision',
      type: 'choice',
      required: true,
      missing: 'Choose a decision.',
      options: [
        { value: 'approve', label: 'Approve', hint: 'Payments go by the new amounts.' },
        { value: 'reject', label: 'Reject', hint: 'Payments stay on hold.' },
      ],
    },
    { name: 'note', label: 'Why', type: 'textarea', required: true },
  ],
  message: 'Decision saved',
})

export const reopenApprovalForm = (view) => ({
  title: 'Take the approval back',
  description: 'The offer no longer stands and the applicant is told. The case returns to approval. This works only while nothing has been paid.',
  submitLabel: 'Take it back',
  tone: 'destructive',
  path: `${base(view)}/reopen-approval`,
  fields: [REASON],
  message: 'Approval taken back',
})

// ---------------------------------------------------------------------------
// Payments. This system moves no money: it records what somebody did at the bank.
// ---------------------------------------------------------------------------

/** `idempotencyKey` belongs to the opened form, so sending it twice starts one payment. */
export const startPaymentForm = (view, { loan = null, amount, idempotencyKey }) => ({
  title: loan ? `Start the payment to ${loan.institution}` : 'Start the top-up payment',
  description: `This records an instruction to pay ${exactMoney(amount)}. It moves no money: make the payment at the bank, then add the proof here.`,
  submitLabel: 'Record as started',
  path: `${base(view)}/settlements`,
  fields: [{ name: 'beneficiaryAccount', label: 'Account to pay into', type: 'text', hint: loan ? `Leave empty to use the loan’s own number, ${loan.accountReference}.` : 'The applicant’s account.' }],
  body: (values) => ({
    idempotencyKey,
    component: loan ? 'settlement' : 'top_up',
    ...(loan ? { buyoutId: loan.id } : {}),
    ...(given(values.beneficiaryAccount) ? { beneficiaryAccount: trimmed(values.beneficiaryAccount) } : {}),
  }),
  message: (data) => (data.duplicate ? 'This payment was already started' : 'Payment recorded as started. No money has moved yet.'),
})

export const evidenceForm = (view, payment, kind) => ({
  title: kind === 'payment_proof' ? 'Add the proof of payment' : `Add ${payment.beneficiary}’s confirmation`,
  description: kind === 'payment_proof' ? 'The bank’s proof that the money left.' : 'Their own letter or message saying the loan is settled.',
  submitLabel: 'Upload',
  path: `${base(view)}/settlements/${payment.id}/documents?kind=${kind}`,
  fields: [{ name: 'file', label: 'File', type: 'file', required: true, hint: FILE_HINT }],
  body: formData,
  message: 'Evidence added',
})

/** `loan`: the loan it settles, or null for the top-up, which is paid in one amount. */
export const confirmPaymentForm = (view, payment, loan) => ({
  title: `Confirm the payment to ${payment.beneficiary}`,
  description: `${exactMoney(payment.amount)} is due. Confirm it only once you have seen that it arrived. Whoever started the payment can’t confirm it.`,
  submitLabel: 'Confirm payment',
  path: `${base(view)}/settlements/${payment.id}/confirm`,
  fields: [
    { name: 'paymentReference', label: 'Bank or LMS reference', type: 'text', required: true },
    { name: 'paymentDate', label: 'Paid on', type: 'date', required: true, latest: 'today' },
    ...(loan ? [{ name: 'confirmedAmount', label: 'Amount that arrived', type: 'money', hint: `Leave empty if it was the full ${exactMoney(payment.amount)}. A smaller amount leaves the rest to be paid.` }] : []),
    ...(loan && loan.kind !== 'internal' ? [{ name: 'confirmationReference', label: 'Creditor’s confirmation reference', type: 'text', required: view.rules.requireCreditorConfirmation }] : []),
    { name: 'note', label: 'Note', type: 'textarea' },
  ],
  body: (values) => ({
    paymentReference: trimmed(values.paymentReference),
    paymentDate: values.paymentDate,
    ...(given(values.confirmedAmount) ? { confirmedAmount: amountOf(values.confirmedAmount) } : {}),
    ...(given(values.confirmationReference) ? { confirmationReference: trimmed(values.confirmationReference) } : {}),
    ...(given(values.note) ? { note: trimmed(values.note) } : {}),
  }),
  message: 'Payment confirmed',
})

export const failPaymentForm = (view, payment) => {
  const waiting = payment.status === 'initiated'
  return {
    title: waiting ? 'The payment failed' : 'The payment came back',
    description: waiting ? 'Use this when the payment didn’t go through. You can then start it again.' : 'Use this when a confirmed payment was reversed. It then has to be paid again.',
    submitLabel: waiting ? 'Record as failed' : 'Record as reversed',
    tone: 'destructive',
    path: `${base(view)}/settlements/${payment.id}/fail`,
    fields: [{ name: 'reason', label: 'What happened', type: 'textarea', required: true }],
    body: (values) => ({ outcome: waiting ? 'failed' : 'reversed', reason: trimmed(values.reason) }),
    message: waiting ? 'Payment recorded as failed' : 'Payment recorded as reversed',
  }
}

export const reconcileForm = (view, payment) => ({
  title: 'Reconcile the top-up',
  description: 'Say that the payment agrees with the books.',
  submitLabel: 'Mark as reconciled',
  path: `${base(view)}/settlements/${payment.id}/reconcile`,
  fields: [
    { name: 'reference', label: 'Accounting or LMS reference', type: 'text', required: true },
    { name: 'note', label: 'How it was reconciled', type: 'textarea', required: true },
  ],
  message: 'Top-up reconciled',
})

// ---------------------------------------------------------------------------
// Booking in the LMS by hand
// ---------------------------------------------------------------------------

export const bookingForm = (view) => ({
  title: 'Record the LMS booking',
  description: 'Use this after someone booked the new loan in the LMS. This page doesn’t send anything to the LMS. Someone else then looks it up there.',
  submitLabel: 'Record booking',
  path: `${base(view)}/lms/bookings`,
  fields: [
    { name: 'lmsReference', label: 'LMS loan number', type: 'text', required: true },
    { name: 'bookedOn', label: 'Booked on', type: 'date', required: true, latest: 'today' },
    { name: 'amount', label: 'Amount booked', type: 'money', required: true, hint: view.approved ? `Approved: ${exactMoney(view.approved.amount)}` : undefined },
    { name: 'file', label: 'Evidence from the LMS', type: 'file', required: true, hint: FILE_HINT },
    { name: 'note', label: 'Note', type: 'textarea' },
  ],
  body: (values) => formData({ ...values, amount: amountOf(values.amount) }),
  message: 'Booking recorded. Someone else has to check it.',
})

export const decideBookingForm = (view, record) => ({
  title: `Check LMS loan ${record.lmsReference}`,
  description: `Look it up in the LMS yourself. It should show ${exactMoney(record.amount)}, booked on ${dayLabel(record.bookedOn)}.`,
  submitLabel: 'Save',
  path: `${base(view)}/lms/bookings/${record.id}/decision`,
  fields: [
    {
      name: 'decision',
      label: 'In the LMS',
      type: 'choice',
      required: true,
      missing: 'Choose one.',
      options: [
        { value: 'confirm', label: 'It is there', hint: 'The number and the amount match.' },
        { value: 'reject', label: 'It isn’t', hint: 'Missing, or it doesn’t match.' },
      ],
    },
    { name: 'note', label: 'What you saw', type: 'textarea', required: true },
  ],
  message: 'Booking checked',
})
