import dayjs from 'dayjs'
import { blankAccount, blankLoan, changePurpose, kindsOf, purposeErrors, purposeType } from '@/domain/loanPurposes'
import { removePurposeEntry } from '@/domain/documentSlots'
import { useLoanEstimate, useOwnLoans } from './useLoanPurposes'

/**
 * What the loan is for, on the wizard (src/domain/loanPurposes.js): the applicant's own loans with us,
 * the server's estimate of what it would all come to, the step checks for the loans it settles, and
 * the actions the Loan type step's LoanPurpose calls. Split out of pages/ApplyPage.jsx, which holds
 * the rest of the form.
 */
export function useApplyPurpose(flow, form, documents) {
  const { product, choosingProduct, selectedProductId, step } = flow
  const {
    loanData, setLoanData, activeData, setActiveData, setValidationErrors, setValidationError, setUploadStatuses, draftToken, flushRemoteDraft,
    purposeCatalog, chosenPurpose, settling,
  } = form
  const { handleDocumentInputChange } = documents

  // Loans this one settles: theirs with us, found by the server, and what it would all come to.
  const onLoanSteps = step === 'loan-type' || step === 'loan-terms' || step === 'overview'
  const ownLoans = useOwnLoans(draftToken, onLoanSteps && settling && kindsOf(purposeCatalog, purposeType(chosenPurpose)).includes('internal'), flushRemoteDraft)
  const estimate = useLoanEstimate({
    draftToken,
    wanted: settling && (step === 'loan-terms' || step === 'overview'),
    purpose: chosenPurpose,
    productId: selectedProductId,
    loanData,
  })
  const checkPurpose = () =>
    purposeErrors({
      catalog: purposeCatalog,
      purpose: chosenPurpose,
      productId: selectedProductId,
      productName: choosingProduct ? '“We’ll match you”' : product.name,
      documents: activeData.documents,
      ownLoans: ownLoans.status === 'ready' ? ownLoans.loans : null,
      today: dayjs().format('YYYY-MM-DD'),
    })
  const clearPurposeErrors = () => setValidationErrors((prev) => Object.fromEntries(Object.entries(prev).filter(([key]) => !/^(purpose|documents\.(buyout|npa))\b/.test(key))))
  const forgetPaperStatuses = () => setUploadStatuses((prev) => Object.fromEntries(Object.entries(prev).filter(([key]) => !/^(buyout|npa)\./.test(key))))
  const setPurpose = (change) => setLoanData((prev) => ({ ...prev, purpose: change(prev.purpose) }))
  const setPurposeDocuments = (change) => setActiveData((prev) => ({ ...prev, documents: change(prev.documents) }))
  const updatePurposeEntry = (list, index, field, value) => {
    setPurpose((current) => ({ ...current, [list]: current[list].map((entry, position) => (position === index ? { ...entry, [field]: value } : entry)) }))
    setValidationError(`purpose.${list}.${index}.${field}`, '')
  }
  // A loan or account taken off takes its files with it; the later ones move up one.
  const removePurposeEntryAt = (list, index) => {
    setPurpose((current) => ({ ...current, [list]: current[list].filter((_, position) => position !== index) }))
    setPurposeDocuments((documents) => removePurposeEntry(documents, list === 'loans' ? 'buyout' : 'npa', index))
    forgetPaperStatuses()
    clearPurposeErrors()
  }
  const purposeActions = {
    choose: (type) => {
      const next = changePurpose(purposeCatalog, chosenPurpose, activeData.documents, type)
      // A match was worked out on what they repay today, so it doesn't carry over.
      setLoanData((prev) => ({ ...prev, purpose: next.purpose, ...(next.purpose ? { matchType: null, acceptDocumentIssues: false } : {}) }))
      setPurposeDocuments(() => next.documents)
      forgetPaperStatuses()
      clearPurposeErrors()
    },
    toggleOwn: (loanId) => {
      const index = (chosenPurpose.loans || []).findIndex((loan) => loan.kind === 'internal' && loan.loanId === loanId)
      if (index >= 0) return removePurposeEntryAt('loans', index)
      setPurpose((current) => ({ ...current, loans: [...current.loans, { kind: 'internal', loanId }] }))
      setValidationError('purpose.loans', '')
    },
    addLoan: (kind) => {
      setPurpose((current) => ({ ...current, loans: [...current.loans, blankLoan(kind)] }))
      setValidationError('purpose.loans', '')
    },
    updateLoan: (index, field, value) => updatePurposeEntry('loans', index, field, value),
    removeLoan: (index) => removePurposeEntryAt('loans', index),
    addAccount: () => setPurpose((current) => ({ ...current, accounts: [...current.accounts, blankAccount()] })),
    updateAccount: (index, field, value) => updatePurposeEntry('accounts', index, field, value),
    removeAccount: (index) => removePurposeEntryAt('accounts', index),
    file: (slot, event) => handleDocumentInputChange(slot, event),
  }

  return { ownLoans, estimate, checkPurpose, purposeActions }
}
