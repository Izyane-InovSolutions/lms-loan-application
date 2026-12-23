/**
 * The credit department's rules for buyouts, consolidation and reported accounts, as Settings
 * shows them (backend/docs/loan-buyouts.md). The server owns the rules: it checks every value and
 * keeps every version. This file only names the fields, for the form and for comparing a draft.
 */
import { CATEGORIES, TREATMENTS } from './obligations'

/** The purposes an administrator can offer, in the order they are shown. The labels are for staff. */
export const POLICY_PURPOSES = [
  ['INTERNAL_LOAN_BUYOUT', 'Settle a loan with us'],
  ['EXTERNAL_LOAN_BUYOUT', 'Settle a loan elsewhere'],
  ['BUYOUT_WITH_TOPUP', 'Settle loans and borrow more'],
  ['LOAN_CONSOLIDATION', 'Combine several loans into one'],
  ['NON_PERFORMING_ACCOUNT_CLEARANCE', 'Apply with a clearance letter'],
  ['NON_PERFORMING_ACCOUNT_BUYOUT', 'Settle a non-performing account'],
]

const FILE_TYPES = [
  ['application/pdf', 'PDF'],
  ['image/jpeg', 'JPG'],
  ['image/png', 'PNG'],
]

/**
 * The plain fields, by section. `type`: number, money, percent, text, toggle, choice, files or
 * roles ('cases.decide' limits it to roles that may approve). `optional`: empty means `none`.
 */
