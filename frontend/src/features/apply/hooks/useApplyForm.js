import { useEffect, useMemo, useRef, useState } from 'react'
import { fetchSession, extractApiError, matchLoanProducts } from '../api/applicationsApi'
import { readReferral } from '@/shared/lib/referral'
import { isAssistedFlagSet, clearAssistedFlag } from '@/shared/lib/assisted'
import { describeInterest, priceLoan } from '@/domain/loanProducts'
import { collateralRequirement } from '@/domain/collateral'
import { eligibilityFor } from '@/domain/eligibility'
import { fromVerdict, usePolicyVerdicts } from './usePolicyVerdicts'
import { useLoanPurposes } from './useLoanPurposes'
import { purposeIsOpen, settlesLoans } from '@/domain/loanPurposes'
import { crbApplies } from '@/domain/applicantRules'
import { useApplicationDraft } from './useApplicationDraft'
import { formatNrc } from '@/domain/nrc'
import { stepIndexOf } from '@/domain/applicationSteps'
import { isValidEmail, isValidNRC, isValidPhone } from '../validation'
import { useCustomerOptions } from './useCustomerOptions'
import { businessInitial, personalInitial, initialLoanState } from '../formDefaults'
import { newSubmissionKey } from '../lib/submissionKey'

/**
 * The answers, assisted mode, the draft, the loan terms and "we'll match you". Split out of
 * pages/ApplyPage.jsx with its statements unchanged.
 */
