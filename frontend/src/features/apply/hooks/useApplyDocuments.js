import { useEffect, useState } from 'react'
import { MAX_COLLATERAL_ITEMS } from '@/domain/collateral'
import { MAX_GUARANTORS } from '@/domain/guarantors'
import { businessPeople, presentDocuments } from '@/domain/applicantRules'
import { useDocumentAnalysis } from './useDocumentAnalysis'
import { aiFailureMessage, isRetryableAiFailure } from '../api/aiApi'
import { documentNotes, findFormMismatches } from '@/domain/documentChecks'
import { acceptsPhotos, collateralProofs, nextCollateralSlot, readDocument, removeCollateralProof, writeDocument } from '@/domain/documentSlots'
import { isValidPhone, validatePassportFile, validatePdfFile, validateStep } from '../validation'
import { businessInitial, personalInitial, initialLoanState } from '../formDefaults'

/**
 * The documents and their AI checks, uploads, the camera, collateral, guarantors and directors,
 * and checking a step. Split out of pages/ApplyPage.jsx with its statements unchanged.
 */
export function useApplyDocuments(flow, form) {
  const { collateralCatalog, product, choosingProduct, selectedProductId, selectedLoanType, step, setSelectedLoanType, setCurrentStep } = flow
  const {
    personalData, setPersonalData, businessData, setBusinessData, loanData, setLoanData, setSubmitError, setValidationErrors, errorSummaryRef,
    resumeAutosave, invalidateDraftToken, draftToken, eligibility, normalizeValue, setValidationError, setUploadStatuses, setUploadStatus, activeData,
    setActiveData, collateralRows, matchType, match, purposeCatalog,
  } = form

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

  // The workspace's own rules for clearance letters (Settings → Loan purposes); the server checks them again.
  const validateLetterFile = (file) => {
    const rules = purposeCatalog.clearanceLetters
    const problem = validatePassportFile(file)
    if (problem || !rules) return problem
    if (file.type && !rules.fileTypes.includes(file.type)) return 'We don’t accept clearance letters in this format.'
    if (file.size > rules.maximumFileKb * 1024) return `The letter must be ${rules.maximumFileKb} KB or smaller.`
    return ''
  }

  // `field` is the document's slot: payslips, custom.title-deed, collateral.0 (src/domain/documentSlots.js).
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

  // `purpose`: what the loan is for, from useApplyPurpose ({ purposeCheck, purposeOpen, settling, estimate }).
  const validateCurrentStep = (purpose = {}) => {
    const errors = validateStep(step, { product, loanData, personalData, businessData, match, eligibility, missingDocuments, collateralCatalog, ...purpose })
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

  return {
    missingDocuments, analysisSlots, documentAnalyses, aiChecksPaused, retryDocumentChecks, documentIncome, documentIncomeProblem,
    documentIncomeValid, incomeManual, setIncomeManual, analysisFor, addCollateralProofs, removeCollateralProofFile, handleDocumentInputChange,
    hasCamera, showCameraCapture, setShowCameraCapture, handleCameraCapture, handleDirectorDocumentInputChange, addGuarantor, updateGuarantor,
    removeGuarantor, addCollateralItem, updateCollateralItem, removeCollateralItem, addDirectorUpload, removeDirectorUpload, updateDirectorField,
    addDirector, removeDirector, resetForm, validateCurrentStep, revealValidationErrors,
  }
}