export const POLICY_FIELDS = {
  buyouts: [
    { key: 'maximumLoans', label: 'Most loans one application can settle', type: 'number' },
    { key: 'maximumInternalLoans', label: 'Most of our own loans', type: 'number', optional: true, none: 'No separate limit' },
    { key: 'maximumExternalLoans', label: 'Most loans at other institutions', type: 'number', optional: true, none: 'No separate limit' },
    { key: 'quotationDays', label: 'Days a quotation is good for', type: 'number', hint: 'Only where the quotation gives no expiry date.' },
    { key: 'verificationDays', label: 'Days verified figures are good for', type: 'number', optional: true, none: 'Until the quotation expires' },
    { key: 'surplusAllowance', label: 'Most a buyout without a top-up may leave over', type: 'money' },
    { key: 'maximumTopUp', label: 'Largest top-up', type: 'money', optional: true, none: 'No limit' },
    { key: 'maximumTopUpShare', label: 'Largest top-up as a share of the loan', type: 'percent', optional: true, none: 'No limit' },
    { key: 'requireCreditorConfirmation', label: 'Settlement amounts must be confirmed with the creditor', type: 'toggle', hint: 'The creditor must also confirm that the payment settled the loan.' },
  ],
  consolidation: [
    { key: 'minimumLoans', label: 'Fewest loans a consolidation settles', type: 'number' },
    { key: 'allowTopUp', label: 'A consolidation may include a top-up', type: 'toggle' },
  ],
  affordability: [
    {
      key: 'provisionalTreatment',
      label: 'When a loan being settled stops counting as a commitment',
      type: 'choice',
      options: [
        ['none', 'Only once its creditor has been paid'],
        ['after_verification', 'Once its settlement figures are verified'],
      ],
      hint: 'The second choice lets a loan be approved on commitments that are still owed.',
    },
    {
      key: 'commitmentsFrom',
      label: 'Which commitments count',
      type: 'choice',
      options: [
        ['stated', 'What the applicant stated'],
        ['higher_of_stated_and_bureau', 'The higher of what they stated and the credit report'],
      ],
    },
  ],
  nonPerforming: [
    { key: 'minimumBalance', label: 'Smallest balance that counts', type: 'money' },
    { key: 'delinquentAfterDays', label: 'Days in arrears before an account counts as in arrears', type: 'number' },
    { key: 'assessBuyouts', label: 'An account this loan settles also needs a risk assessment', type: 'toggle' },
    {
      key: 'automaticDecline',
      label: 'When a reported account would lead to an automatic decline',
      type: 'choice',
      options: [
        ['manual_review', 'An officer reviews the case first'],
        ['as_usual', 'Decline as the policy rules say'],
      ],
    },
  ],
  clearanceLetters: [
    { key: 'validityDays', label: 'Days a letter is good for', type: 'number', optional: true, none: 'No limit' },
    { key: 'requireIssuerConfirmation', label: 'Letters must be confirmed with the issuer', type: 'toggle' },
    { key: 'maximumFileKb', label: 'Largest file, in KB', type: 'number' },
    { key: 'fileTypes', label: 'File types accepted', type: 'files', options: FILE_TYPES },
  ],
  settlements: [
    { key: 'startWithinDays', label: 'Days to start paying a creditor', type: 'number', hint: 'Counted from the day the offer is accepted.' },
    { key: 'confirmWithinDays', label: 'Days to confirm a payment', type: 'number' },
    { key: 'separateReconciler', label: 'Whoever confirmed a payment can’t reconcile it', type: 'toggle', hint: 'Whoever started it never can.' },
    { key: 'reapprovalRoles', label: 'Who approves a split that changed after the approval', type: 'roles', permission: 'cases.decide', none: 'The same roles as for the loan purpose' },
  ],
  lms: [
    { key: 'loansMethod', label: 'LMS path that lists a borrower’s loans', type: 'text', optional: true, none: 'Not used', hint: 'Starts with “/”. Leave empty until the LMS offers it.' },
    { key: 'balanceMethod', label: 'LMS path that gives a loan’s balance', type: 'text', optional: true, none: 'Not used', hint: 'Without it an officer records the balance and somebody else verifies it.' },
    { key: 'sendSplit', label: 'Send the settlements with the booking', type: 'toggle', hint: 'Only if the LMS accepts these fields.' },
    {
      key: 'bookBeforeTopUp',
      label: 'Book the new loan before the top-up is paid',
      type: 'choice',
      options: [
        ['when_connected', 'When the LMS is connected'],
        ['always', 'Always'],
        ['never', 'Never'],
      ],
    },
    { key: 'manualBooking', label: 'Staff may record a booking they made in the LMS by hand', type: 'toggle', hint: 'Somebody else then checks it in the LMS.' },
  ],
  reminders: [
    { key: 'applicantEveryDays', label: 'Days between reminders to the applicant', type: 'number', optional: true, none: 'No reminders' },
    { key: 'applicantMost', label: 'Most reminders to the applicant', type: 'number' },
    { key: 'staffAfterDays', label: 'Days before staff are reminded', type: 'number', optional: true, none: 'No reminders' },
    { key: 'escalateAfterDays', label: 'Days before a case is escalated', type: 'number', optional: true, none: 'Never' },
    { key: 'escalateToRoles', label: 'Who it is escalated to', type: 'roles', none: 'Nobody' },
  ],
}

export const SECTION_LABELS = {
  purposes: 'Loan purposes',
  buyouts: 'Limits and quotations',
  consolidation: 'Consolidation',
  affordability: 'Affordability',
  nonPerforming: 'Reported accounts',
  clearanceLetters: 'Clearance letters',
  settlements: 'Payments to creditors',
  lms: 'LMS',
  notices: 'Messages to applicants',
  reminders: 'Reminders and escalation',
}

const PURPOSE_FIELDS = { enabled: 'offered', products: 'loan products', approverRoles: 'who approves', documents: 'supporting documents' }
const NUMERIC = ['number', 'money', 'percent']

/** The rules as a form holds them: numbers as they are typed, and each purpose's documents one per line. */
export const formOf = (policy) => {
  const form = JSON.parse(JSON.stringify(policy))
  delete form.enabled
  Object.entries(POLICY_FIELDS).forEach(([section, fields]) =>
    fields.filter(({ type }) => NUMERIC.includes(type)).forEach(({ key }) => {
      form[section][key] = form[section][key] === null || form[section][key] === undefined ? '' : String(form[section][key])
    })
  )
  Object.values(form.purposes).forEach((entry) => {
    entry.documents = entry.documents.join('\n')
  })
  return form
}

