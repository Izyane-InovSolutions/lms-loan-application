import React, {
  Suspense,
  lazy,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react'
import { useLocation, useNavigate, useParams } from 'react-router-dom'
import {
  ArrowLeft,
  ArrowRight,
  Loader2,
  LogOut,
  Send,
} from 'lucide-react'
import TermsModal from '../components/TermsModal'
import SuccessModal from '../components/SuccessModal'
// The face-detection model is large; it loads only when someone opens the camera.
const FaceCaptureCamera = lazy(() => import('../components/FaceCaptureCamera').then((module) => ({ default: module.FaceCaptureCamera })))
import dayjs from 'dayjs'
import footerLogo from '../assets/izyane-black.svg'
import { submitApplication, fetchSession, requestConsentCode, extractApiError, matchLoanProducts, fetchPrefill } from '../services/applicationsApi'
import { extractFiles } from '../utils/fileTree'
import { readReferral } from '../lib/referral'
import { isAssistedFlagSet, clearAssistedFlag } from '../lib/assisted'
import { useProductCatalog } from '../hooks/useProducts'
import { describeInterest, getProduct, matchingProduct, priceLoan } from '../config/loanProducts'
import { asksForCollateral, collateralErrors, collateralRequirement, MAX_COLLATERAL_ITEMS } from '../config/collateral'
import { affordabilityError, eligibilityFor } from '../config/eligibility'
import { fromVerdict, usePolicyVerdicts } from '../hooks/usePolicyVerdicts'
import { useLoanEstimate, useLoanPurposes, useOwnLoans } from '../hooks/useLoanPurposes'
import { amountOf, blankAccount, blankLoan, changePurpose, estimateProblem, kindsOf, purposeBody, purposeErrors, purposeIsOpen, purposeType, settlesLoans } from '../config/loanPurposes'
import { MAX_GUARANTORS, guarantorErrors } from '../config/guarantors'
import { EMPLOYMENT_OPTIONS, businessPeople, crbApplies, employerField, isValidPassportNumber, isZambian, positionsFor, presentDocuments } from '../config/applicantRules'
import { useApplicationDraft } from '../hooks/useApplicationDraft'
import { useDocumentAnalysis } from '../hooks/useDocumentAnalysis'
import {
  prescreenApplication,
  isAiUnavailable,
  aiFailureReason,
  aiFailureMessage,
  isRetryableAiFailure,
} from '../services/aiApi'
import { describeRequestError } from '../lib/requestError'
import { documentNotes, findFormMismatches } from '../utils/documentChecks'
import { formatNrc } from '../utils/nrc'
import { acceptsPhotos, collateralProofs, nextCollateralSlot, readDocument, removeCollateralProof, removePurposeEntry, writeDocument } from '../utils/documentSlots'

import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { StepProgress } from '@/components/application/StepProgress'
import { ErrorSummary } from '@/components/application/ErrorSummary'
import { DocumentPreviewDialog } from '@/components/application/DocumentPreviewDialog'
import {
  STEP_TITLES,
  applyPath,
  isLoanType,
  isProductSlug,
  isValidStepSlug,
  stepIndex,
  stepIndexOf,
  stepSlug,
} from '@/config/applicationSteps'
import { WizardStep } from './apply/WizardSteps'
import { DraftContactConsent } from '@/components/application/DraftContactConsent'
import { ConfirmItsYou, VerifyContactDialog } from '@/components/application/VerifyContactDialog'
import { UppercaseFields } from '@/components/form/UppercaseFields'
import { isVerificationRequired } from '@/services/draftApi'
import { fillEmptySections, fillForm } from '@/config/kyc'
import { AgentCustomerLookup } from '@/components/application/AgentCustomerLookup'
import { useCustomerOptions } from '@/hooks/useCustomerOptions'
import { CRB_ENABLED, businessInitial, personalInitial } from './apply/formDefaults'

/**
 * The device's position, which every submission records: { point } or { error } saying,
 * in words the applicant can act on, why it couldn't be had.
 */
const currentPosition = () =>
  new Promise((resolve) => {
    if (!navigator.geolocation) return resolve({ error: 'This browser can’t share a location. Open the application in another browser, such as Chrome, to submit.' })
    navigator.geolocation.getCurrentPosition(
      (position) => resolve({ point: { latitude: position.coords.latitude, longitude: position.coords.longitude, accuracy: position.coords.accuracy } }),
      (failure) =>
        resolve({
          error:
            failure.code === 1
              ? 'We need your location to submit. Allow location for this site (in your browser’s address bar or settings), then press Submit again.'
              : 'We couldn’t get your location. Turn on location (GPS) on your device, then press Submit again.',
        }),
      { enableHighAccuracy: true, timeout: 15000, maximumAge: 60000 }
    )
  })

const newSubmissionKey = () =>
  typeof crypto !== 'undefined' && crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(36).slice(2)}`

const initialLoanState = {
  amount: 4000,
  tenure: 6,
}

function DashboardPage() {
  const location = useLocation()
  // A loan picked on the landing page: the Loan type step shows it to confirm, with the
  // others a click away. Kept from the first visit, since moving between steps drops router state.
  const [confirmChosenProduct, setConfirmChosenProduct] = useState(() => Boolean(location.state?.productChosen))
  const navigate = useNavigate()
  const { type: typeParam, step: stepParam } = useParams()

  // The URL owns which loan product and which step we are on. Everything else stays
  // component state, so a refresh or a Back press lands on the right screen while
  // the draft layer restores the answers. The product's form (personal or business)
  // decides the steps, the questions and the checks; the product its name, pricing,
  // documents and collateral.
  const { products: offered, loanTypes, collateralCatalog, creditCheck, applicantVerification, kyc: kycLookups, branches, assistedConsentCode, loaded: productsLoaded } = useProductCatalog()
  // The branch the applicant says is nearest: optional, and only offered where branches are set up.
  const [branchId, setBranchId] = useState('')
  // The credit bureau check: the workspace's answer once loaded, else the build's setting.
  const crbSetting = { enabled: creditCheck ? creditCheck.bureau : CRB_ENABLED, askConsent: creditCheck ? creditCheck.askConsent : true }
  // The products on offer, and each loan type's "we'll match you" application (match-<type>, loanProducts.js).
  const products = useMemo(() => [...offered, ...loanTypes.map((type) => matchingProduct(type, offered)).filter(Boolean)], [offered, loanTypes])
  const routeProduct = products.find((entry) => entry.id === typeParam)
  const fallbackForm = typeParam === 'business' || location.state?.type === 'business' ? 'business' : 'personal'
  const product =
    routeProduct ||
    products.find((entry) => entry.id === fallbackForm) ||
    products.find((entry) => entry.form === fallbackForm) ||
    products[0] ||
    getProduct(fallbackForm)
  // An added product is only known once the workspace's products have loaded; until
  // then its URL is left alone rather than "corrected" to a built-in product.
  const awaitingProduct = !routeProduct && !productsLoaded && isProductSlug(typeParam) && !isLoanType(typeParam)
  // "We'll match you": before a product is chosen the application is the loan type's matching one;
  // once chosen it is that product's, still remembering it was matched (loanData.matchType).
  const choosingProduct = Boolean(product.matching)
  const selectedProductId = product.id
  const selectedLoanType = product.form
  // Collateral is pledged on the loan terms step, so its name says so when the product asks for it.
  const stepTitles = STEP_TITLES[selectedLoanType].map((title) =>
    title === 'Loan Terms' && asksForCollateral(product) ? 'Loan & Collateral' : title
  )
  const currentStep = stepIndex(selectedLoanType, stepParam)
  // The step by name ('loan-type', 'documents', 'loan-terms', …), so nothing depends on its position.
  const step = stepSlug(selectedLoanType, currentStep)
  const stepAt = useCallback((slug) => stepIndexOf(selectedLoanType, slug), [selectedLoanType])
  // The first two steps are the applicant's own details (personal or business form).
  const onApplicantStep = step === 'personal-information' || step === 'business-information'
  const onDetailsStep = step === 'residence-employment' || step === 'directors-applicant'

  // Mirrors of the derived values, updated eagerly by the setters below so that
  // two setter calls in the same tick (draft hydration sets product *and* step)
  // compose instead of the second one reading a stale product.
  const productRef = useRef(product)
  const stepRef = useRef(currentStep)
  productRef.current = product
  stepRef.current = currentStep
  const productsRef = useRef(products)
  productsRef.current = products

  const navigateToStep = useCallback(
    (target, index, { replace = false } = {}) => {
      navigate(applyPath(target.id, index, target.form), { replace })
    },
    [navigate]
  )

  /**
   * Passed to useApplicationDraft: resuming a draft should not push history. A draft
   * names its form and (since products) its product, in loanData.productId; a product
   * since switched off or changed to the other form falls back to the form's built-in one.
   */
  const setSelectedLoanType = useCallback(
    (type, productId) => {
      const form = isLoanType(type) ? type : 'personal'
      const known = productsRef.current
      const next = known.find((entry) => entry.id === productId && entry.form === form) || known.find((entry) => entry.id === form) || getProduct(form)
      productRef.current = next
      navigateToStep(next, stepRef.current, { replace: true })
    },
    [navigateToStep]
  )

  const setCurrentStep = useCallback(
    (index) => {
      stepRef.current = index
      navigateToStep(productRef.current, index, { replace: true })
    },
    [navigateToStep]
  )

  // Normalise bare or unknown URLs (/apply, /apply/personal, a switched-off product, a
  // bad slug) onto the canonical path, carrying router state through so a resumed draft survives.
  useEffect(() => {
    if (awaitingProduct) return
    if (typeParam !== selectedProductId || !isValidStepSlug(selectedLoanType, stepParam)) {
      navigate(applyPath(selectedProductId, isValidStepSlug(selectedLoanType, stepParam) ? currentStep : 0, selectedLoanType), { replace: true, state: location.state })
    }
  }, [awaitingProduct, typeParam, stepParam, selectedProductId, selectedLoanType, currentStep, navigate, location.state])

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
  // largest amount from what they earn (src/config/eligibility.js), once they have said.
  const { minAmount, minTenure, maxTenure } = product
  // The policy's income bands (Policy rules) have the last word on whether this product is open to them.
  const verdicts = usePolicyVerdicts(product.matching ? null : product.loanType, { income: loanData.income, commitments: loanData.commitments })
  const eligibility = useMemo(() => {
    const own = eligibilityFor(product, { income: loanData.income, commitments: loanData.commitments })
    const verdict = verdicts?.[product.id]
    return own.status !== 'unknown' && verdict ? fromVerdict(verdict) : own
  }, [product, loanData.income, loanData.commitments, verdicts])
  // What the loan is for (src/config/loanPurposes.js). One that settles other loans isn't limited by what they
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

  const isValidNRC = (value) => /^[0-9]{6}\/[0-9]{2}\/[0-9]{1,2}$/.test(value)
  const isValidPhone = (value) => /^\d{9}$/.test(value)
  // Any domain with a letters-only ending: .com, .net, .org, .co.zm, .gov.zm and so on.
  const isValidEmail = (value) => /^[^\s@]+@(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}$/.test(value)
  const isValidBirthDate = (value) => {
    if (!value) return false
    const selectedDate = dayjs(value)
    if (!selectedDate.isValid()) return false
    const age = dayjs().diff(selectedDate, 'year')
    return age >= 18 && age <= 65
  }

  // Capped below Vercel's 4.5 MB request-body limit for serverless functions: a larger
  // file is rejected by the platform before /api/draft/documents runs, so the applicant
  // would get an opaque 413 instead of this message.
  const PDF_MAX_FILE_SIZE = 4 * 1024 * 1024
  const PHOTO_MAX_FILE_SIZE = 3 * 1024 * 1024
  const isPdfFile = (file) => file.type === 'application/pdf' || file.name.toLowerCase().endsWith('.pdf')
  const isImageFile = (file) => file.type.startsWith('image/') || /\.(jpe?g|png)$/i.test(file.name)

  const validatePdfFile = (file) => {
    if (!file) return ''
    if (!isPdfFile(file)) return 'Not a valid format. PDF only.'
    if (file.size > PDF_MAX_FILE_SIZE) return 'File must be 4 MB or smaller.'
    return ''
  }

  const validatePassportFile = (file) => {
    if (!file) return ''
    if (!isPdfFile(file) && !isImageFile(file)) return 'Not a valid format. PDF or image only.'
    if (file.size > PHOTO_MAX_FILE_SIZE) return 'File must be 3 MB or smaller.'
    return ''
  }

  // The workspace's own rules for clearance letters (Settings → Loan purposes); the server checks them again.
  const validateLetterFile = (file) => {
    const rules = purposeCatalog.clearanceLetters
    const problem = validatePassportFile(file)
    if (problem || !rules) return problem
    if (file.type && !rules.fileTypes.includes(file.type)) return 'We don’t accept clearance letters in this format.'
    if (file.size > rules.maximumFileKb * 1024) return `The letter must be ${rules.maximumFileKb} KB or smaller.`
    return ''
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

  // "We'll match you", on the Loan Terms step: the loan type's products the applicant
  // qualifies for, worked out by the server from their documents and answers
  // (src/config/productEligibility.js). Asked again when the income they type (only when the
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

  // A matched product may need documents the matching application didn't ask for.
  const missingDocuments =
    matchType && !choosingProduct ? presentDocuments(product, activeData).filter((document) => !document.skipped && document.required && !readDocument(activeData.documents, document.slot)) : []

  // What each built-in document should agree with on the form (the server checks the same
  // pairs, api/_lib/prescreen/facts.js expectedFor). A product's own documents and
  // collateral proofs are only checked for being what was asked for.
  const expectedForSlot = (slot) => {
    if (selectedLoanType === 'personal') {
      const { firstName, middleName, surname, nrc, passportNumber } = personalData.personalInfo
      const applicant = { name: [firstName, middleName, surname].filter(Boolean).join(' '), nrc }
      if (slot === 'payslips' || slot === 'nrcCopy') return applicant
      if (slot === 'passportCopy') return { name: applicant.name, passport: passportNumber }
      if (slot === 'bankStatements' || slot === 'tpin') return { name: applicant.name }
      return {}
    }
    const company = { companyName: businessData.businessInfo.companyName, holderIsCompany: true }
    // ZRA documents also print the company's TPIN, checked against the one entered.
    if (slot === 'taxClearance' || slot === 'latestTaxComplianceReturn') return { ...company, tpin: businessData.businessInfo.tpin }
    if (['pacraCertificate', 'form2', 'bankStatements', 'boardResolution'].includes(slot)) return company
    return {}
  }

  // Every upload slot the AI checks, with what its document should agree with on the
  // form. `slot` is the label staff see in the prescreen; fieldKey is the slot itself,
  // which the upload fields use for status and the server matches the analysis by.
  const analysisSlots = (() => {
    const docs = activeData.documents
    const productSlots = presentDocuments(product, activeData).filter((document) => !document.skipped).map((document) => ({
      fieldKey: document.slot,
      docType: document.docType,
      slot: document.label,
      required: document.required,
      file: readDocument(docs, document.slot),
      expected: expectedForSlot(document.slot),
      // A product's own document is checked against what the product says it is.
      ...(document.docType === 'custom' ? { productId: selectedProductId } : {}),
    }))
    // Every proof file of every pledged item, each checked on its own.
    const collateralSlots = collateralRows.flatMap((_, index) =>
      collateralProofs(docs, index).map(({ slot, file }, position) => ({
        fieldKey: slot,
        docType: 'collateral',
        slot: `Collateral ${index + 1} proof ${position + 1}`,
        required: false,
        file,
        expected: {},
      }))
    )
    if (selectedLoanType === 'personal') return [...productSlots, ...collateralSlots]

    const directors = businessData.directorInfo.directors || []
    return [
      ...productSlots,
      ...collateralSlots,
      ...(docs.directorUploads || []).flatMap((upload, index) => [
        {
          fieldKey: `director.${index}.nrc`,
          docType: 'directorNrc',
          slot: `Director ${index + 1} NRC`,
          required: true,
          file: upload.nrc,
          expected: { name: directors[index]?.name, nrc: directors[index]?.nrc },
        },
        {
          fieldKey: `director.${index}.passportPhoto`,
          docType: 'directorPassportPhoto',
          slot: `Director ${index + 1} passport photo`,
          required: true,
          file: upload.passportPhoto,
          expected: {},
        },
      ]),
    ]
  })()

  const {
    analyses: documentAnalyses,
    paused: aiChecksPaused,
    retry: retryDocumentChecks,
  } = useDocumentAnalysis({ token: draftToken, slots: analysisSlots, onInvalidToken: invalidateDraftToken })

  // What the documents show the applicant earns (the AI's reading of their payslip, or a
  // business's bank statements), to set beside the figure they type on Loan Terms.
  const incomeSlot = selectedLoanType === 'personal' ? 'payslips' : 'bankStatements'
  const documentIncome = (() => {
    const entry = documentAnalyses[incomeSlot]
    const read = entry?.analysis?.extracted?.[selectedLoanType === 'personal' ? 'netPay' : 'averageMonthlyCredits']
    const amount = Number(String(read ?? '').replace(/[^0-9.]/g, ''))
    return amount > 0 ? amount : null
  })()

  /*
   * Whether that figure can be used as what they earn, and if not why: the document must be
   * the one asked for, clearly legible, not expired or outdated, and carry the applicant's
   * own name (and NRC). The same checks the upload field's notes show.
   */
  const documentIncomeProblem = (() => {
    const analysis = documentAnalyses[incomeSlot]?.status === 'done' ? documentAnalyses[incomeSlot].analysis : null
    if (!analysis || !documentIncome) return 'unread'
    if (analysis.matchesExpectedType === false || analysis.issues?.some((issue) => issue.code === 'wrong_document')) return 'It doesn’t look like the document asked for.'
    if ((analysis.legibility && analysis.legibility !== 'clear') || analysis.issues?.some((issue) => issue.code === 'illegible')) return 'It isn’t clear enough to read with confidence.'
    if (analysis.issues?.some((issue) => issue.code === 'expired' || issue.code === 'outdated')) return 'It isn’t recent enough.'
    const mismatches = findFormMismatches(analysis, expectedForSlot(incomeSlot))
    return mismatches.length ? mismatches.join(' ') : null
  })()
  const documentIncomeValid = documentIncomeProblem === null

  // A valid document's figure is what they earn, unless they choose to enter another
  // ("Enter a different figure"); the officer then sees both side by side.
  const [incomeManual, setIncomeManual] = useState(false)
  useEffect(() => {
    if (step !== 'loan-terms' || matchType || !documentIncomeValid || incomeManual) return
    const figure = String(Math.floor(documentIncome))
    setLoanData((prev) => (prev.income === figure ? prev : { ...prev, income: figure }))
  }, [step, matchType, documentIncomeValid, documentIncome, incomeManual])

  /** What FileUploadField shows for a slot, with form mismatches computed against current answers. */
  const analysisFor = (fieldKey) => {
    const entry = documentAnalyses[fieldKey]
    if (!entry) return undefined
    const slot = analysisSlots.find((candidate) => candidate.fieldKey === fieldKey)
    return {
      status: entry.status,
      notes: documentNotes(entry.analysis, slot?.expected),
      message: entry.status === 'error' ? aiFailureMessage(entry.reason) : undefined,
      onRetry: entry.status === 'error' && isRetryableAiFailure(entry.reason) ? retryDocumentChecks : undefined,
    }
  }

  /**
   * Adds the files chosen for collateral item `index` as its next proofs (PDFs or photos,
   * as many as are needed): each in its own slot, checked on its own. One that isn't a PDF
   * or photo, or is too large, is left out and said so.
   */
  const addCollateralProofs = (index, event) => {
    const files = [...(event.target.files || [])]
    event.target.value = ''
    if (!files.length) return
    const problems = []
    const accepted = files.filter((file) => {
      const problem = validatePassportFile(file)
      if (problem) problems.push(`${file.name}: ${problem}`)
      return !problem
    })
    // Numbered on from the item's last slot, so files already there keep theirs.
    const first = Number(nextCollateralSlot(activeData.documents, index).split('.').pop())
    const placed = accepted.map((file, offset) => ({ slot: `collateral.${index}.${first + offset}`, file }))
    setActiveData((prev) => ({ ...prev, documents: placed.reduce((documents, { slot, file }) => writeDocument(documents, slot, file), prev.documents) }))
    placed.forEach(({ slot }) => setUploadStatus(slot, 'success'))
    setValidationError(`documents.collateral.${index}`, problems.join(' '))
  }

  /** Takes one proof file off: its slot is left empty, so the others keep theirs. */
  const removeCollateralProofFile = (slot) => {
    setActiveData((prev) => ({ ...prev, documents: writeDocument(prev.documents, slot, null) }))
    setUploadStatus(slot, 'idle')
  }

  const handleDocumentInputChange = (field, event) => {
    const file = event.target.files?.[0] ?? null
    if (!file) {
      setUploadStatus(field, 'idle')
      updateDocumentField(field, null)
      return
    }

    setUploadStatus(field, 'loading')
    updateDocumentField(field, file, event.target)
  }

  // Actual device presence (not just API support) — the passport photo field is
  // camera-only when a camera exists, so this has to reflect real hardware, not
  // just whether getUserMedia is defined.
  const [hasCamera, setHasCamera] = useState(false)
  const [showCameraCapture, setShowCameraCapture] = useState(false)

  useEffect(() => {
    if (typeof navigator === 'undefined' || !navigator.mediaDevices?.enumerateDevices) return

    let cancelled = false
    const detect = () => {
      navigator.mediaDevices
        .enumerateDevices()
        .then((devices) => {
          if (!cancelled) setHasCamera(devices.some((device) => device.kind === 'videoinput'))
        })
        .catch(() => {})
    }

    detect()
    navigator.mediaDevices.addEventListener?.('devicechange', detect)
    return () => {
      cancelled = true
      navigator.mediaDevices.removeEventListener?.('devicechange', detect)
    }
  }, [])

  const handleCameraCapture = (dataUrl) => {
    setShowCameraCapture(false)
    const [meta, base64] = dataUrl.split(',')
    const mimeMatch = /data:(.*?);base64/.exec(meta)
    const mimeType = mimeMatch ? mimeMatch[1] : 'image/png'
    const binary = atob(base64)
    const bytes = new Uint8Array(binary.length)
    for (let i = 0; i < binary.length; i += 1) {
      bytes[i] = binary.charCodeAt(i)
    }
    const file = new File([bytes], `passport-photo-${Date.now()}.png`, { type: mimeType })
    handleDocumentInputChange('passportPhoto', { target: { files: [file], value: '' } })
  }

  const handleDirectorDocumentInputChange = (index, field, event) => {
    const file = event.target.files?.[0] ?? null
    const fieldKey = `director.${index}.${field}`
    if (!file) {
      setUploadStatus(fieldKey, 'idle')
      updateDirectorDocumentField(index, field, null)
      return
    }

    setUploadStatus(fieldKey, 'loading')
    updateDirectorDocumentField(index, field, file, event.target)
  }

  // `field` is the document's slot: payslips, custom.title-deed, collateral.0 (utils/documentSlots.js).
  const updateDocumentField = (field, file, inputElement = null) => {
    const errorKey = `documents.${field}`
    let validationMessage = ''

    if (file) {
      validationMessage = /^npa\.\d+\.letter$/.test(field) ? validateLetterFile(file) : acceptsPhotos(field) ? validatePassportFile(file) : validatePdfFile(file)
      if (validationMessage) {
        setValidationError(errorKey, validationMessage)
        setUploadStatus(field, 'error')
        if (inputElement) {
          inputElement.value = ''
        }
        return
      }
    }

    setValidationError(errorKey, '')
    setActiveData((prev) => ({ ...prev, documents: writeDocument(prev.documents, field, file) }))
    if (file) {
      setTimeout(() => {
        setUploadStatus(field, 'success')
      }, 600)
    } else {
      setUploadStatus(field, 'idle')
    }
  }

  // ---------------------------------------------------------------------------
  // Collateral (Loan terms step), when the product asks for it: the items pledged at
  // <form>Data.collateral.items, each with an optional proof at documents.collateral[i].
  // ---------------------------------------------------------------------------

  // Guarantors (Loan terms step), when the product asks for them: data.guarantors (guarantors.js).
  const addGuarantor = () =>
    setActiveData((prev) => {
      const people = prev.guarantors || []
      if (people.length >= MAX_GUARANTORS) return prev
      return { ...prev, guarantors: [...people, { name: '', nrc: '', phone: '', email: '', relationship: '', address: '' }] }
    })
  const updateGuarantor = (index, field, value) => {
    setActiveData((prev) => ({ ...prev, guarantors: (prev.guarantors || []).map((person, position) => (position === index ? { ...person, [field]: value } : person)) }))
    setValidationError(`guarantors.${index}.${field}`, '')
    setValidationError('guarantors', '')
  }
  const removeGuarantor = (index) => {
    setActiveData((prev) => ({ ...prev, guarantors: (prev.guarantors || []).filter((_, position) => position !== index) }))
    setValidationErrors((prev) => Object.fromEntries(Object.entries(prev).filter(([key]) => !key.startsWith('guarantors'))))
  }

  const addCollateralItem = () => {
    setActiveData((prev) => {
      const items = prev.collateral?.items || []
      if (items.length >= MAX_COLLATERAL_ITEMS) return prev
      return { ...prev, collateral: { ...(prev.collateral || {}), items: [...items, { code: '', description: '', value: '' }] } }
    })
  }

  const updateCollateralItem = (index, field, value) => {
    const next = field === 'value' ? value.replace(/[^0-9]/g, '') : value
    setActiveData((prev) => ({
      ...prev,
      collateral: {
        ...(prev.collateral || {}),
        items: (prev.collateral?.items || []).map((item, itemIndex) => (itemIndex === index ? { ...item, [field]: next } : item)),
      },
    }))
    setValidationError(`collateral.items.${index}.${field}`, '')
    setValidationError('collateral', '')
  }

  // Removes the item and its proof; later items (and their proofs, statuses and errors) move up one.
  const removeCollateralItem = (index) => {
    setActiveData((prev) => ({
      ...prev,
      collateral: { ...(prev.collateral || {}), items: (prev.collateral?.items || []).filter((_, itemIndex) => itemIndex !== index) },
      documents: removeCollateralProof(prev.documents, index),
    }))
    const shift = (record) => {
      const next = {}
      Object.entries(record).forEach(([key, value]) => {
        const match = /^(documents\.)?collateral(\.items)?\.(\d+)(.*)$/.exec(key)
        if (!match) {
          next[key] = value
          return
        }
        const position = Number(match[3])
        if (position === index) return
        next[`${match[1] || ''}collateral${match[2] || ''}.${position > index ? position - 1 : position}${match[4]}`] = value
      })
      return next
    }
    setUploadStatuses((prev) => shift(prev))
    setValidationErrors((prev) => shift(prev))
  }

  const updateDirectorDocumentField = (index, field, file, inputElement = null) => {
    const fieldKey = `director.${index}.${field}`
    const errorKey = `documents.directorUploads[${index}].${field}`
    let validationMessage = ''

    if (file) {
      validationMessage = field === 'passportPhoto' ? validatePassportFile(file) : validatePdfFile(file)
      if (validationMessage) {
        setValidationError(errorKey, validationMessage)
        setUploadStatus(fieldKey, 'error')
        if (inputElement) {
          inputElement.value = ''
        }
        return
      }
    }

    setValidationError(errorKey, '')
    if (file) {
      setBusinessData((prev) => ({
        ...prev,
        documents: {
          ...prev.documents,
          directorUploads: (prev.documents.directorUploads || []).map((upload, uploadIndex) =>
            uploadIndex === index ? { ...upload, [field]: file } : upload
          ),
        },
      }))
      setTimeout(() => {
        setUploadStatus(fieldKey, 'success')
      }, 600)
    } else {
      setUploadStatus(fieldKey, 'idle')
      setBusinessData((prev) => ({
        ...prev,
        documents: {
          ...prev.documents,
          directorUploads: (prev.documents.directorUploads || []).map((upload, uploadIndex) =>
            uploadIndex === index ? { ...upload, [field]: file } : upload
          ),
        },
      }))
    }
  }

  const addDirectorUpload = () => {
    setBusinessData((prev) => ({
      ...prev,
      documents: {
        ...prev.documents,
        directorUploads: (prev.documents.directorUploads || []).length < businessPeople(prev.businessInfo.businessType).max
          ? [...(prev.documents.directorUploads || []), { nrc: null, passportPhoto: null }]
          : prev.documents.directorUploads || [{ nrc: null, passportPhoto: null }],
      },
    }))
  }

  const removeDirectorUpload = (index) => {
    setBusinessData((prev) => ({
      ...prev,
      documents: {
        ...prev.documents,
        directorUploads: (prev.documents.directorUploads || []).filter((_, uploadIndex) => uploadIndex !== index),
      },
    }))
  }

  const updateDirectorField = (index, field, value, fieldType = 'default') => {
    const normalizedValue = normalizeValue(value, fieldType)
    setBusinessData((prev) => ({
      ...prev,
      directorInfo: {
        ...prev.directorInfo,
        directors: prev.directorInfo.directors.map((director, directorIndex) =>
          directorIndex === index
            ? { ...director, [field]: normalizedValue }
            : director
        ),
      },
    }))

    if (fieldType === 'phone') {
      setValidationError(
        `directorInfo.directors[${index}].${field}`,
        normalizedValue && !isValidPhone(normalizedValue)
          ? 'Enter 9 digits.'
          : ''
      )
    }
  }

  const addDirector = () => {
    setBusinessData((prev) => ({
      ...prev,
      directorInfo: {
        ...prev.directorInfo,
        directors: prev.directorInfo.directors.length < businessPeople(prev.businessInfo.businessType).max
          ? [...prev.directorInfo.directors, { name: '', phone: '', email: '', nrc: '' }]
          : prev.directorInfo.directors,
      },
    }))
  }

  const removeDirector = (index) => {
    setBusinessData((prev) => ({
      ...prev,
      directorInfo: {
        ...prev.directorInfo,
        directors: prev.directorInfo.directors.filter((_, directorIndex) => directorIndex !== index),
      },
    }))
  }

  const resetForm = () => {
    setCurrentStep(0)
    setLoanData(initialLoanState)
    setPersonalData(personalInitial)
    setBusinessData(businessInitial)
    setValidationErrors({})
    setUploadStatuses({})
    setSubmitError('')
    // A new application: autosave was paused when the last one was submitted.
    resumeAutosave()
  }

  const validateCurrentStep = () => {
    const errors = {}
    const recordError = (key, message) => {
      if (message) {
        errors[key] = message
      }
    }

    const requiredField = (value, key, message) => {
      if (!value?.toString().trim()) {
        recordError(key, message)
      }
    }

    // The documents the product asks for, in the slots they live in (utils/documentSlots.js).
    const validateProductDocuments = () => {
      // Only those that apply to the answers given (no payslips without a salary, applicantRules.js).
      presentDocuments(product, activeData).filter((document) => !document.skipped).forEach((document) => {
        const key = `documents.${document.slot}`
        const file = readDocument(activeData.documents, document.slot)
        if (document.required && !file) recordError(key, `${document.label} is required.`)
        if (file) recordError(key, acceptsPhotos(document.slot) ? validatePassportFile(file) : validatePdfFile(file))
      })
    }

    // What the loan is for: everything about the loans it settles on the step that asks for it, and a last look at the end.
    if (step === 'loan-type') Object.entries(checkPurpose()).forEach(([key, message]) => recordError(key, message))
    if (step === 'overview') {
      const [first] = Object.values(checkPurpose())
      if (first) recordError('purpose', `Go back to the Loan type step: ${first}`)
    }
    if (step === 'loan-terms' && !purposeOpen) recordError('purpose.type', checkPurpose()['purpose.type'])

    // Loan terms: what they earn must qualify them, with an instalment inside their budget.
    if (step === 'loan-terms' && settling) {
      if (!(amountOf(loanData.income) > 0)) recordError('loanData.income', 'Enter what you earn so we can check what you can afford.')
      else recordError('purpose.estimate', estimateProblem(estimate))
    } else if (step === 'loan-terms' && choosingProduct) {
      const noneFit = match.status === 'ready' && !match.products.some((result) => result.status === 'eligible')
      const canContinue = match.status === 'ready' && match.products.some((result) => result.canContinue)
      recordError(
        'loanData.product',
        noneFit ? (canContinue ? 'Replace the document listed below, or choose “Continue anyway” on a loan.' : 'None of our loans fit yet. Put right what’s listed below, then choose one.') : 'Choose one of the loans you qualify for.'
      )
    } else if (step === 'loan-terms') {
      const unaffordable = (eligibility.status === 'ineligible' && eligibility.reason) || affordabilityError(product, { income: loanData.income, commitments: loanData.commitments }, loanData.amount, loanData.tenure)
      if (unaffordable) recordError('loanData.income', unaffordable)
      if (missingDocuments.length) {
        recordError('documents.missing', `The ${product.name} also needs: ${missingDocuments.map((document) => document.label).join(', ')}. Add ${missingDocuments.length === 1 ? 'it' : 'them'} on the Documents step.`)
      }
    }

    // Loan terms: the guarantors the product asks for.
    if (step === 'loan-terms' && !choosingProduct) {
      Object.entries(guarantorErrors(product, activeData)).forEach(([key, message]) => recordError(key, message))
    }

    // Loan terms: the collateral the product asks for, and each proof attached.
    if (step === 'loan-terms' && collateralAsked) {
      Object.entries(collateralErrors(product, activeData, loanData.amount, collateralCatalog)).forEach(([key, message]) => recordError(key, message))
      collateralRows.forEach((_, index) => {
        collateralProofs(activeData.documents, index).forEach(({ file }) => recordError(`documents.collateral.${index}`, validatePassportFile(file)))
      })
    }

    if (selectedLoanType === 'personal') {
      if (onApplicantStep) {
        requiredField(personalData.personalInfo.firstName, 'personalInfo.firstName', 'First name is required.')
        requiredField(personalData.personalInfo.surname, 'personalInfo.surname', 'Surname is required.')
        requiredField(personalData.personalInfo.phone, 'personalInfo.phone', 'Phone is required.')
        requiredField(personalData.personalInfo.email, 'personalInfo.email', 'Email is required.')
        // Nationality decides the ID asked for: an NRC for Zambians, a passport number for anyone else.
        requiredField(personalData.employmentInfo.nationality, 'employmentInfo.nationality', 'Nationality is required.')
        if (isZambian(personalData.employmentInfo.nationality)) requiredField(personalData.personalInfo.nrc, 'personalInfo.nrc', 'NRC is required.')
        else if (!isValidPassportNumber(personalData.personalInfo.passportNumber)) recordError('personalInfo.passportNumber', 'Enter your passport number: 6 to 12 letters and numbers.')
        requiredField(personalData.personalInfo.gender, 'personalInfo.gender', 'Gender is required.')
        requiredField(personalData.personalInfo.maritalStatus, 'personalInfo.maritalStatus', 'Marital status is required.')
        requiredField(personalData.personalInfo.birthDate, 'personalInfo.birthDate', 'Birth date is required.')
        if (personalData.personalInfo.birthDate && !isValidBirthDate(personalData.personalInfo.birthDate)) {
          recordError('personalInfo.birthDate', 'Age must be between 18 and 65.')
        }
        if (personalData.personalInfo.phone && !isValidPhone(personalData.personalInfo.phone)) {
          recordError('personalInfo.phone', 'Enter 9 digits.')
        }
        if (personalData.personalInfo.email && !isValidEmail(personalData.personalInfo.email)) {
          recordError('personalInfo.email', 'Enter a valid email address, e.g. name@example.com.')
        }
        if (isZambian(personalData.employmentInfo.nationality) && personalData.personalInfo.nrc && !isValidNRC(personalData.personalInfo.nrc)) {
          recordError('personalInfo.nrc', 'NRC must be 6 digits, slash, 2 digits, slash, then 1–2 digits.')
        }
      }

      if (onDetailsStep) {
        requiredField(personalData.employmentInfo.residentialAddress, 'employmentInfo.residentialAddress', 'Residential address is required.')
        // Earlier drafts typed it freely; it is now one of the listed choices.
        if (!EMPLOYMENT_OPTIONS.some((option) => option.value === personalData.employmentInfo.occupation)) recordError('employmentInfo.occupation', 'Choose your occupation.')
        const employer = employerField(personalData.employmentInfo.occupation)
        if (employer) requiredField(personalData.employmentInfo.employerName, 'employmentInfo.employerName', `${employer.label} is required.`)
        requiredField(personalData.employmentInfo.principalObjectiveOfLoan, 'employmentInfo.principalObjectiveOfLoan', 'Principal objective of loan is required.')
        requiredField(personalData.employmentInfo.nextOfKinName, 'employmentInfo.nextOfKinName', 'Next of kin name is required.')
        requiredField(personalData.employmentInfo.nextOfKinPhone, 'employmentInfo.nextOfKinPhone', 'Next of kin phone is required.')
        requiredField(personalData.employmentInfo.nextOfKinEmail, 'employmentInfo.nextOfKinEmail', 'Next of kin email is required.')
        requiredField(personalData.employmentInfo.nextOfKinRelationship, 'employmentInfo.nextOfKinRelationship', 'Relationship is required.')
        if (personalData.employmentInfo.nextOfKinPhone && !isValidPhone(personalData.employmentInfo.nextOfKinPhone)) {
          recordError('employmentInfo.nextOfKinPhone', 'Enter 9 digits.')
        }
        if (personalData.employmentInfo.nextOfKinEmail && !isValidEmail(personalData.employmentInfo.nextOfKinEmail)) {
          recordError('employmentInfo.nextOfKinEmail', 'Enter a valid email address, e.g. name@example.com.')
        }
      }

      if (step === 'documents') validateProductDocuments()
    }

    if (selectedLoanType === 'business') {
      if (onApplicantStep) {
        requiredField(businessData.businessInfo.companyName, 'businessInfo.companyName', 'Company name is required.')
        if (!businessData.businessInfo.tpin?.trim()) recordError('businessInfo.tpin', 'The company TPIN is required.')
        else if (!/^\d{10}$/.test(businessData.businessInfo.tpin.trim())) recordError('businessInfo.tpin', 'A TPIN is 10 digits.')
        requiredField(businessData.businessInfo.businessType, 'businessInfo.businessType', 'Type of business is required.')
        requiredField(businessData.businessInfo.establishedDate, 'businessInfo.establishedDate', 'Established date is required.')
        requiredField(businessData.businessInfo.natureOfBusiness, 'businessInfo.natureOfBusiness', 'Nature of business is required.')
        requiredField(businessData.businessInfo.registeredOffice, 'businessInfo.registeredOffice', 'Registered office is required.')
        requiredField(businessData.businessInfo.purposeOfLoan, 'businessInfo.purposeOfLoan', 'Purpose of loan is required.')
      }

      if (onDetailsStep) {
        const directors = businessData.directorInfo.directors || []
        // Directors, partners or the owner, as the business type has them.
        const people = businessPeople(businessData.businessInfo.businessType)
        if (directors.length > people.max) recordError(`directorInfo.directors[${people.max}].name`, `A ${businessData.businessInfo.businessType.toLowerCase()} has one ${people.one.toLowerCase()}. Remove the others.`)
        directors.forEach((director, index) => {
          requiredField(director.name, `directorInfo.directors[${index}].name`, `${people.one} ${index + 1} name is required.`)
          requiredField(director.phone, `directorInfo.directors[${index}].phone`, `${people.one} ${index + 1} phone is required.`)
          requiredField(director.email, `directorInfo.directors[${index}].email`, `${people.one} ${index + 1} email is required.`)
          requiredField(director.nrc, `directorInfo.directors[${index}].nrc`, `${people.one} ${index + 1} NRC is required.`)
          if (director.phone && !isValidPhone(director.phone)) {
            recordError(`directorInfo.directors[${index}].phone`, 'Enter 9 digits.')
          }
          if (director.email && !isValidEmail(director.email)) {
            recordError(`directorInfo.directors[${index}].email`, 'Enter a valid email address, e.g. name@example.com.')
          }
          if (director.nrc && !isValidNRC(director.nrc)) {
            recordError(`directorInfo.directors[${index}].nrc`, 'NRC must be 6 digits, slash, 2 digits, slash, then 1–2 digits.')
          }
        })
        requiredField(businessData.directorInfo.applicantFirstName, 'directorInfo.applicantFirstName', 'Applicant first name is required.')
        requiredField(businessData.directorInfo.applicantLastName, 'directorInfo.applicantLastName', 'Applicant last name is required.')
        requiredField(businessData.directorInfo.applicantPhone, 'directorInfo.applicantPhone', 'Applicant phone is required.')
        requiredField(businessData.directorInfo.applicantEmail, 'directorInfo.applicantEmail', 'Applicant email is required.')
        if (isZambian(businessData.directorInfo.applicantNationality)) requiredField(businessData.directorInfo.applicantNrc, 'directorInfo.applicantNrc', 'Applicant NRC is required.')
        else if (!isValidPassportNumber(businessData.directorInfo.applicantPassportNumber)) recordError('directorInfo.applicantPassportNumber', 'Enter the applicant’s passport number: 6 to 12 letters and numbers.')
        requiredField(businessData.directorInfo.applicantGender, 'directorInfo.applicantGender', 'Applicant gender is required.')
        requiredField(businessData.directorInfo.applicantMaritalStatus, 'directorInfo.applicantMaritalStatus', 'Applicant marital status is required.')
        requiredField(businessData.directorInfo.applicantBirthDate, 'directorInfo.applicantBirthDate', 'Applicant birth date is required.')
        if (businessData.directorInfo.applicantBirthDate && !isValidBirthDate(businessData.directorInfo.applicantBirthDate)) {
          recordError('directorInfo.applicantBirthDate', 'Age must be between 18 and 65.')
        }
        requiredField(businessData.directorInfo.applicantAddress, 'directorInfo.applicantAddress', 'Applicant address is required.')
        // One of the positions the business's legal form has (free text from earlier drafts is asked again).
        if (!positionsFor(businessData.businessInfo.businessType).includes(businessData.directorInfo.applicantPosition)) recordError('directorInfo.applicantPosition', 'Choose the applicant’s position.')
        else if (businessData.directorInfo.applicantPosition === 'Other') requiredField(businessData.directorInfo.applicantPositionOther, 'directorInfo.applicantPositionOther', 'Say what the applicant’s position is.')
        requiredField(businessData.directorInfo.applicantNationality, 'directorInfo.applicantNationality', 'Applicant nationality is required.')
        if (businessData.directorInfo.applicantPhone && !isValidPhone(businessData.directorInfo.applicantPhone)) {
          recordError('directorInfo.applicantPhone', 'Enter 9 digits.')
        }
        if (businessData.directorInfo.applicantEmail && !isValidEmail(businessData.directorInfo.applicantEmail)) {
          recordError('directorInfo.applicantEmail', 'Enter a valid email address, e.g. name@example.com.')
        }
        if (isZambian(businessData.directorInfo.applicantNationality) && businessData.directorInfo.applicantNrc && !isValidNRC(businessData.directorInfo.applicantNrc)) {
          recordError('directorInfo.applicantNrc', 'NRC must be 6 digits, slash, 2 digits, slash, then 1–2 digits.')
        }
      }

      if (step === 'documents') {
        validateProductDocuments()

        const directorUploads = businessData.documents.directorUploads || []
        directorUploads.forEach((upload, index) => {
          requiredField(upload.nrc, `documents.directorUploads[${index}].nrc`, `Director ${index + 1} NRC is required.`)
          requiredField(upload.passportPhoto, `documents.directorUploads[${index}].passportPhoto`, `Director ${index + 1} passport photo is required.`)
          if (upload.nrc) {
            const validationMessage = validatePdfFile(upload.nrc)
            if (validationMessage) {
              recordError(`documents.directorUploads[${index}].nrc`, validationMessage)
            }
          }
          if (upload.passportPhoto) {
            const validationMessage = validatePassportFile(upload.passportPhoto)
            if (validationMessage) {
              recordError(`documents.directorUploads[${index}].passportPhoto`, validationMessage)
            }
          }
        })
      }
    }

    setValidationErrors(errors)
    return Object.keys(errors).length === 0
  }

  const handleLoanTypeChange = (type) => {
    setSelectedLoanType(type)
    setCurrentStep(0)
    setLoanData(initialLoanState)
  }

  /** Moves focus to the error summary so an invalid step never looks like a dead button. */
  const revealValidationErrors = () => {
    window.requestAnimationFrame(() => {
      errorSummaryRef.current?.focus()
      errorSummaryRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' })
    })
  }

  // "Confirm it's you" (VerifyContactDialog): open with what to do once confirmed.
  const [verifyDialog, setVerifyDialog] = useState(null)
  const contactDetails =
    selectedLoanType === 'personal'
      ? { email: personalData.personalInfo.email, phone: personalData.personalInfo.phone }
      : { email: businessData.directorInfo.applicantEmail, phone: businessData.directorInfo.applicantPhone }
  const onContactVerified = async (ticket) => {
    const token = await confirmContact(ticket)
    if (!token) throw new Error(syncConflictMessage() || 'We couldn’t save your application to our server. Check your connection and try again.')
    const after = verifyDialog?.after
    setVerifyDialog(null)
    after?.()
  }

  // Nothing is asked until the applicant confirms it's them; not for an agent's customer, nor
  // while the "resume or start fresh" choice for this device's copy is open.
  const confirmFirst = needsVerification && !assistedBy && !isAssistedFlagSet() && !localDraftSummary
  // The start screen (ConfirmItsYou): confirmed details go into the form first, then the
  // draft is saved with the ticket once the form holds them (the save reads the form).
  const [startTicket, setStartTicket] = useState(null)
  const [startError, setStartError] = useState('')
  // `fill`: the customer's record (Settings → Customer records), once they confirmed a code.
  const onStartVerified = ({ ticket, email, phone, channel, value, fill }) => {
    setStartError('')
    const confirmedPhone = channel === 'phone' ? value : phone
    const phoneValue = String(confirmedPhone || '').replace(/\D/g, '').slice(-9)
    const filled = (data) => (fill ? fillForm(data, fill.values, { idField: fill.idField, id: fill.id }) : data)
    if (selectedLoanType === 'personal') {
      setPersonalData((prev) => {
        const next = filled(prev)
        return { ...next, personalInfo: { ...next.personalInfo, email, ...(phoneValue ? { phone: phoneValue } : {}) } }
      })
    } else {
      setBusinessData((prev) => {
        const next = filled(prev)
        return { ...next, directorInfo: { ...next.directorInfo, applicantEmail: email, ...(phoneValue ? { applicantPhone: phoneValue } : {}) } }
      })
    }
    const fromRecord = Boolean(fill && Object.keys(fill.values || {}).length)
    if (fromRecord) setFilledFromRecord(true)
    // An NRC is a Zambian's: the form then asks for it, not a passport.
    if (fill?.idField === 'personalInfo.nrc') {
      setPersonalData((prev) => (prev.employmentInfo.nationality ? prev : { ...prev, employmentInfo: { ...prev.employmentInfo, nationality: 'Zambia' } }))
    }
    // What was confirmed at the start isn't asked again: shown on the form, locked.
    const form = selectedLoanType === 'personal' ? 'personal' : 'business'
    const confirmed = new Set()
    if (channel !== 'phone') confirmed.add(form === 'personal' ? 'personalInfo.email' : 'directorInfo.applicantEmail')
    if (channel === 'phone') confirmed.add(form === 'personal' ? 'personalInfo.phone' : 'directorInfo.applicantPhone')
    if (fromRecord && fill.idField) confirmed.add(fill.idField)
    setConfirmedFields(confirmed)
    setStartTicket({ ticket, email: email.toLowerCase() })
    // No record from the institution: offer their last loan, once the draft is saved as theirs.
    if (!fromRecord) setLookForLastLoan(true)
  }
  // Their last loan with us, offered once they've confirmed it's them (Settings → Credit
  // workflow → Applicant experience): the server answers only for the confirmed draft.
  const [lookForLastLoan, setLookForLastLoan] = useState(false)
  const [lastLoan, setLastLoan] = useState(null)
  useEffect(() => {
    if (!lookForLastLoan || !draftToken || !customerOptions.prefillFromLastLoan) return
    setLookForLastLoan(false)
    fetchPrefill(draftToken, selectedLoanType)
      .then((result) => {
        if (result?.formState) setLastLoan(result)
      })
      .catch(() => {})
  }, [lookForLastLoan, draftToken, customerOptions.prefillFromLastLoan, selectedLoanType])
  const fillFromLastLoan = () => {
    const source = selectedLoanType === 'personal' ? lastLoan.formState.personalData : lastLoan.formState.businessData
    const apply = (data) => fillEmptySections(data, source)
    if (selectedLoanType === 'personal') setPersonalData(apply)
    else setBusinessData(apply)
    setPrefilledFromPrevious(true)
    setLastLoan(null)
  }
  const [filledFromRecord, setFilledFromRecord] = useState(false)
  const [prefilledFromPrevious, setPrefilledFromPrevious] = useState(false)
  const [confirmedFields, setConfirmedFields] = useState(() => new Set())
  useEffect(() => {
    if (!startTicket || String(contactDetails.email || '').trim().toLowerCase() !== startTicket.email) return
    let live = true
    confirmContact(startTicket.ticket).then((token) => {
      if (!live) return
      if (!token) setStartError(syncConflictMessage() || 'We couldn’t start your application. Check your connection and try again.')
      setStartTicket(null)
    })
    return () => {
      live = false
    }
  }, [startTicket, contactDetails.email, confirmContact, syncConflictMessage])

  // Continue pressed while the server still works out what the loan settles: the form waits for the answer, then goes on.
  const [awaitingEstimate, setAwaitingEstimate] = useState(false)
  const estimating = step === 'loan-terms' && settling && amountOf(loanData.income) > 0 && !['ready', 'error'].includes(estimate.status)

  const handleNext = () => {
    if (estimating) {
      setAwaitingEstimate(true)
      return
    }
    if (!validateCurrentStep()) {
      revealValidationErrors()
      return
    }
    // Nothing is saved until the applicant confirms it's them.
    if (needsVerification && canSyncRemotely) {
      setVerifyDialog({ reason: 'start', after: () => navigateToStep(product, currentStep + 1) })
      return
    }

    if (currentStep < stepTitles.length - 1) {
      // Completing a step is a natural checkpoint: sync it now rather than waiting
      // out the debounce, so an abandoned application is still resumable up to the
      // last step the applicant finished. Fire-and-forget — never block navigation.
      flushRemoteDraft()
      // Pushed, not replaced, so browser Back returns to the previous step
      // rather than abandoning the application.
      navigateToStep(product, currentStep + 1)
    }
  }

  const goOn = useRef(handleNext)
  goOn.current = handleNext
  useEffect(() => {
    if (!awaitingEstimate || estimating) return
    setAwaitingEstimate(false)
    if (step === 'loan-terms') goOn.current()
  }, [awaitingEstimate, estimating, step])

  const handleBack = () => {
    if (currentStep > 0) {
      navigateToStep(product, currentStep - 1)
    } else {
      navigate('/')
    }
  }

  const goToStep = (index) => {
    navigateToStep(product, index)
  }

  const [exiting, setExiting] = useState(false)

  const handleSaveAndExit = async () => {
    setExiting(true)
    try {
      // Local first (always succeeds, instant), then push to the server so the
      // application can be picked up on another device. Awaiting the remote call is
      // the point: leaving used to cancel the pending sync, so nothing was stored.
      // Still on the start screen: nothing to keep.
      if (confirmFirst) {
        navigate('/')
        return
      }
      await flushLocalDraft()
      // Kept on this device only until they confirm it's them; confirming saves it to the server too.
      if (needsVerification && canSyncRemotely) {
        setVerifyDialog({ reason: 'start', after: () => navigate(assistedBy ? '/admin/pipeline' : '/') })
        return
      }
      const synced = await flushRemoteDraft()
      // Staying put on a failed sync is deliberate: the banner explains the draft
      // only exists on this device, so the applicant can retry rather than discover
      // on their phone that the application is unreachable.
      if (canSyncRemotely && !synced) return
      // An agent goes back to their pipeline, where the draft now waits in the Draft column.
      if (assistedBy) {
        clearAssistedFlag()
        navigate('/admin/pipeline')
        return
      }
      navigate('/')
    } finally {
      setExiting(false)
    }
  }

  // The server already holds an application for this email that this browser has no
  // token for; only the emailed code proves it is theirs. The answers here stay saved locally.
  const handleResumeExisting = async () => {
    await flushLocalDraft()
    navigate('/?resume=1')
  }

  const handleSubmitApplication = () => {
    if (!validateCurrentStep()) {
      revealValidationErrors()
      return
    }
    setShowTerms(true)
  }

  const isFinalStep = currentStep === stepTitles.length - 1

  // ---------------------------------------------------------------------------
  // AI prescreen
  // ---------------------------------------------------------------------------

  // Runs on reaching Overview (for the applicant guidance) and is reused at submit when
  // nothing has changed since. Only non-sensitive sections are sent; the server picks the
  // exact fields again rather than trusting this list.
  const buildPrescreenRequest = () => ({
    loanType: selectedLoanType,
    applicant: {
      ...(selectedLoanType === 'personal'
        ? { employmentInfo: personalData.employmentInfo }
        : {
            businessInfo: businessData.businessInfo,
            directorInfo: {
              applicantPosition: businessData.directorInfo.applicantPosition,
              applicantPositionOther: businessData.directorInfo.applicantPositionOther,
              directors: (businessData.directorInfo.directors || []).map(() => ({})),
            },
          }),
      // Pledged kinds and values; the server drops the descriptions before the model sees them.
      ...(collateralAsked ? { collateral: activeData.collateral } : {}),
    },
    // Without the loans it settles: other institutions' account numbers and contacts are nobody else's business.
    loan: { ...plainLoanData, monthlyInstalment: price.monthly, totalRepayable: price.total },
    documents: analysisSlots.map(({ fieldKey, docType, slot, required, file, expected }) => {
      const entry = documentAnalyses[fieldKey]
      const analysis = entry?.status === 'done' ? entry.analysis : null
      return {
        docType,
        slot,
        required,
        attached: Boolean(file),
        analysis,
        formMismatches: analysis ? findFormMismatches(analysis, expected) : [],
      }
    }),
  })

  const [prescreen, setPrescreen] = useState({ status: 'idle', result: null, reason: null })
  const prescreenRunRef = useRef({ key: null, promise: null })
  const aiUnavailableRef = useRef(false)
  // Bumped by "Try again" so the Overview effect re-runs for an unchanged application.
  const [prescreenNonce, setPrescreenNonce] = useState(0)

  /** Starts a prescreen for `request`. The promise resolves to the result or null, never rejects. */
  const runPrescreen = (request, key) => {
    setPrescreen({ status: 'loading', result: null, reason: null })
    const promise = prescreenApplication(draftToken, request)
      .then((result) => {
        if (prescreenRunRef.current.key === key) setPrescreen({ status: 'done', result, reason: null })
        return result
      })
      .catch((error) => {
        if (isAiUnavailable(error)) {
          aiUnavailableRef.current = true
          if (prescreenRunRef.current.key === key) setPrescreen({ status: 'idle', result: null, reason: null })
        } else {
          const reason = aiFailureReason(error)
          console.warn(`[ai] prescreen failed: ${describeRequestError(error)}`)
          if (reason === 'invalid_token') invalidateDraftToken()
          if (prescreenRunRef.current.key === key) setPrescreen({ status: 'error', result: null, reason, key })
        }
        prescreenRunRef.current = { key: null, promise: null }
        return null
      })
    prescreenRunRef.current = { key, promise }
    return promise
  }

  const retryPrescreen = () => {
    prescreenRunRef.current = { key: null, promise: null }
    if (aiChecksPaused) retryDocumentChecks()
    setPrescreen({ status: 'idle', result: null, reason: null })
    setPrescreenNonce((value) => value + 1)
  }

  // Waits for document checks still in flight, so the prescreen sees their findings.
  const documentChecksPending = Object.values(documentAnalyses).some((entry) => entry.status === 'analyzing')
  const prescreenKey =
    isFinalStep && draftToken && !documentChecksPending ? JSON.stringify(buildPrescreenRequest()) : null

  useEffect(() => {
    if (!prescreenKey || aiUnavailableRef.current || aiChecksPaused) return
    if (prescreenRunRef.current.key === prescreenKey) return
    // A failed run stays failed until "Try again" or a change to the application, so
    // a provider outage is reported once rather than re-requested on every render.
    if (prescreen.status === 'error' && prescreen.key === prescreenKey && prescreen.reason !== 'invalid_token') return
    runPrescreen(JSON.parse(prescreenKey), prescreenKey)
    // runPrescreen reads draftToken, which is already part of prescreenKey's inputs; it
    // is listed so a recovered token re-runs a prescreen that failed with a 401.
  }, [prescreenKey, draftToken, aiChecksPaused, prescreenNonce])

  // With checks paused, the prescreen would fail the same way; show the pause instead.
  const prescreenView =
    aiChecksPaused && prescreen.status !== 'done' && prescreen.status !== 'loading'
      ? { status: 'error', reason: aiChecksPaused.reason }
      : prescreen

  const handleFormSubmit = (event) => {
    event.preventDefault()
    if (isFinalStep) {
      handleSubmitApplication()
    } else {
      handleNext()
    }
  }

  const applicantEmail =
    selectedLoanType === 'personal' ? personalData.personalInfo.email : businessData.directorInfo.applicantEmail

  const sendConsentCode = async () => {
    setConsentCodeState({ status: 'sending', message: '' })
    try {
      await requestConsentCode(applicantEmail.trim(), assistedBy?.name)
      setConsentCodeState({ status: 'sent', message: `We emailed a code to ${applicantEmail.trim()}. Ask the customer to read it to you.` })
    } catch (error) {
      setConsentCodeState({ status: 'error', message: extractApiError(error) })
    }
  }

  /**
   * Files the application with this project's own API: the draft is saved and every file
   * confirmed in draft storage first, then one submit call that the server makes
   * idempotent with the submission key. The LMS hand-off happens server-side.
   */
  // `verified`: called again once the applicant confirmed (this render's needsVerification is stale then).
  const onAcceptTerms = async ({ verified = false } = {}) => {
    setShowTerms(false)
    if (!verified && needsVerification && canSyncRemotely) {
      setVerifyDialog({ reason: 'start', after: () => onAcceptTerms({ verified: true }) })
      return
    }
    setSubmitting(true)
    setSubmitError(null)
    try {
      // Asked first, so a refusal is explained before anything is uploaded.
      const position = await currentPosition()
      if (position.error) throw new Error(position.error)
      const location = position.point
      const token = await flushRemoteDraft()
      if (!token) {
        throw new Error(
          syncConflictMessage() || 'We couldn’t save your application to our server. Check your connection and try again.'
        )
      }
      await ensureDocumentsUploaded(token)

      const scope = selectedLoanType === 'personal' ? 'personal' : 'business'
      const asked = purposeBody(chosenPurpose)
      const result = await submitApplication(token, {
        submissionKey: submissionKeyRef.current,
        loanType: selectedLoanType,
        data: extractFiles(activeData, scope).sanitized,
        loanData: { ...plainLoanData, productId: selectedProductId },
        ...(asked ? { purpose: asked } : {}),
        referralCode: assistedBy ? null : readReferral(),
        consents: { dataProcessing: true, location: true, crb: crb.enabled && crb.askConsent && allowCrb, ...(assistedBy && !assistedConsentCode ? { agentConfirmed } : {}) },
        location,
        assisted: Boolean(assistedBy),
        consentCode: assistedBy && assistedConsentCode ? consentCode.trim() : undefined,
        // Staff with a branch file to their own branch (the server decides); no pick to send.
        // Staff filing it count, not who started the draft (as the server decides).
        branchId: !(assistedBy ? assistedBy.branchId : draftFilingBranch) && branches.some((branch) => branch.id === branchId) ? branchId : undefined,
      })

      // A server that doesn't know loan purposes files a new loan and says nothing of it; the applicant has to know.
      setSubmittedApplication(asked && result.purpose !== asked.type ? { ...result, purposeMissed: true } : result)
      setShowSuccess(true)
      submissionKeyRef.current = newSubmissionKey()
      clearDraft({ remote: false })
    } catch (error) {
      // They changed the email or phone they confirmed: confirm the new one, then submit.
      if (isVerificationRequired(error)) {
        setVerifyDialog({ reason: 'changed', after: () => onAcceptTerms({ verified: true }) })
        return
      }
      if (error?.response?.status === 401) invalidateDraftToken()
      setSubmitError(error?.response ? extractApiError(error) : error.message)
    } finally {
      setSubmitting(false)
    }
  }


  // An added product's own URL, before the workspace's products have loaded.
  if (awaitingProduct) {
    return (
      <div className="grid min-h-screen place-items-center bg-secondary/30">
        <Loader2 className="size-8 animate-spin text-primary" aria-label="Loading" />
      </div>
    )
  }

  return (
    <div className="flex min-h-screen flex-col bg-secondary/30">
      <VerifyContactDialog
        open={Boolean(verifyDialog)}
        email={contactDetails.email}
        phone={contactDetails.phone}
        sms={Boolean(applicantVerification?.sms)}
        reason={verifyDialog?.reason}
        onVerified={onContactVerified}
        onClose={() => setVerifyDialog(null)}
      />
      <main className="container flex-1 py-8">
        <div className="mx-auto max-w-6xl">
          {/* No site chrome on the wizard — a single deliberate exit lives here,
              and it flushes the draft before leaving so the label is accurate. */}
          <div className="flex flex-wrap items-center justify-between gap-3 print:hidden">
            <div className="flex flex-wrap items-center gap-3">
              <Badge variant="accent">{product.name}</Badge>
              <span className="text-sm text-muted-foreground">
                Step {currentStep + 1} of {stepTitles.length}
              </span>
            </div>
            <div className="flex items-center gap-3">
              {/* Who is filling this in, when an agent or RM is doing it for a customer. */}
              {assistedBy ? <AssistingAs user={assistedBy} /> : null}
              <Button type="button" variant="ghost" size="sm" onClick={handleSaveAndExit} disabled={exiting}>
                {exiting ? <Loader2 className="animate-spin" /> : <LogOut />}
                {exiting ? 'Saving…' : 'Save & exit'}
              </Button>
            </div>
          </div>

          <h1 className="mt-3 text-3xl font-bold tracking-tight text-foreground sm:text-4xl print:hidden">
            Apply for {product.name}
          </h1>
          <p className="mt-2 max-w-2xl text-muted-foreground print:hidden">
            {stepTitles[currentStep]} — fields marked with an asterisk are required. Your progress is saved as you go.
          </p>

          {remoteSyncError ? (
            <div
              role="alert"
              className="mt-6 rounded-lg border border-destructive/30 bg-destructive/5 p-4 text-sm font-medium text-destructive print:hidden"
            >
              {assistedBy
                ? `We couldn’t save this application to the server (${remoteSyncError}). Nothing is kept on this device, so keep this page open until it saves.`
                : `Your progress is saved on this device, but we couldn’t sync it to your account (${remoteSyncError}) — until it syncs, this application won’t be available if you resume on another device.`}
            </div>
          ) : null}

          {draftExists ? (
            <div
              role="alert"
              className="mt-6 flex flex-col gap-3 rounded-lg border border-destructive/30 bg-destructive/5 p-4 text-sm sm:flex-row sm:items-center sm:justify-between print:hidden"
            >
              <p className="font-medium text-destructive">
                {assistedBy
                  ? `An application is already in progress for ${applicantEmail.trim()}, so this one can’t be saved. Find it in the pipeline, or use a different email address.`
                  : `An application is already in progress for ${applicantEmail.trim()}. To carry on with it, resume it with a code we’ll email you — or use a different email address. Until then, your answers are saved on this device only.`}
              </p>
              {assistedBy ? null : (
                <Button type="button" variant="outline" size="sm" className="shrink-0" onClick={handleResumeExisting}>
                  Resume with a code
                </Button>
              )}
            </div>
          ) : null}

          {/* Deliberately milder than the draft-sync warning above: the application
              itself synced, so it stays resumable — the attachments just need
              re-uploading once the upload problem is resolved. */}
          {documentSyncError ? (
            <div
              role="alert"
              className="mt-6 rounded-lg border border-destructive/30 bg-destructive/5 p-4 text-sm font-medium text-destructive print:hidden"
            >
              Your application is saved, but some attached documents couldn’t be uploaded ({documentSyncError}). You can
              carry on — re-attach them before submitting, or they won’t be included.
            </div>
          ) : null}

          {assistedBy ? (
            <div className="mt-6 flex flex-col gap-2 rounded-lg border border-primary/25 bg-primary/5 p-4 text-sm sm:flex-row sm:items-center sm:justify-between print:hidden">
              <p className="text-foreground">
                You’re filling this in for a customer as <span className="font-semibold">{assistedBy.name}</span>. It will
                be credited to you. Use the customer’s own email address.
              </p>
              <button
                type="button"
                className="shrink-0 font-medium text-primary underline-offset-4 hover:underline"
                onClick={() => {
                  clearAssistedFlag()
                  navigate('/admin/applications')
                }}
              >
                Back to the workspace
              </button>
            </div>
          ) : null}

          {localDraftSummary ? (
            <div className="mt-6 flex flex-col gap-3 rounded-lg border border-primary/25 bg-accent/60 p-4 sm:flex-row sm:items-center sm:justify-between">
              <p className="text-sm text-accent-foreground">
                We found an application in progress ({products.find((entry) => entry.id === localDraftSummary.loanData?.productId)?.name || (localDraftSummary.loanType === 'personal' ? 'Personal loan' : 'Business loan')},
                step {localDraftSummary.currentStep + 1}, saved {new Date(localDraftSummary.savedAt).toLocaleString()}). Resume it, or start a new application?
              </p>
              <div className="flex shrink-0 gap-2">
                <Button type="button" variant="outline" size="sm" onClick={startFreshDraft}>
                  Start fresh
                </Button>
                <Button type="button" size="sm" onClick={resumeLocalDraft}>
                  Resume
                </Button>
              </div>
            </div>
          ) : null}

          {prefilledFromPrevious && currentStep < stepTitles.length - 1 ? (
            <div className="mt-6 rounded-lg border border-primary/25 bg-accent/60 p-4 text-sm text-accent-foreground print:hidden">
              Your application has been auto-filled from your existing application. Kindly edit where necessary and
              upload all the required fresh documents.
            </div>
          ) : null}

          {/* Before any question: confirm it's them (Settings → Credit workflow → Applicant experience). */}
          {confirmFirst ? (
            <ConfirmItsYou
              form={selectedLoanType}
              kyc={kycLookups}
              email={contactDetails.email}
              phone={contactDetails.phone}
              sms={Boolean(applicantVerification?.sms)}
              saving={Boolean(startTicket)}
              error={startError}
              onVerified={onStartVerified}
              onResume={handleResumeExisting}
            />
          ) : null}

          {confirmFirst ? null : (
          <>
          <div className="mt-6 rounded-lg border bg-card p-5 shadow-soft sm:p-6 print:hidden">
            <StepProgress steps={stepTitles} currentStep={currentStep} onStepSelect={goToStep} />
          </div>

          <form onSubmit={handleFormSubmit} noValidate className="relative mt-6">
            {submitting && (
              <div className="fixed inset-0 z-50 grid place-items-center bg-background/80 backdrop-blur-sm">
                <div className="inline-flex flex-col items-center gap-3 rounded-lg border bg-card p-8 shadow-lift">
                  <Loader2 className="size-8 animate-spin text-primary" aria-hidden="true" />
                  <p className="text-sm font-semibold" role="status">
                    Submitting application…
                  </p>
                </div>
              </div>
            )}

            <div className="grid gap-6">
              <ErrorSummary ref={errorSummaryRef} errors={validationErrors} />

              {onApplicantStep && !assistedBy && customerOptions.helpWithFinishing ? <DraftContactConsent /> : null}

              {/* An agent with a customer: fill the form from the institution's records (Settings → Customer records). */}
              {onApplicantStep && assistedBy && kycLookups ? (
                <AgentCustomerLookup
                  form={selectedLoanType}
                  kyc={kycLookups}
                  onFound={({ reference, fill }) => {
                    const apply = (data) => fillForm(data, fill.values, { idField: fill.idField, id: fill.id })
                    if (selectedLoanType === 'personal') setPersonalData(apply)
                    else setBusinessData(apply)
                    attachKycReference(reference)
                  }}
                />
              ) : null}

              {lastLoan && onApplicantStep ? (
                <div className="flex flex-col gap-3 rounded-lg border border-primary/25 bg-primary/5 p-4 text-sm sm:flex-row sm:items-center sm:justify-between print:hidden">
                  <p className="text-foreground">
                    We found your last application{lastLoan.from?.reference ? ` (${lastLoan.from.reference}${lastLoan.from.submittedAt ? `, ${new Date(lastLoan.from.submittedAt).toLocaleDateString()}` : ''})` : ''}. Fill this one in from it? You can change anything, and documents are uploaded afresh.
                  </p>
                  <div className="flex shrink-0 gap-2">
                    <Button type="button" variant="outline" size="sm" onClick={() => setLastLoan(null)}>
                      No thanks
                    </Button>
                    <Button type="button" size="sm" onClick={fillFromLastLoan}>
                      Fill from my last loan
                    </Button>
                  </div>
                </div>
              ) : null}

              {filledFromRecord && onApplicantStep ? (
                <p className="rounded-lg border border-primary/25 bg-primary/5 p-4 text-sm text-foreground print:hidden">
                  We’ve filled in what we hold on our records. Check every step, and correct anything that’s out of date.
                </p>
              ) : null}

              <WizardStep
                confirmedFields={confirmedFields}
                addCollateralItem={addCollateralItem}
                addGuarantor={addGuarantor}
                updateGuarantor={updateGuarantor}
                removeGuarantor={removeGuarantor}
                addCollateralProofs={addCollateralProofs}
                removeCollateralProofFile={removeCollateralProofFile}
                addDirector={addDirector}
                addDirectorUpload={addDirectorUpload}
                collateralCatalog={collateralCatalog}
                branches={branches}
                branchId={branchId}
                onBranchChange={setBranchId}
                staffBranch={assistedBy?.branchId ? branches.find((branch) => branch.id === assistedBy.branchId) || { id: assistedBy.branchId, name: assistedBy.branchId } : assistedBy ? null : draftFilingBranch}
                staffBranchIsTheirs={Boolean(assistedBy?.branchId)}
                allowCrb={allowCrb}
                crb={crb}
                analysisFor={analysisFor}
                applicantEmail={applicantEmail}
                assistedBy={assistedBy}
                businessData={businessData}
                consentCode={consentCode}
                consentCodeState={consentCodeState}
                consentCodeRequired={assistedConsentCode}
                agentConfirmed={agentConfirmed}
                onAgentConfirmed={setAgentConfirmed}
                currentStep={currentStep}
                step={step}
                stepAt={stepAt}
                products={products}
                loanTypes={loanTypes}
                onSelectProduct={chooseProduct}
                confirmChosenProduct={confirmChosenProduct}
                onExploreProducts={() => setConfirmChosenProduct(false)}
                getUploadStatus={getUploadStatus}
                goToStep={goToStep}
                handleDirectorDocumentInputChange={handleDirectorDocumentInputChange}
                handleDocumentInputChange={handleDocumentInputChange}
                hasCamera={hasCamera}
                interestLabel={interestLabel}
                loanData={loanData}
                maxAmount={maxAmount}
                eligibility={settling ? null : eligibility}
                matchType={matchType}
                match={match}
                choosingProduct={choosingProduct}
                offeredProducts={offered}
                onChooseProduct={chooseMatchedProduct}
                missingDocuments={missingDocuments}
                documentIncome={documentIncome}
                documentIncomeValid={documentIncomeValid}
                documentIncomeProblem={documentIncomeProblem}
                incomeManual={incomeManual}
                setIncomeManual={setIncomeManual}
                maxTenure={maxTenure}
                minAmount={minAmount}
                minTenure={minTenure}
                monthlyRepayment={monthlyRepayment}
                personalData={personalData}
                prescreen={prescreen}
                prescreenView={prescreenView}
                price={price}
                product={product}
                removeCollateralItem={removeCollateralItem}
                removeDirector={removeDirector}
                removeDirectorUpload={removeDirectorUpload}
                retryPrescreen={retryPrescreen}
                selectedLoanType={selectedLoanType}
                sendConsentCode={sendConsentCode}
                setAllowCrb={setAllowCrb}
                setConsentCode={setConsentCode}
                setLoanData={setLoanData}
                setPreviewAttachment={setPreviewAttachment}
                setShowCameraCapture={setShowCameraCapture}
                totalRepayable={totalRepayable}
                updateCollateralItem={updateCollateralItem}
                updateDirectorField={updateDirectorField}
                updateSectionField={updateSectionField}
                validationErrors={validationErrors}
                purposeCatalog={purposeCatalog}
                purpose={chosenPurpose}
                settling={settling}
                ownLoans={ownLoans}
                estimate={estimate}
                purposeActions={purposeActions}
              />

              {submitError ? (
                <div role="alert" className="rounded-lg border border-destructive/30 bg-destructive/5 p-4 text-sm font-medium text-destructive">
                  {submitError}
                </div>
              ) : null}
            </div>

            <div className="sticky bottom-0 z-10 mt-6 flex flex-col gap-3 rounded-lg border bg-background/95 p-4 shadow-lift backdrop-blur sm:flex-row sm:items-center sm:justify-between print:hidden">
              {/* Step 0 has nothing to go back to, and leaving is already offered
                  once by "Save & exit" above — so no duplicate exit down here. */}
              {currentStep > 0 ? (
                <Button type="button" variant="outline" onClick={handleBack} disabled={submitting}>
                  <ArrowLeft />
                  Previous step
                </Button>
              ) : (
                <span className="hidden sm:block" aria-hidden="true" />
              )}

              {!isFinalStep ? (
                <Button type="submit" aria-busy={awaitingEstimate || undefined}>
                  Continue
                  {awaitingEstimate ? <Loader2 className="animate-spin" aria-hidden="true" /> : <ArrowRight />}
                </Button>
              ) : (
                <Button type="submit" disabled={submitting || !customerAgrees}>
                  {submitting ? <Loader2 className="animate-spin" /> : <Send />}
                  {submitting ? 'Submitting…' : 'Submit application'}
                </Button>
              )}
            </div>
          </form>
          </>
          )}
        </div>
      </main>

      <footer className="flex items-center justify-center gap-2 pb-6 pt-2 text-[10px] font-semibold uppercase tracking-[0.18em] text-muted-foreground print:hidden">
        <span>Powered by</span>
        <img src={footerLogo} alt="Powered by Izyane" className="h-5 w-auto object-contain" />
      </footer>

      <DocumentPreviewDialog
        open={Boolean(previewAttachment)}
        onOpenChange={(open) => {
          if (!open) setPreviewAttachment(null)
        }}
        attachment={previewAttachment}
      />

      <Dialog open={showCameraCapture} onOpenChange={setShowCameraCapture}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Take passport photo</DialogTitle>
          </DialogHeader>
          <Suspense fallback={<p className="py-10 text-center text-sm text-muted-foreground">Starting the camera…</p>}>
            <FaceCaptureCamera onCapture={handleCameraCapture} onCancel={() => setShowCameraCapture(false)} />
          </Suspense>
        </DialogContent>
      </Dialog>

      <TermsModal open={showTerms} onClose={() => setShowTerms(false)} onAccept={onAcceptTerms} />
      <SuccessModal
        open={showSuccess}
        reference={submittedApplication?.reference}
        assisted={Boolean(assistedBy)}
        notice={submittedApplication?.purposeMissed ? 'This was received as a new loan, without the loans you asked us to settle. Contact us with your reference before you accept an offer.' : ''}
        onClose={() => {
          setShowSuccess(false)
          resetForm()
          if (assistedBy && submittedApplication) {
            clearAssistedFlag()
            navigate(`/admin/applications/${submittedApplication.id}`)
          } else {
            navigate('/my-applications', { state: { email: applicantEmail } })
          }
        }}
        loanType={selectedLoanType}
        productName={product.name}
        amount={loanData.amount}
        tenure={loanData.tenure}
        monthlyRepayment={monthlyRepayment}
        totalRepayable={totalRepayable}
        submitting={submitting}
      />
    </div>
  )
}

// The application form is the one place where what is typed is turned into capitals.
function ApplicationForm() {
  return (
    <UppercaseFields>
      <DashboardPage />
    </UppercaseFields>
  )
}

export default ApplicationForm

/* eslint-disable react/prop-types */
/** The staff member filling in an application for a customer: their initials, name and role. */
function AssistingAs({ user }) {
  const initials = String(user.name || '?')
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((part) => part[0])
    .join('')
    .toUpperCase()
  return (
    <div className="flex items-center gap-2.5 rounded-full border bg-card py-1 pl-1 pr-3.5 shadow-sm" aria-label={`Filling in as ${user.name}, ${user.roleLabel || 'staff'}`}>
      <span className="grid size-8 shrink-0 place-items-center rounded-full bg-primary text-xs font-semibold text-primary-foreground" aria-hidden="true">
        {initials}
      </span>
      <span className="min-w-0 leading-tight" aria-hidden="true">
        <span className="block max-w-[11rem] truncate text-sm font-semibold text-foreground">{user.name}</span>
        <span className="block max-w-[11rem] truncate text-xs text-muted-foreground">{user.roleLabel || 'Staff'}</span>
      </span>
    </div>
  )
}
