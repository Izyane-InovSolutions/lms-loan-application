/*
 * The wizard's step checks: plain JavaScript over the answers, so the browser and the node tests
 * run the same code. The page keeps what it does with the result (show it, scroll to it).
 */

import dayjs from 'dayjs'
import { EMPLOYMENT_OPTIONS, businessPeople, employerField, isValidPassportNumber, isZambian, positionsFor, presentDocuments } from '@/domain/applicantRules'
import { collateralErrors, collateralRequirement } from '@/domain/collateral'
import { acceptsPhotos, collateralProofs, readDocument } from '@/domain/documentSlots'
import { affordabilityError } from '@/domain/eligibility'
import { guarantorErrors } from '@/domain/guarantors'
import { amountOf, estimateProblem } from '@/domain/loanPurposes'

export const isValidNRC = (value) => /^[0-9]{6}\/[0-9]{2}\/[0-9]{1,2}$/.test(value)
export const isValidPhone = (value) => /^\d{9}$/.test(value)
// Any domain with a letters-only ending: .com, .net, .org, .co.zm, .gov.zm and so on.
export const isValidEmail = (value) => /^[^\s@]+@(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}$/.test(value)
export const isValidBirthDate = (value) => {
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

export const validatePdfFile = (file) => {
  if (!file) return ''
  if (!isPdfFile(file)) return 'Not a valid format. PDF only.'
  if (file.size > PDF_MAX_FILE_SIZE) return 'File must be 4 MB or smaller.'
  return ''
}

export const validatePassportFile = (file) => {
  if (!file) return ''
  if (!isPdfFile(file) && !isImageFile(file)) return 'Not a valid format. PDF or image only.'
  if (file.size > PHOTO_MAX_FILE_SIZE) return 'File must be 3 MB or smaller.'
  return ''
}

/**
 * The errors of one step: { [fieldKey]: message }, empty when the step is fine. `state` is what the
 * page holds: product, loanData, personalData, businessData, match (the loan matching result),
 * eligibility, missingDocuments and collateralCatalog; and what the loan is for (src/domain/loanPurposes.js):
 * purposeCheck (purposeErrors' answer), purposeOpen, settling and the server's estimate.
 */
export const validateStep = (step, state) => {
  const { product, loanData, personalData, businessData, match, eligibility, missingDocuments, collateralCatalog } = state
  const { purposeCheck = {}, purposeOpen = true, settling = false, estimate = { status: 'idle', data: null } } = state
  const choosingProduct = Boolean(product.matching)
  const selectedLoanType = product.form
  const onApplicantStep = step === 'personal-information' || step === 'business-information'
  const onDetailsStep = step === 'residence-employment' || step === 'directors-applicant'
  const activeData = selectedLoanType === 'personal' ? personalData : businessData
  const collateralAsked = collateralRequirement(product, loanData.amount) !== 'none'
  const collateralRows = collateralAsked ? activeData.collateral?.items || [] : []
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

  // The documents the product asks for, in the slots they live in (src/domain/documentSlots.js).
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
  if (step === 'loan-type') Object.entries(purposeCheck).forEach(([key, message]) => recordError(key, message))
  if (step === 'overview') {
    const [first] = Object.values(purposeCheck)
    if (first) recordError('purpose', `Go back to the Loan type step: ${first}`)
  }
  if (step === 'loan-terms' && !purposeOpen) recordError('purpose.type', purposeCheck['purpose.type'])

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

  return errors
}