export function useApplyForm(flow) {
  const {
    location, applicantVerification, assistedConsentCode, crbSetting, products, product, choosingProduct, selectedProductId, selectedLoanType,
    currentStep, step, navigateToStep, setSelectedLoanType, setCurrentStep,
  } = flow

  const [personalData, setPersonalData] = useState(personalInitial)
  const [businessData, setBusinessData] = useState(businessInitial)
  const [loanData, setLoanData] = useState(initialLoanState)
  // The product applied for travels in loanData (drafted, synced and submitted with it),
  // so a resumed draft returns to its product. It always follows the URL's product.
  const loanDataWithProduct = useMemo(() => ({ ...loanData, productId: selectedProductId }), [loanData, selectedProductId])
  const [previewAttachment, setPreviewAttachment] = useState(null)
  const [showTerms, setShowTerms] = useState(false)
  const [showSuccess, setShowSuccess] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [submitError, setSubmitError] = useState(null)
  const [validationErrors, setValidationErrors] = useState({})
  const [submittedApplication, setSubmittedApplication] = useState(null)
  // First step, self-service only: staff may see this draft and help finish it.
  const [contactConsent, setContactConsent] = useState(false)
  const customerOptions = useCustomerOptions()
  const [allowCrb, setAllowCrb] = useState(false)
  // One key per application: a retried submit files it once (see api/_handlers/applications.js).
  const submissionKeyRef = useRef(newSubmissionKey())

  // Assisted: a signed-in agent or RM filling this in with a customer. Started from the
  // workspace ("New application"), which sets the flag; the session confirms the role.
  const [assistedBy, setAssistedBy] = useState(null)
  const [consentCode, setConsentCode] = useState('')
  const [consentCodeState, setConsentCodeState] = useState({ status: 'idle', message: '' })
  // With the customer code switched off (Settings), the agent confirms the customer agrees.
  const [agentConfirmed, setAgentConfirmed] = useState(false)
  const customerAgrees = !assistedBy || (assistedConsentCode ? consentCode.length >= 6 : agentConfirmed)
  useEffect(() => {
    if (!isAssistedFlagSet()) return
    fetchSession().then((user) => {
      if (user?.permissions?.includes('applications.assist')) setAssistedBy(user)
      else clearAssistedFlag()
    })
  }, [])

  const resumedDraft = location.state?.resumedDraft
  const hydratedResumedDraftRef = useRef(false)
  const errorSummaryRef = useRef(null)

  const {
    localDraftSummary,
    resumeLocalDraft,
    startFresh: startFreshDraft,
    hydrateFrom: hydrateResumedDraft,
    filingBranch: draftFilingBranch,
    clearDraft,
    resumeAutosave,
    invalidateDraftToken,
    ensureDocumentsUploaded,
    flushLocalDraft,
    flushRemoteDraft,
    canSyncRemotely,
    remoteSyncError,
    draftExists,
    syncConflictMessage,
    documentSyncError,
    draftToken,
    needsVerification,
    confirmContact,
    attachKycReference,
  } = useApplicationDraft({
    selectedLoanType,
    currentStep,
    personalData,
    businessData,
    loanData: loanDataWithProduct,
    setSelectedLoanType,
    setCurrentStep,
    setPersonalData,
    setBusinessData,
    setLoanData,
    contactConsent,
    setContactConsent,
    assisted: Boolean(assistedBy),
    referralCode: assistedBy ? null : readReferral(),
    // A staff machine keeps nothing of the customer's; the flag covers the moment
    // before the session has confirmed the agent.
    keepLocalCopy: !assistedBy && !isAssistedFlagSet(),
    // Agents start every customer's application afresh on their device.
    skipLocalCheck: Boolean(resumedDraft || isAssistedFlagSet()),
    // Confirm the email or phone with a code before anything is saved (Settings → Customer options).
    verifyFirst: Boolean(applicantVerification?.required) && !isAssistedFlagSet(),
  })

  useEffect(() => {
    if (resumedDraft && !hydratedResumedDraftRef.current) {
      hydratedResumedDraftRef.current = true
      hydrateResumedDraft(resumedDraft)
    }
  }, [resumedDraft, hydrateResumedDraft])



  // What they told the loan finder they earn (LoanProducts): it decides what they qualify
  // for, so it travels with the loan terms. A draft that already has figures keeps them.
  const startFigures = location.state?.eligibility
  useEffect(() => {
    if (!startFigures?.income || resumedDraft) return
    setLoanData((prev) => (prev.income ? prev : { ...prev, income: startFigures.income, commitments: startFigures.commitments || '' }))
  }, [startFigures, resumedDraft])

  // Each step starts at the top, including on browser Back/Forward.
  useEffect(() => {
    window.scrollTo({ top: 0, behavior: 'smooth' })
  }, [currentStep])

  // Limits and pricing come from the workspace's product settings (useProductCatalog); the
  // largest amount from what they earn (src/domain/eligibility.js), once they have said.
  const { minAmount, minTenure, maxTenure } = product
  // The policy's income bands (Policy rules) have the last word on whether this product is open to them.
  const verdicts = usePolicyVerdicts(product.matching ? null : product.loanType, { income: loanData.income, commitments: loanData.commitments })
  const eligibility = useMemo(() => {
    const own = eligibilityFor(product, { income: loanData.income, commitments: loanData.commitments })
    const verdict = verdicts?.[product.id]
    return own.status !== 'unknown' && verdict ? fromVerdict(verdict) : own
  }, [product, loanData.income, loanData.commitments, verdicts])
  // What the loan is for (src/domain/loanPurposes.js). One that settles other loans isn't limited by what they
  // repay today, since some of that stops: the server says what is affordable, and the product what is possible.
  const purposeCatalog = useLoanPurposes()
  const { purpose: chosenPurpose, ...plainLoanData } = loanData
  const purposeOpen = purposeIsOpen(purposeCatalog, chosenPurpose, selectedProductId)
  const settling = purposeOpen && settlesLoans(purposeCatalog, chosenPurpose)
  const maxAmount = !settling && eligibility.status === 'eligible' ? Math.max(minAmount, eligibility.maxAmount) : product.maxAmount
  const price = useMemo(() => priceLoan(loanData.amount, loanData.tenure, product), [loanData.amount, loanData.tenure, product])
  const totalRepayable = price.total
  const monthlyRepayment = price.monthly
  const interestLabel = `Interest (${describeInterest(product)})`

  // Keep the chosen amount and tenure inside the product's limits when they load or change.
  useEffect(() => {
    setLoanData((prev) => {
      const amount = Math.min(Math.max(prev.amount, minAmount), maxAmount)
      const tenure = Math.min(Math.max(prev.tenure, minTenure), maxTenure)
      return amount === prev.amount && tenure === prev.tenure ? prev : { ...prev, amount, tenure }
    })
  }, [minAmount, maxAmount, minTenure, maxTenure])

  const normalizeValue = (value, fieldType = 'default') => {
    if (fieldType === 'alpha') {
      return value.replace(/[^A-Za-z\s]/g, '')
    }

    if (fieldType === 'numeric') {
      return value.replace(/\D/g, '')
    }

    if (fieldType === 'nrc') {
      return formatNrc(value)
    }

    if (fieldType === 'phone') {
      return value.replace(/\D/g, '').slice(0, 9)
    }

    return value
  }

  const setValidationError = (key, message) => {
    setValidationErrors((prev) => {
      const next = { ...prev }
      if (message) {
        next[key] = message
      } else {
        delete next[key]
      }
      return next
    })
  }

  const updateSectionField = (section, field, value, fieldType = 'default') => {
    const normalizedValue = normalizeValue(value, fieldType)
    const setter = selectedLoanType === 'personal' ? setPersonalData : setBusinessData
    setter((prev) => ({
      ...prev,
      [section]: {
        ...prev[section],
        [field]: normalizedValue,
      },
    }))

    if (fieldType === 'nrc') {
      setValidationError(
        `${section}.${field}`,
        normalizedValue && !isValidNRC(normalizedValue) ? 'NRC must be 9 digits.' : ''
      )
    }

    if (fieldType === 'phone') {
      setValidationError(
        `${section}.${field}`,
        normalizedValue && !isValidPhone(normalizedValue)
          ? 'Enter 9 digits.'
          : ''
      )
    }

    if (fieldType === 'email') {
      setValidationError(
        `${section}.${field}`,
        normalizedValue && !isValidEmail(normalizedValue) ? 'Enter a valid email address, e.g. name@example.com.' : ''
      )
    }
  }

  const [uploadStatuses, setUploadStatuses] = useState({})

  const setUploadStatus = (field, status) => {
    setUploadStatuses((prev) => ({
      ...prev,
      [field]: status,
    }))
  }

  const getUploadStatus = (field) => uploadStatuses[field] || 'idle'

  // The form's answers and documents for the product's form.
  const activeData = selectedLoanType === 'personal' ? personalData : businessData
  const setActiveData = selectedLoanType === 'personal' ? setPersonalData : setBusinessData
  // No credit bureau check (so no consent or notice) for an applicant who gives a passport.
  const crb = { ...crbSetting, enabled: crbSetting.enabled && crbApplies(selectedLoanType, activeData) }
  // Asked for at the amount chosen: a product can require it only from a certain amount up.
  const collateralAsked = collateralRequirement(product, loanData.amount) !== 'none'
  const collateralRows = collateralAsked ? activeData.collateral?.items || [] : []

  // "We'll match you", on the Loan Terms step: the loan type's products the applicant
  // qualifies for, worked out by the server from their documents and answers
  // (src/domain/productEligibility.js). Asked again when the income they type (only when the
  // documents gave none) or their other repayments change.
  const matchType = choosingProduct ? product.loanType : loanData.matchType || null
  // A loan chosen on the Loan type step is checked against the documents too: if they rule it
  // out, the loans of its type they do qualify for are offered instead (WizardSteps, renderDocumentCheck).
  const checkType = matchType || product.loanType
  const checkIncome = matchType ? loanData.statedIncome : loanData.income
  const [match, setMatch] = useState({ status: 'idle' })
  const matchKey = checkType && step === 'loan-terms' && !settling ? JSON.stringify([checkType, draftToken || '', checkIncome || '', loanData.commitments || '']) : null
  useEffect(() => {
    if (!matchKey) return undefined
    let cancelled = false
    setMatch((prev) => ({ ...prev, status: prev.status === 'ready' ? 'refreshing' : 'loading' }))
    const timer = setTimeout(() => {
      matchLoanProducts(draftToken, { loanType: checkType, data: activeData, income: checkIncome, commitments: loanData.commitments })
        .then((result) => !cancelled && setMatch({ status: 'ready', ...result }))
        .catch((error) => !cancelled && setMatch({ status: 'error', message: extractApiError(error) }))
    }, 400)
    return () => {
      cancelled = true
      clearTimeout(timer)
    }
    // activeData is read as it is when the step is reached; the key covers what changes here.
  }, [matchKey])

  // The income the terms are worked out on: what the documents show, else what they typed.
  const matchedIncome = match.status === 'ready' || match.status === 'refreshing' ? match.income?.income ?? null : null
  useEffect(() => {
    if (!matchType || !matchedIncome) return
    setLoanData((prev) => (Number(prev.income) === matchedIncome ? prev : { ...prev, income: String(matchedIncome) }))
  }, [matchType, matchedIncome])

  // `acceptDocumentIssues`: chosen although a document issue rules it out ("Continue anyway"),
  // which the server allows for document issues only and files for the officer.
  const chooseMatchedProduct = (id, { acceptDocumentIssues = false } = {}) => {
    const chosen = products.find((entry) => entry.id === id)
    if (!chosen) return
    // Switching to a loan the documents qualify them for makes it a matched application.
    // The income they typed stays the stated one until the documents give theirs.
    setLoanData((prev) => ({ ...prev, matchType: matchType || product.loanType, acceptDocumentIssues, statedIncome: prev.statedIncome || prev.income || '' }))
    navigateToStep(chosen, stepIndexOf(chosen.form, 'loan-terms'), { replace: true })
  }

  // The Loan type step: a loan of this form, or the loan type's "we'll match you" application.
  // Choosing it here is the applicant's own choice, so any earlier match is forgotten.
  const chooseProduct = (id) => {
    const chosen = products.find((entry) => entry.id === id)
    if (!chosen || chosen.id === product.id) return
    setLoanData((prev) => ({ ...prev, matchType: null, acceptDocumentIssues: false }))
    navigateToStep(chosen, stepIndexOf(chosen.form, 'loan-type'), { replace: true })
  }

  return {
    personalData, setPersonalData, businessData, setBusinessData, loanData, setLoanData, loanDataWithProduct, previewAttachment, setPreviewAttachment,
    showTerms, setShowTerms, showSuccess, setShowSuccess, submitting, setSubmitting, submitError, setSubmitError, validationErrors,
    setValidationErrors, submittedApplication, setSubmittedApplication, customerOptions, allowCrb, setAllowCrb, submissionKeyRef, assistedBy,
    consentCode, setConsentCode, consentCodeState, setConsentCodeState, agentConfirmed, setAgentConfirmed, customerAgrees, errorSummaryRef,
    localDraftSummary, resumeLocalDraft, startFreshDraft, draftFilingBranch, clearDraft, resumeAutosave, invalidateDraftToken,
    ensureDocumentsUploaded, flushLocalDraft, flushRemoteDraft, canSyncRemotely, remoteSyncError, draftExists, syncConflictMessage, documentSyncError,
    draftToken, needsVerification, confirmContact, attachKycReference, minAmount, minTenure, maxTenure, eligibility, maxAmount, price, totalRepayable,
    monthlyRepayment, interestLabel, normalizeValue, setValidationError, updateSectionField, setUploadStatuses, setUploadStatus, getUploadStatus,
    activeData, setActiveData, crb, collateralAsked, collateralRows, matchType, match, chooseMatchedProduct, chooseProduct,
    purposeCatalog, chosenPurpose, plainLoanData, purposeOpen, settling,
  }
}
