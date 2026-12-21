/**
 * Words and small rules shared by the pages that show a case's loans to settle, reported
 * accounts and payments (backend/docs/loan-buyouts.md). Nothing here decides anything: what
 * may be done is the server's answer, and every amount is one the server gave.
 */

export const KIND_LABELS = { internal: 'Our own loan', external: 'Loan at another institution', non_performing: 'Non-performing account' }

/** A lifecycle stage as staff and as the applicant read it. `customer` null: not the applicant's concern. */
export const STAGES = {
  APPLICATION_SUBMITTED: { staff: 'Application submitted', customer: 'Application received' },
  BUYOUT_INFORMATION_VERIFIED: { staff: 'Settlement figures verified', customer: 'Settlement amounts confirmed' },
  CLEARANCE_DOCUMENTS_VERIFIED: { staff: 'Reported accounts resolved', customer: 'Reported accounts checked' },
  CREDIT_ASSESSMENT_COMPLETED: { staff: 'Credit assessment completed', customer: 'Credit assessment done' },
  APPROVED: { staff: 'Approved', customer: 'Loan approved' },
  SETTLEMENT_INITIATED: { staff: 'Creditor payments started', customer: 'Payment of your loans started' },
  SETTLEMENT_CONFIRMED: { staff: 'Creditor payments confirmed', customer: 'Your loans are paid' },
  EXISTING_FACILITY_UPDATED: { staff: 'Settled loans closed in the books', customer: null },
  NEW_LOAN_BOOKED: { staff: 'New loan booked in the LMS', customer: 'New loan opened' },
  TOP_UP_DISBURSED: { staff: 'Top-up paid to the applicant', customer: 'Your top-up is paid' },
}

export const VERIFICATION = {
  PENDING_VERIFICATION: { label: 'Waiting to be verified', customer: 'We are checking it', tone: 'warning' },
  VERIFIED: { label: 'Verified', customer: 'Confirmed', tone: 'success' },
  REJECTED: { label: 'Rejected', customer: 'Not accepted', tone: 'danger' },
  MORE_INFORMATION_REQUIRED: { label: 'More information needed', customer: 'We need more information', tone: 'warning' },
  EXPIRED: { label: 'Expired', customer: 'Out of date', tone: 'danger' },
}

export const PAYMENT_STAGES = {
  pending: { label: 'Not paid yet', tone: 'neutral' },
  initiated: { label: 'Recorded as started', tone: 'warning' },
  awaiting_confirmation: { label: 'Waiting to be confirmed', tone: 'warning' },
  confirmed_partial: { label: 'Part paid', tone: 'warning' },
  confirmed_full: { label: 'Paid in full', tone: 'success' },
  failed: { label: 'Failed', tone: 'danger' },
  reversed: { label: 'Reversed', tone: 'danger' },
  reconciled: { label: 'Reconciled', tone: 'success' },
}

export const STANDINGS = {
  BEING_SETTLED: { label: 'Being settled by this loan', tone: 'success' },
  UPDATED_AT_BUREAU: { label: 'Updated at the bureau', tone: 'success' },
  UNACCEPTABLE: { label: 'Assessed as unacceptable', tone: 'danger' },
  CLEARED: { label: 'Cleared by a verified letter', tone: 'success' },
  ASSESSED: { label: 'Assessed as acceptable', tone: 'success' },
  UNRESOLVED: { label: 'Nothing received yet', tone: 'warning' },
  LETTER_PENDING_VERIFICATION: { label: 'Letter waiting to be verified', tone: 'warning' },
  LETTER_REJECTED: { label: 'Letter rejected', tone: 'danger' },
  LETTER_EXPIRED: { label: 'Letter expired', tone: 'danger' },
  LETTER_MORE_INFORMATION_REQUIRED: { label: 'More information needed on the letter', tone: 'warning' },
}

export const TREATMENTS = {
  ignore: 'Not looked at',
  flag: 'Shown to the officer; doesn’t hold approval',
  clear: 'Holds approval until a letter is verified or an officer accepts the risk',
  letter: 'Holds approval until a clearance letter is verified',
  refuse: 'Refuses approval while it is reported',
}

export const CATEGORIES = { delinquent: 'In arrears', non_performing: 'Non-performing', written_off: 'Written off', restructured: 'Restructured' }

export const WAITING_FOR = { officer: 'Officer', verifier: 'Verification', applicant: 'Applicant', approver: 'Approver' }

export const REAPPROVAL_STATUS = {
  pending: { label: 'Waiting for approval', tone: 'warning' },
  awaiting_applicant: { label: 'Approved; waiting for the applicant', tone: 'warning' },
  approved: { label: 'Approved', tone: 'success' },
  rejected: { label: 'Rejected', tone: 'danger' },
  refused: { label: 'Refused by the applicant', tone: 'danger' },
  superseded: { label: 'Replaced: the figures changed again', tone: 'neutral' },
}

/** An amount to the ngwee, or a dash when there is none. */
export const exactMoney = (value) => (value === null || value === undefined || value === '' ? '—' : `K${Number(value).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`)

/** A calendar date ("2026-12-16") or a time, as a day. A date alone isn't shifted by the reader's time zone. */
export const dayLabel = (value) => {
  if (!value) return '—'
  const day = /^\d{4}-\d{2}-\d{2}$/.test(value) ? new Date(`${value}T12:00:00`) : new Date(value)
  return day.toLocaleDateString('en-ZM', { day: 'numeric', month: 'short', year: 'numeric' })
}

/** What the product usually charges, while no charges were agreed on the case: the split is then before charges. */
export const chargesToCome = (split) => (Number(split?.usualCharges) > 0 ? Number(split.usualCharges) : null)

/** Whether a case has anything of this to show. An ordinary loan without a reported account has not. */
export const hasObligations = (view) => Boolean(view && (view.purpose !== 'NORMAL_LOAN' || view.accounts.length || view.buyouts?.length || view.loans?.length))

/** The applicant's stages, in their words, without the ones that are only bookkeeping. */
export const customerStages = (stages) => stages.filter(({ stage }) => STAGES[stage]?.customer).map(({ stage, done }) => ({ stage, done, label: STAGES[stage].customer }))

/** How a loan's payment is put to the applicant. Money is only "paid" once it has been confirmed. */
export const customerPayment = (loan) =>
  ({ settled: 'Paid and closed', paid: 'Paid', started: 'Payment started, not confirmed yet', not_started: 'Not paid yet' })[loan.payment] || ''
