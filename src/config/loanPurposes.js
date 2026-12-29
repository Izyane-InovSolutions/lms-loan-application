/**
 * What a loan is for, on the application form: the loans it settles, the reported accounts it
 * clears, and the papers that go with them (backend/docs/loan-buyouts.md).
 *
 * The server decides which purposes are open (GET /loan-purposes), works out every amount
 * (POST /loan-purposes/estimate) and checks all of this again when the application is
 * submitted. What is here is only what the form needs: which fields to ask for, what to say
 * when one is missing, and the body to send.
 *
 * The answers live in loanData.purpose, so they are drafted and resumed with the loan terms:
 *   { type, loans: [{ kind, loanId | institution, … }], accounts: [{ institution, … }] }
 * Files are in the form's documents, at the same position: documents.buyout[0].quotation
 * (slot buyout.0.quotation) and documents.npa[0].letter (utils/documentSlots.js).
 */

import { readDocument } from '../utils/documentSlots.js'

export const NORMAL = 'NORMAL_LOAN'
export const CLEARANCE = 'NON_PERFORMING_ACCOUNT_CLEARANCE'
export const CONSOLIDATION = 'LOAN_CONSOLIDATION'

/** The most reported accounts one application can list (purpose_submission.py MOST_ACCOUNTS). */
export const MAX_ACCOUNTS = 20

/** Nothing on offer: the feature is switched off, or this server doesn't have it. */
export const NO_PURPOSES = { enabled: false, available: false, purposes: [], maximumLoans: 0, minimumConsolidation: 2, topUp: [], documents: {}, clearanceLetters: null }

export const blankLoan = (kind) => ({
  kind,
  institution: '',
  accountReference: '',
  contactName: '',
  contactPhone: '',
  contactEmail: '',
  originalAmount: '',
  outstandingBalance: '',
  settlementAmount: '',
  monthlyRepayment: '',
  remainingTenure: '',
  quotationIssuedOn: '',
  quotationExpiresOn: '',
})

export const blankAccount = () => ({ institution: '', accountReference: '', balance: '', classification: '', classifiedOn: '', hasLetter: '', letterReference: '', letterIssuer: '', letterIssuedOn: '', letterClearedOn: '' })

/** The chosen purpose's key; a loan with nothing chosen is a normal one. */
export const purposeType = (purpose) => purpose?.type || NORMAL

const entryOf = (catalog, type) => (catalog?.purposes || []).find((entry) => entry.key === type)

/** What the purpose is called, for headings and the summary. */
export const purposeLabel = (catalog, type) => entryOf(catalog, type)?.label || ''

/** The purposes an applicant can choose for this loan, a normal loan first. Empty when there is nothing to choose. */
export const purposeChoices = (catalog, productId) => {
  if (!catalog?.enabled) return []
  const open = (catalog.purposes || []).filter((entry) => entry.key === NORMAL || entry.products.includes(productId))
  return open.some((entry) => entry.key !== NORMAL) ? open : []
}

/** The kinds of loan a purpose settles: internal, external, non_performing. */
export const kindsOf = (catalog, type) => entryOf(catalog, type)?.settles || []

/** Whether the loan applied for pays off others, so the server's estimate replaces the form's own affordability check. */
export const settlesLoans = (catalog, purpose) => kindsOf(catalog, purposeType(purpose)).length > 0

/** The supporting documents a purpose asks for, for each loan (or, for a clearance, each account). */
export const supportingDocuments = (catalog, type) => catalog?.documents?.[type] || []

/** Whether this loan (still) allows what was chosen. A normal loan always is. */
export const purposeIsOpen = (catalog, purpose, productId) =>
  purposeType(purpose) === NORMAL || purposeChoices(catalog, productId).some((entry) => entry.key === purposeType(purpose))

/**
 * The answers after another purpose is chosen: the loans it can also settle stay, with their
 * quotations; the rest go, with their files. Supporting documents go too, since each purpose
 * asks for its own. Returns { purpose, documents }.
 */
