import { useEffect, useRef, useState } from 'react'
import { submitApplication, requestConsentCode, extractApiError } from '../api/applicationsApi'
import { extractFiles } from '../lib/fileTree'
import { readReferral } from '@/shared/lib/referral'
import { clearAssistedFlag } from '@/shared/lib/assisted'
import { prescreenApplication, isAiUnavailable, aiFailureReason } from '../api/aiApi'
import { describeRequestError } from '@/shared/lib/requestError'
import { findFormMismatches } from '@/domain/documentChecks'
import { isVerificationRequired } from '../api/draftApi'
import { currentPosition } from '../lib/currentPosition'
import { newSubmissionKey } from '../lib/submissionKey'
import { amountOf, purposeBody } from '@/domain/loanPurposes'

/**
 * Continue, Back and Save & exit, the AI prescreen on Overview, and submitting the application.
 * Split out of pages/ApplyPage.jsx with its statements unchanged.
 */
export function useApplySubmit(flow, form, documents, prefill, purpose) {
  const { navigate, branches, assistedConsentCode, branchId, product, selectedLoanType, selectedProductId, stepTitles, currentStep, step, navigateToStep } = flow
  const {
    personalData, businessData, loanData, plainLoanData, chosenPurpose, purposeOpen, settling, setShowTerms, setShowSuccess, setSubmitting, setSubmitError, setSubmittedApplication,
    allowCrb, submissionKeyRef, assistedBy, consentCode, setConsentCodeState, agentConfirmed, draftFilingBranch, clearDraft, invalidateDraftToken,
    ensureDocumentsUploaded, flushLocalDraft, flushRemoteDraft, canSyncRemotely, syncConflictMessage, draftToken, needsVerification, price,
    activeData, crb, collateralAsked,
  } = form
  const { analysisSlots, documentAnalyses, aiChecksPaused, retryDocumentChecks, validateCurrentStep, revealValidationErrors } = documents
  const { setVerifyDialog, confirmFirst } = prefill
  const { estimate, checkPurpose } = purpose
  // What the loan is for, for the step checks (validation.js).
  const purposeState = () => ({ purposeCheck: checkPurpose(), purposeOpen, settling, estimate })

  // Continue pressed while the server still works out what the loan settles: the form waits for the answer, then goes on.
  const [awaitingEstimate, setAwaitingEstimate] = useState(false)
  const estimating = step === 'loan-terms' && settling && amountOf(loanData.income) > 0 && !['ready', 'error'].includes(estimate.status)

  const handleNext = () => {
    if (estimating) {
      setAwaitingEstimate(true)
      return
    }
    if (!validateCurrentStep(purposeState())) {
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
    if (!validateCurrentStep(purposeState())) {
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
      if (error?.status === 401) invalidateDraftToken()
      // Status 0 (no answer) and errors of our own show their own message.
      setSubmitError(error?.status > 0 ? extractApiError(error) : error.message)
    } finally {
      setSubmitting(false)
    }
  }

  return {
    handleBack, goToStep, exiting, handleSaveAndExit, handleResumeExisting, isFinalStep, prescreen, retryPrescreen, prescreenView, handleFormSubmit,
    applicantEmail, sendConsentCode, onAcceptTerms, awaitingEstimate,
  }
}