/** The form as the server takes it. A number that can't be read goes as it was typed, for the server to refuse by name. */
export const bodyOf = (form, note = '') => {
  const body = JSON.parse(JSON.stringify(form))
  Object.entries(POLICY_FIELDS).forEach(([section, fields]) =>
    fields.filter(({ type }) => NUMERIC.includes(type)).forEach(({ key }) => {
      const typed = String(body[section][key]).replace(/[\s,]/g, '')
      body[section][key] = typed === '' ? null : Number.isFinite(Number(typed)) ? Number(typed) : typed
    })
  )
  Object.values(body.purposes).forEach((entry) => {
    entry.documents = entry.documents
      .split('\n')
      .map((line) => line.trim())
      .filter(Boolean)
  })
  return { ...body, ...(note.trim() ? { note: note.trim() } : {}) }
}

const listed = (values, none, nameOf = (value) => value) => (Array.isArray(values) && values.length ? values.map(nameOf).join(', ') : none)

/** A value in words, for the field it belongs to. `names`: { role(key), product(id) }. */
export const valueLabel = (field, value, names) => {
  if (field.type === 'toggle') return value ? 'Yes' : 'No'
  if (field.type === 'choice') return field.options.find(([key]) => key === value)?.[1] || String(value)
  if (field.type === 'files') return listed(value, 'None', (key) => FILE_TYPES.find(([type]) => type === key)?.[1] || key)
  if (field.type === 'roles') return listed(value, field.none, names.role)
  if (value === null || value === undefined || value === '') return field.none || 'Empty'
  if (field.type === 'money') return `K${Number(value).toLocaleString('en-ZM')}`
  return field.type === 'percent' ? `${value}%` : String(value)
}

/** One changed rule in words: { section, label, from, to }. `path` is the server's, like "buyouts.maximumLoans". */
export const changeLabel = (path, { from, to }, names, notices = {}) => {
  const [section, key, part] = path.split('.')
  const say = (label, words) => ({ section: SECTION_LABELS[section] || section, label, from: words(from), to: words(to) })
  const field = POLICY_FIELDS[section]?.find((entry) => entry.key === key)
  if (field) return say(field.label, (value) => valueLabel(field, value, names))
  if (section === 'purposes') {
    const purpose = POLICY_PURPOSES.find(([id]) => id === key)?.[1] || key
    return say(`${purpose}: ${PURPOSE_FIELDS[part] || part}`, (value) =>
      part === 'enabled' ? (value ? 'Yes' : 'No') : part === 'products' ? listed(value, 'Every product', names.product) : part === 'approverRoles' ? listed(value, 'Anyone who may approve', names.role) : listed(value, 'None')
    )
  }
  if (section === 'nonPerforming') {
    const category = path.split('.').pop()
    const whole = (value) => (value && typeof value === 'object' ? listed(Object.entries(value), 'None', ([name, treatment]) => `${CATEGORIES[name] || name}: ${TREATMENTS[treatment] || treatment}`) : value ? TREATMENTS[value] || value : 'As for every product')
    return say(key === 'products' ? `${names.product(part)}: ${CATEGORIES[category] || 'its own treatment'}` : CATEGORIES[category] || category, whole)
  }
  if (section === 'notices') return say(`${notices[key]?.label || key}: ${{ enabled: 'sent', headline: 'headline', body: 'message' }[part] || part}`, (value) => (typeof value === 'boolean' ? (value ? 'Yes' : 'No') : value || 'Empty'))
  return say(path, (value) => (value === null || value === undefined ? 'Empty' : typeof value === 'object' ? JSON.stringify(value) : String(value)))
}

export const VERSION_STATUS = { current: 'In force', draft: 'Waiting for approval', replaced: 'Replaced', rejected: 'Rejected', withdrawn: 'Withdrawn' }