export const changePurpose = (catalog, purpose, documents, type) => {
  const kinds = kindsOf(catalog, type)
  const kept = (purpose?.loans || []).map((loan, index) => ({ loan, files: documents?.buyout?.[index] })).filter(({ loan }) => kinds.includes(loan.kind))
  // One kind of loan that isn't ours: there is always at least one to describe.
  const others = kinds.filter((kind) => kind !== 'internal')
  const loans = kept.length || kinds.length !== 1 || !others.length ? kept.map(({ loan }) => loan) : [blankLoan(others[0])]
  const rest = Object.fromEntries(Object.entries(documents || {}).filter(([group]) => group !== 'buyout' && group !== 'npa'))
  const buyout = kept.map(({ files }) => (files?.quotation ? { quotation: files.quotation } : {}))
  return {
    purpose: type === NORMAL ? null : type === CLEARANCE ? { type, loans: [], accounts: [blankAccount()] } : { type, loans, accounts: [] },
    documents: buyout.length ? { ...rest, buyout } : rest,
  }
}

/** A loan's name on the page and in messages. */
export const loanName = (loan, index, ownLoans = []) => {
  if (loan.kind === 'internal') {
    const own = ownLoans.find((entry) => entry.id === loan.loanId)
    return own ? `${own.productName} ${own.reference}` : 'Your loan with us'
  }
  return loan.institution.trim() || `Loan ${index + 1}`
}

/**
 * Every file the purpose asks for, as upload slots: { slot, label, name, kind, index }, all of
 * them required. `kind` is quotation, letter or support; a supporting document's position is
 * its number in the slot, so the labels follow the server's list.
 */
export const purposeSlots = (catalog, purpose, ownLoans = []) => {
  const type = purposeType(purpose)
  if (type === NORMAL) return []
  const supporting = supportingDocuments(catalog, type)
  const extra = (prefix, index, name) => supporting.map((label, number) => ({ slot: `${prefix}.${index}.support${number}`, label: `${label}, ${name}`, name: label, kind: 'support', index }))
  if (type === CLEARANCE) {
    return (purpose.accounts || []).flatMap((account, index) => {
      const name = account.institution.trim() || `account ${index + 1}`
      return [...(account.hasLetter === 'yes' ? [{ slot: `npa.${index}.letter`, label: `Clearance letter, ${name}`, name: 'Clearance letter', kind: 'letter', index }] : []), ...extra('npa', index, name)]
    })
  }
  return (purpose.loans || []).flatMap((loan, index) => {
    const name = loanName(loan, index, ownLoans)
    return [...(loan.kind === 'internal' ? [] : [{ slot: `buyout.${index}.quotation`, label: `Settlement quotation, ${name}`, name: 'Settlement quotation', kind: 'quotation', index }]), ...extra('buyout', index, name)]
  })
}

/** An amount as typed ("65,000.50"), or null when it isn't one. */
export const amountOf = (value) => {
  const text = String(value ?? '').replace(/,/g, '').trim()
  return /^\d+(\.\d{1,2})?$/.test(text) ? Number(text) : null
}

const plainReference = (value) => String(value || '').replace(/[^A-Za-z0-9]/g, '')
const isEmail = (value) => /^[^\s@]+@(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}$/.test(String(value || '').trim())

const creditorLoanErrors = (loan, at, today) => {
  const errors = {}
  const say = (field, message) => {
    errors[`${at}.${field}`] = message
  }
  if (loan.institution.trim().length < 2) say('institution', 'Name the institution the loan is with.')
  if (plainReference(loan.accountReference).length < 4) say('accountReference', 'Enter the account or loan number.')
  if (!loan.contactPhone.trim() && !loan.contactEmail.trim()) say('contactPhone', 'Give a phone number or an email address, so we can check the amount with them.')
  if (loan.contactEmail.trim() && !isEmail(loan.contactEmail)) say('contactEmail', 'Enter a valid email address, e.g. name@example.com.')
  if (!(amountOf(loan.originalAmount) > 0)) say('originalAmount', 'Enter the amount you first borrowed.')
  if (amountOf(loan.outstandingBalance) === null) say('outstandingBalance', 'Enter what you still owe.')
  if (amountOf(loan.monthlyRepayment) === null) say('monthlyRepayment', 'Enter what you repay each month.')
  const months = String(loan.remainingTenure).trim()
  if (!/^\d{1,3}$/.test(months) || Number(months) > 600) say('remainingTenure', 'Enter the months left on the loan.')
  if (!(amountOf(loan.settlementAmount) > 0)) say('settlementAmount', 'Enter the settlement amount on the quotation.')
  if (!loan.quotationIssuedOn) say('quotationIssuedOn', 'Enter the date on the quotation.')
  else if (loan.quotationIssuedOn > today) say('quotationIssuedOn', 'The quotation can’t be dated in the future.')
  if (loan.quotationExpiresOn && loan.quotationExpiresOn < today) say('quotationExpiresOn', 'This quotation has expired. Ask the institution for a new one.')
  else if (loan.quotationExpiresOn && loan.quotationIssuedOn && loan.quotationExpiresOn < loan.quotationIssuedOn) say('quotationExpiresOn', 'The quotation can’t expire before it was issued.')
  return errors
}

const accountErrors = (account, at, today) => {
  const errors = {}
  const say = (field, message) => {
    errors[`${at}.${field}`] = message
  }
  if (account.institution.trim().length < 2) say('institution', 'Name the institution the account is with.')
  if (plainReference(account.accountReference).length < 4) say('accountReference', 'Enter the account or loan number.')
  if (String(account.balance).trim() && amountOf(account.balance) === null) say('balance', 'Enter the balance as an amount, or leave it blank.')
  if (account.classifiedOn && account.classifiedOn > today) say('classifiedOn', 'That date is in the future.')
  if (!['yes', 'no'].includes(account.hasLetter)) say('hasLetter', 'Say whether you have a clearance letter.')
  if (account.hasLetter !== 'yes') return errors
  if (!account.letterReference.trim()) say('letterReference', 'Enter the letter’s reference number. If it has none, enter “none”.')
  for (const [field, missing] of [
    ['letterIssuedOn', 'Enter the date on the letter.'],
    ['letterClearedOn', 'Enter the date the account was cleared.'],
  ]) {
    if (!account[field]) say(field, missing)
    else if (account[field] > today) say(field, 'That date is in the future.')
  }
  return errors
}

/**
 * What is missing or wrong, keyed by field ("purpose.loans.0.institution",
 * "documents.buyout.0.quotation"), in the order the page shows it. `ownLoans` is null until
 * they have been looked up; `today` is YYYY-MM-DD.
 */
export const purposeErrors = ({ catalog, purpose, productId, productName = 'this loan', documents, ownLoans = null, today }) => {
  const type = purposeType(purpose)
  if (type === NORMAL) return {}
  if (!purposeIsOpen(catalog, purpose, productId)) return { 'purpose.type': `“${purposeLabel(catalog, type) || 'Settling another loan'}” isn’t available for ${productName}. Choose another loan, or apply for a new loan.` }

  const errors = {}
  const slots = purposeSlots(catalog, purpose, ownLoans || [])
  const missingFiles = (index) =>
    slots.filter((entry) => entry.index === index && !readDocument(documents, entry.slot)).forEach(({ slot, label }) => {
      errors[`documents.${slot}`] = `${label} is required.`
    })
  const seen = new Set()
  const repeated = (entry) => {
    const key = `${plainReference(entry.institution)}|${plainReference(entry.accountReference)}`.toLowerCase()
    const found = seen.has(key)
    seen.add(key)
    return found
  }

  if (type === CLEARANCE) {
    const accounts = purpose.accounts || []
    if (!accounts.length) errors['purpose.accounts'] = 'Add the account your credit report still shows.'
    accounts.forEach((account, index) => {
      Object.assign(errors, accountErrors(account, `purpose.accounts.${index}`, today))
      if (repeated(account)) errors[`purpose.accounts.${index}.accountReference`] = 'This account is already listed above.'
      missingFiles(index)
    })
    return errors
  }

  const loans = purpose.loans || []
  const fewest = type === CONSOLIDATION ? catalog.minimumConsolidation : 1
  if (loans.length < fewest) errors['purpose.loans'] = fewest > 1 ? `Choose or add at least ${fewest} loans to combine.` : 'Choose or add the loan you want to settle.'
  else if (loans.length > catalog.maximumLoans) errors['purpose.loans'] = `One application can settle up to ${catalog.maximumLoans} loans.`
  loans.forEach((loan, index) => {
    if (loan.kind === 'internal') {
      const own = ownLoans?.find((entry) => entry.id === loan.loanId)
      if (ownLoans && !own) errors['purpose.loans'] = 'A loan you chose earlier is no longer one we can settle here. Take it off.'
      else if (own && !own.available) errors['purpose.loans'] = own.unavailableReason
    } else {
      Object.assign(errors, creditorLoanErrors(loan, `purpose.loans.${index}`, today))
      if (repeated(loan)) errors[`purpose.loans.${index}.accountReference`] = 'This loan is already listed above.'
    }
    missingFiles(index)
  })
  return errors
}

const trimmed = (value) => String(value ?? '').trim()
const optional = (key, value) => (trimmed(value) ? { [key]: trimmed(value) } : {})

/** One loan as the server takes it. One of our own is only named: its figures are ours, never the applicant's. */
export const loanBody = (loan) =>
  loan.kind === 'internal'
    ? { kind: 'internal', loanId: loan.loanId }
    : {
        kind: loan.kind,
        institution: trimmed(loan.institution),
        accountReference: trimmed(loan.accountReference),
        contact: { ...optional('name', loan.contactName), ...optional('phone', loan.contactPhone), ...optional('email', loan.contactEmail) },
        originalAmount: amountOf(loan.originalAmount),
        outstandingBalance: amountOf(loan.outstandingBalance),
        settlementAmount: amountOf(loan.settlementAmount),
        monthlyRepayment: amountOf(loan.monthlyRepayment),
        remainingTenure: trimmed(loan.remainingTenure) === '' ? null : Number(loan.remainingTenure),
        quotationIssuedOn: loan.quotationIssuedOn || null,
        ...optional('quotationExpiresOn', loan.quotationExpiresOn),
      }

/** A reported account as the server takes it, with its clearance letter's details when there is one. */
export const accountBody = (account) => ({
  institution: trimmed(account.institution),
  accountReference: trimmed(account.accountReference),
  ...optional('classification', account.classification),
  ...(amountOf(account.balance) === null ? {} : { balance: amountOf(account.balance) }),
  ...optional('classifiedOn', account.classifiedOn),
  ...(account.hasLetter === 'yes'
    ? { letter: { issuer: trimmed(account.letterIssuer) || trimmed(account.institution), referenceNo: trimmed(account.letterReference), issuedOn: account.letterIssuedOn, clearedOn: account.letterClearedOn } }
    : {}),
})

/** The `purpose` of POST /applications, or undefined for a normal loan, which is submitted exactly as it always was. */
export const purposeBody = (purpose) => {
  const type = purposeType(purpose)
  if (type === NORMAL) return undefined
  return type === CLEARANCE ? { type, accounts: (purpose.accounts || []).map(accountBody) } : { type, loans: (purpose.loans || []).map(loanBody) }
}

/** The body of POST /loan-purposes/estimate: what is filled in so far. */
export const estimateBody = ({ purpose, productId, amount, tenure, income, commitments }) => ({
  productId,
  purpose: purposeType(purpose),
  amount,
  tenure,
  income: income || null,
  commitments: commitments || null,
  loans: (purpose?.loans || []).map((loan) =>
    loan.kind === 'internal'
      ? { kind: 'internal', loanId: loan.loanId }
      : { kind: loan.kind, institution: trimmed(loan.institution), settlementAmount: amountOf(loan.settlementAmount), monthlyRepayment: amountOf(loan.monthlyRepayment) }
  ),
})

const sum = (value) => `K${Number(value).toLocaleString('en-US', { maximumFractionDigits: 2 })}`

/**
 * What is wrong with an estimate, as the applicant should read it, or null. The server words its
 * refusals for the officer who sets the terms; borrowing too much is the one that an applicant
 * reads differently. Every figure in it is the server's.
 */
export const problemMessage = ({ problem, netPayable }) =>
  problem?.code === 'settlement_surplus' ? `This is ${sum(netPayable)} more than your loans and the charges come to. Borrow less, or go back to the Loan type step and choose to settle loans and borrow more.` : problem?.message || null

/**
 * Why the loan terms can't go on yet, or null. A loan of ours
 * whose balance isn't known yet doesn't hold the applicant up: an officer confirms it.
 */
export const estimateProblem = (estimate) => {
  if (estimate?.status === 'error') return estimate.message
  if (estimate?.status !== 'ready') return 'We’re still working out what this loan settles. Try again in a moment.'
  if (estimate.data.problem) return problemMessage(estimate.data)
  const applied = estimate.data.affordability[estimate.data.affordability.applied]
  return applied.passes ? null : applied.reason
}
