import React from 'react'
import { Briefcase, Building2, Fingerprint, FolderOpen, Home, Phone, Plus, Trash2, User, Users } from 'lucide-react'
import { collateralRequirement } from '@/domain/collateral'
import { collateralProofs, readDocument } from '@/domain/documentSlots'
import { EMPLOYMENT_OPTIONS, businessPeople, employerField, idField, positionsFor, presentDocuments } from '@/domain/applicantRules'
import { Button } from '@/shared/ui/button'
import { Badge } from '@/shared/ui/badge'
import { FieldGroup } from '@/shared/form/FieldGroup'
import { FileUploadField } from '@/shared/form/FileUploadField'
import { BUSINESS_TYPE_OPTIONS, GENDER_OPTIONS, MARITAL_STATUS_OPTIONS, NATIONALITY_OPTIONS, RELATIONSHIP_OPTIONS } from '../formDefaults'
import { makeFields } from './fields'
import { makeDocuments } from './documents'
import { makeCollateral } from './collateral'
import { makeGuarantors } from './guarantors'
import { makeIncome } from './income'
import { makeMatch } from './match'
import { makeLoanType } from './loanType'
import { makeLoanTerms } from './loanTerms'
import { makeOverview } from './overview'
import { purposeSlots } from '@/domain/loanPurposes'

/**
 * The wizard's field renderers and the content of each step, for both products. Split
 * out of pages/ApplyPage.jsx, which keeps the state, validation and submission;
 * everything here reads what it needs from the props it is given. The renderers live in
 * ./fields and in a module per part of a step, each made from ctx (make<Part>(ctx)).
 */
export function WizardStep(props) {
  const {
    confirmedFields = new Set(),
    addCollateralItem,
    addGuarantor,
    updateGuarantor,
    removeGuarantor,
    addCollateralProofs,
    removeCollateralProofFile,
    addDirector,
    addDirectorUpload,
    allowCrb,
    crb,
    analysisFor,
    applicantEmail,
    assistedBy,
    businessData,
    collateralCatalog,
    branches = [],
    branchId = '',
    onBranchChange = () => {},
    staffBranch = null,
    staffBranchIsTheirs = true,
    consentCode,
    consentCodeState,
    consentCodeRequired = true,
    agentConfirmed = false,
    onAgentConfirmed = () => {},
    eligibility,
    matchType,
    match,
    choosingProduct,
    offeredProducts,
    onChooseProduct,
    missingDocuments,
    documentIncome,
    documentIncomeValid = false,
    documentIncomeProblem = null,
    incomeManual = false,
    setIncomeManual = () => {},
    step,
    stepAt,
    products = [],
    loanTypes = [],
    onSelectProduct,
    confirmChosenProduct = false,
    onExploreProducts,
    getUploadStatus,
    goToStep,
    handleDirectorDocumentInputChange,
    handleDocumentInputChange,
    hasCamera,
    interestLabel,
    loanData,
    maxAmount,
    maxTenure,
    minAmount,
    minTenure,
    monthlyRepayment,
    personalData,
    prescreen,
    prescreenView,
    price,
    product,
    removeCollateralItem,
    removeDirector,
    removeDirectorUpload,
    retryPrescreen,
    selectedLoanType,
    sendConsentCode,
    setAllowCrb,
    setConsentCode,
    setLoanData,
    setPreviewAttachment,
    setShowCameraCapture,
    totalRepayable,
    updateCollateralItem,
    updateDirectorField,
    updateSectionField,
    validationErrors,
    purposeCatalog,
    purpose,
    settling = false,
    ownLoans = { status: 'idle', loans: [] },
    estimate = { status: 'idle', data: null },
    purposeActions,
  } = props

  // What the renderers in ./fields, ./documents, … read: the props, then the figures below and each
  // part's renderers, added in the order the parts need them.
  const ctx = {
    confirmedFields, addCollateralItem, addGuarantor, updateGuarantor, removeGuarantor, addCollateralProofs, removeCollateralProofFile, addDirector,
    addDirectorUpload, allowCrb, crb, analysisFor, applicantEmail, assistedBy, businessData, collateralCatalog, branches, branchId, onBranchChange,
    staffBranch, staffBranchIsTheirs, consentCode, consentCodeState, consentCodeRequired, agentConfirmed, onAgentConfirmed, eligibility, matchType,
    match, choosingProduct, offeredProducts, onChooseProduct, missingDocuments, documentIncome, documentIncomeValid, documentIncomeProblem,
    incomeManual, setIncomeManual, step, stepAt, products, loanTypes, onSelectProduct, confirmChosenProduct, onExploreProducts, getUploadStatus,
    goToStep, handleDirectorDocumentInputChange, handleDocumentInputChange, hasCamera, interestLabel, loanData, maxAmount, maxTenure, minAmount,
    minTenure, monthlyRepayment, personalData, prescreen, prescreenView, price, product, removeCollateralItem, removeDirector, removeDirectorUpload,
    retryPrescreen, selectedLoanType, sendConsentCode, setAllowCrb, setConsentCode, setLoanData, setPreviewAttachment, setShowCameraCapture,
    totalRepayable, updateCollateralItem, updateDirectorField, updateSectionField, validationErrors, purposeCatalog, purpose, settling, ownLoans,
    estimate, purposeActions,
  }
  Object.assign(ctx, makeFields(ctx))
  const { renderField, renderSelectField, renderBranchField, renderDateField, renderBirthDateField, renderSummaryRow } = ctx

  /** Headline figures repeated at the top of the printed summary. */
  const summaryHighlights = [
    { label: 'Loan amount', value: `K${loanData.amount.toLocaleString()}` },
    { label: 'Tenure', value: `${loanData.tenure} months` },
    { label: 'Monthly repayment', value: `K${monthlyRepayment.toFixed(2)}` },
    { label: 'Total repayable', value: `K${totalRepayable.toFixed(2)}` },
  ]

  const loanTermRows = [
    renderSummaryRow('Loan', product.name),
    renderSummaryRow('Loan amount', `K${loanData.amount.toLocaleString()}`),
    renderSummaryRow('Tenure', `${loanData.tenure} months`),
    renderSummaryRow('Monthly repayment', `K${monthlyRepayment.toFixed(2)}`),
    renderSummaryRow(interestLabel, `K${price.interest.toFixed(2)}`),
    renderSummaryRow('Facility fee', `K${price.fee.toFixed(2)}`),
    renderSummaryRow('Total repayable', `K${totalRepayable.toFixed(2)}`),
  ]

  const activeData = selectedLoanType === 'personal' ? personalData : businessData
  // What the product asks at the amount chosen ('none', 'optional', 'required'); by-amount products change as it moves.
  const collateralRule = collateralRequirement(product, loanData.amount)
  const collateralFrom = product.collateral?.requirement === 'amount' ? Number(product.collateral.requiredFrom) : 0
  // A company's directors, a partnership's partners, or a sole proprietor (applicantRules.js).
  const people = businessPeople(businessData.businessInfo.businessType)
  const isZambianApplicant = idField(personalData.employmentInfo.nationality).kind === 'nrc'
  const collateralItems = collateralRule === 'none' ? [] : activeData.collateral?.items || []

  // The product's documents, in the order it lists them, each where its file lives (src/domain/documentSlots.js).
  const productAttachments = presentDocuments(product, activeData).filter((document) => !document.skipped).map((document) => ({ key: document.slot, label: document.label, file: readDocument(activeData.documents, document.slot) }))
  const collateralAttachments = collateralItems.flatMap((item, index) =>
    collateralProofs(activeData.documents, index).map(({ slot, file }, position) => ({ key: slot, label: `Collateral ${index + 1} proof ${position + 1}`, file }))
  )

  // The quotations, letters and supporting documents of the loans this one settles.
  const purposeAttachments = purposeSlots(purposeCatalog, purpose, ownLoans.loans).map(({ slot, label }) => ({ key: slot, label, file: readDocument(activeData.documents, slot) }))

  const personalAttachments = [...productAttachments, ...purposeAttachments, ...collateralAttachments]

  const businessAttachments = [
    ...productAttachments,
    ...purposeAttachments,
    ...collateralAttachments,
    ...(businessData.documents.directorUploads || []).flatMap((upload, index) => [
      { key: `director-${index}-nrc`, label: `${people.one} ${index + 1} NRC upload`, file: upload.nrc },
      { key: `director-${index}-photo`, label: `${people.one} ${index + 1} passport photo`, file: upload.passportPhoto },
    ]),
  ]

  Object.assign(ctx, {
    summaryHighlights, loanTermRows, activeData, collateralRule, collateralFrom, people, isZambianApplicant, collateralItems, personalAttachments,
    businessAttachments,
  })

  // ---------------------------------------------------------------------------
  // Steps
  // ---------------------------------------------------------------------------
  Object.assign(ctx, makeDocuments(ctx))
  const { renderProductDocuments, collateralNext } = ctx
  Object.assign(ctx, makeCollateral(ctx))
  Object.assign(ctx, makeGuarantors(ctx))
  Object.assign(ctx, makeIncome(ctx))
  Object.assign(ctx, makeMatch(ctx))
  Object.assign(ctx, makeLoanType(ctx))
  const { renderLoanType } = ctx
  Object.assign(ctx, makeLoanTerms(ctx))
  const { renderLoanTerms } = ctx
  Object.assign(ctx, makeOverview(ctx))
  const { renderPersonalOverview, renderBusinessOverview } = ctx

  const renderStepContent = () => {
    if (selectedLoanType === 'personal') {
      switch (step) {
        case 'personal-information':
          return (
            <div className="grid gap-6">
              <FieldGroup title="Your name" description="Enter your names exactly as they appear on your NRC or passport." icon={User} columns={3}>
                {renderField('First name', personalData.personalInfo.firstName, (value) => updateSectionField('personalInfo', 'firstName', value, 'alpha'), 'text', '', {}, true, 'personalInfo.firstName')}
                {renderField('Middle name (Optional)', personalData.personalInfo.middleName, (value) => updateSectionField('personalInfo', 'middleName', value, 'alpha'), 'text', '', {}, false)}
                {renderField('Surname', personalData.personalInfo.surname, (value) => updateSectionField('personalInfo', 'surname', value, 'alpha'), 'text', '', {}, true, 'personalInfo.surname')}
              </FieldGroup>

              <FieldGroup title="Contact details" description="We use these to reach you about your application." icon={Phone} columns={2}>
                {renderField('Phone', personalData.personalInfo.phone, (value) => updateSectionField('personalInfo', 'phone', value, 'phone'), 'tel', '123456789', { maxLength: 9, autoComplete: 'tel' }, true, 'personalInfo.phone')}
                {renderField('Email', personalData.personalInfo.email, (value) => updateSectionField('personalInfo', 'email', value, 'email'), 'email', 'you@example.com', { autoComplete: 'email' }, true, 'personalInfo.email')}
                {renderBranchField()}
              </FieldGroup>

              <FieldGroup title="Identity" icon={Fingerprint} columns={2}>
                {/* Asked first, so the ID that follows is the right one: an NRC for Zambians, a passport for anyone else. */}
                {renderSelectField('Nationality', personalData.employmentInfo.nationality, (value) => updateSectionField('employmentInfo', 'nationality', value), NATIONALITY_OPTIONS, 'Select nationality', true, 'employmentInfo.nationality')}
                {idField(personalData.employmentInfo.nationality).kind === 'nrc'
                  ? renderField('NRC', personalData.personalInfo.nrc, (value) => updateSectionField('personalInfo', 'nrc', value, 'nrc'), 'text', '123456/78/9', { maxLength: 12 }, true, 'personalInfo.nrc')
                  : renderField('Passport number', personalData.personalInfo.passportNumber, (value) => updateSectionField('personalInfo', 'passportNumber', value.toUpperCase().replace(/[^A-Z0-9]/g, '')), 'text', 'As printed in your passport', { maxLength: 12 }, true, 'personalInfo.passportNumber')}
                {renderBirthDateField('Birth date', personalData.personalInfo.birthDate, (value) => updateSectionField('personalInfo', 'birthDate', value), true, 'personalInfo.birthDate')}
                {renderSelectField('Gender', personalData.personalInfo.gender, (value) => updateSectionField('personalInfo', 'gender', value, 'alpha'), GENDER_OPTIONS, 'Select gender', true, 'personalInfo.gender')}
                {renderSelectField('Marital status', personalData.personalInfo.maritalStatus, (value) => updateSectionField('personalInfo', 'maritalStatus', value, 'alpha'), MARITAL_STATUS_OPTIONS, 'Select marital status', true, 'personalInfo.maritalStatus')}
              </FieldGroup>
            </div>
          )
        case 'residence-employment':
          return (
            <div className="grid gap-6">
              <FieldGroup title="Residence & employment" description="Where you live and what you do." icon={Briefcase} columns={3}>
                {renderField('Residential address', personalData.employmentInfo.residentialAddress, (value) => updateSectionField('employmentInfo', 'residentialAddress', value), 'text', '', {}, true, 'employmentInfo.residentialAddress')}
                {renderSelectField('Occupation', personalData.employmentInfo.occupation, (value) => {
                  updateSectionField('employmentInfo', 'occupation', value)
                  // Retired, students and those not working have no employer or business to name.
                  if (!employerField(value)) updateSectionField('employmentInfo', 'employerName', '')
                }, EMPLOYMENT_OPTIONS, 'Select occupation', true, 'employmentInfo.occupation')}
                {employerField(personalData.employmentInfo.occupation) ? renderField(employerField(personalData.employmentInfo.occupation).label, personalData.employmentInfo.employerName, (value) => updateSectionField('employmentInfo', 'employerName', value), 'text', '', {}, true, 'employmentInfo.employerName') : null}
                {renderField('Principal objective of loan', personalData.employmentInfo.principalObjectiveOfLoan, (value) => updateSectionField('employmentInfo', 'principalObjectiveOfLoan', value), 'text', '', {}, true, 'employmentInfo.principalObjectiveOfLoan')}
              </FieldGroup>

              <FieldGroup title="Next of kin" description="Someone we can contact if we cannot reach you." icon={Users} columns={2}>
                {renderField('Next of kin name', personalData.employmentInfo.nextOfKinName, (value) => updateSectionField('employmentInfo', 'nextOfKinName', value, 'alpha'), 'text', '', {}, true, 'employmentInfo.nextOfKinName')}
                {renderField('Next of kin phone', personalData.employmentInfo.nextOfKinPhone, (value) => updateSectionField('employmentInfo', 'nextOfKinPhone', value, 'phone'), 'tel', '123456789', { maxLength: 9 }, true, 'employmentInfo.nextOfKinPhone')}
                {renderField('Next of kin email', personalData.employmentInfo.nextOfKinEmail, (value) => updateSectionField('employmentInfo', 'nextOfKinEmail', value, 'email'), 'email', 'name@example.com', {}, true, 'employmentInfo.nextOfKinEmail')}
                {renderSelectField('Relationship', personalData.employmentInfo.nextOfKinRelationship, (value) => updateSectionField('employmentInfo', 'nextOfKinRelationship', value), RELATIONSHIP_OPTIONS, 'Select relationship', true, 'employmentInfo.nextOfKinRelationship')}
              </FieldGroup>
            </div>
          )
        case 'loan-type':
          return renderLoanType()
        case 'documents':
          return (
            <FieldGroup title="Supporting documents" description="Attach each document below. They are sent when you submit the application." icon={FolderOpen} columns={2}>
              {renderProductDocuments()}
              {collateralNext}
            </FieldGroup>
          )
        case 'loan-terms':
          return renderLoanTerms()
        case 'overview':
          return renderPersonalOverview()
        default:
          return null
      }
    }

    switch (step) {
      case 'business-information':
        return (
          <div className="grid gap-6">
            <FieldGroup title="Company details" description="As registered with PACRA." icon={Building2} columns={2}>
              {renderField('Company name', businessData.businessInfo.companyName, (value) => updateSectionField('businessInfo', 'companyName', value), 'text', '', {}, true, 'businessInfo.companyName')}
              {renderField('TPIN', businessData.businessInfo.tpin, (value) => updateSectionField('businessInfo', 'tpin', value, 'numeric'), 'text', '10-digit ZRA taxpayer number', { maxLength: 10, inputMode: 'numeric' }, true, 'businessInfo.tpin')}
              {renderSelectField('Type of business', businessData.businessInfo.businessType, (value) => updateSectionField('businessInfo', 'businessType', value), BUSINESS_TYPE_OPTIONS, 'Select business type', true, 'businessInfo.businessType')}
              {renderDateField('Established date', businessData.businessInfo.establishedDate, (value) => updateSectionField('businessInfo', 'establishedDate', value), true, 'businessInfo.establishedDate')}
              {renderField('Nature of business', businessData.businessInfo.natureOfBusiness, (value) => updateSectionField('businessInfo', 'natureOfBusiness', value), 'text', '', {}, true, 'businessInfo.natureOfBusiness')}
            </FieldGroup>

            <FieldGroup title="Office & loan purpose" icon={Home} columns={2}>
              {renderField('Registered office', businessData.businessInfo.registeredOffice, (value) => updateSectionField('businessInfo', 'registeredOffice', value), 'text', '', {}, true, 'businessInfo.registeredOffice')}
              {renderField('Purpose of loan', businessData.businessInfo.purposeOfLoan, (value) => updateSectionField('businessInfo', 'purposeOfLoan', value), 'text', '', {}, true, 'businessInfo.purposeOfLoan')}
            </FieldGroup>
          </div>
        )
      case 'directors-applicant':
        return (
          <div className="grid gap-6">
            <fieldset className="rounded-lg border bg-card p-5 shadow-soft sm:p-6">
              <legend className="sr-only">{people.many}</legend>
              <div className="flex flex-wrap items-start justify-between gap-3 border-b border-border pb-4">
                <div className="flex items-start gap-3">
                  <span className="grid size-9 shrink-0 place-items-center rounded-md bg-accent text-accent-foreground">
                    <Users className="size-4" aria-hidden="true" />
                  </span>
                  <div>
                    <h2 className="text-base font-semibold tracking-tight">{people.many}</h2>
                    <p className="mt-1 text-sm text-muted-foreground">
                      {people.max === 1
                        ? `The ${people.one.toLowerCase()}’s name, phone, email and NRC.`
                        : `Add up to ${people.max} ${people.many.toLowerCase()}. Each needs a name, phone, email and NRC.`}
                    </p>
                  </div>
                </div>
                {businessData.directorInfo.directors.length < people.max && (
                  <Button type="button" variant="outline" size="sm" onClick={addDirector}>
                    <Plus />
                    Add {people.one.toLowerCase()}
                  </Button>
                )}
              </div>

              <div className="mt-5 space-y-4">
                {businessData.directorInfo.directors.map((director, index) => (
                  <div key={index} className="rounded-md border border-border bg-secondary/40 p-4">
                    <div className="mb-4 flex items-center justify-between gap-3">
                      <Badge variant="secondary">
                        {people.one} {index + 1}
                      </Badge>
                      {index > 0 && (
                        <Button
                          type="button"
                          variant="ghost"
                          size="sm"
                          onClick={() => removeDirector(index)}
                          className="h-8 text-destructive hover:bg-destructive/10 hover:text-destructive"
                        >
                          <Trash2 />
                          Remove
                        </Button>
                      )}
                    </div>
                    <div className="grid gap-5 md:grid-cols-2 xl:grid-cols-4">
                      {renderField(`${people.one} ${index + 1} name`, director.name, (value) => updateDirectorField(index, 'name', value, 'alpha'), 'text', '', {}, true, `directorInfo.directors[${index}].name`)}
                      {renderField(`${people.one} ${index + 1} phone`, director.phone, (value) => updateDirectorField(index, 'phone', value, 'phone'), 'tel', '123456789', { maxLength: 9 }, true, `directorInfo.directors[${index}].phone`)}
                      {renderField(`${people.one} ${index + 1} email`, director.email, (value) => updateDirectorField(index, 'email', value, 'email'), 'email', 'name@example.com', {}, true, `directorInfo.directors[${index}].email`)}
                      {renderField(`${people.one} ${index + 1} NRC`, director.nrc, (value) => updateDirectorField(index, 'nrc', value, 'nrc'), 'text', '123456/78/9', { maxLength: 12 }, true, `directorInfo.directors[${index}].nrc`)}
                    </div>
                  </div>
                ))}
              </div>
            </fieldset>

            <FieldGroup title="Applicant name" description="The person completing this application on behalf of the company." icon={User} columns={3}>
              {renderField('Applicant first name', businessData.directorInfo.applicantFirstName, (value) => updateSectionField('directorInfo', 'applicantFirstName', value, 'alpha'), 'text', '', {}, true, 'directorInfo.applicantFirstName')}
              {renderField('Applicant middle name (Optional)', businessData.directorInfo.applicantMiddleName, (value) => updateSectionField('directorInfo', 'applicantMiddleName', value, 'alpha'), 'text', '', {}, false)}
              {renderField('Applicant last name', businessData.directorInfo.applicantLastName, (value) => updateSectionField('directorInfo', 'applicantLastName', value, 'alpha'), 'text', '', {}, true, 'directorInfo.applicantLastName')}
            </FieldGroup>

            <FieldGroup title="Applicant contact & identity" icon={Fingerprint} columns={3}>
              {renderField('Applicant phone', businessData.directorInfo.applicantPhone, (value) => updateSectionField('directorInfo', 'applicantPhone', value, 'phone'), 'tel', '123456789', { maxLength: 9 }, true, 'directorInfo.applicantPhone')}
              {renderField('Applicant email', businessData.directorInfo.applicantEmail, (value) => updateSectionField('directorInfo', 'applicantEmail', value, 'email'), 'email', 'you@example.com', {}, true, 'directorInfo.applicantEmail')}
              {renderBranchField()}
              {renderSelectField('Applicant nationality', businessData.directorInfo.applicantNationality, (value) => updateSectionField('directorInfo', 'applicantNationality', value), NATIONALITY_OPTIONS, 'Select nationality', true, 'directorInfo.applicantNationality')}
              {idField(businessData.directorInfo.applicantNationality).kind === 'nrc'
                ? renderField('Applicant NRC', businessData.directorInfo.applicantNrc, (value) => updateSectionField('directorInfo', 'applicantNrc', value, 'nrc'), 'text', '123456/78/9', { maxLength: 12 }, true, 'directorInfo.applicantNrc')
                : renderField('Applicant passport number', businessData.directorInfo.applicantPassportNumber, (value) => updateSectionField('directorInfo', 'applicantPassportNumber', value.toUpperCase().replace(/[^A-Z0-9]/g, '')), 'text', 'As printed in the passport', { maxLength: 12 }, true, 'directorInfo.applicantPassportNumber')}
              {renderBirthDateField('Birth date', businessData.directorInfo.applicantBirthDate, (value) => updateSectionField('directorInfo', 'applicantBirthDate', value), true, 'directorInfo.applicantBirthDate')}
              {renderSelectField('Applicant gender', businessData.directorInfo.applicantGender, (value) => updateSectionField('directorInfo', 'applicantGender', value, 'alpha'), GENDER_OPTIONS, 'Select gender', true, 'directorInfo.applicantGender')}
              {renderSelectField('Marital status', businessData.directorInfo.applicantMaritalStatus, (value) => updateSectionField('directorInfo', 'applicantMaritalStatus', value, 'alpha'), MARITAL_STATUS_OPTIONS, 'Select marital status', true, 'directorInfo.applicantMaritalStatus')}
            </FieldGroup>

            <FieldGroup title="Applicant address & role" icon={Home} columns={2}>
              {renderField('Applicant address', businessData.directorInfo.applicantAddress, (value) => updateSectionField('directorInfo', 'applicantAddress', value), 'text', '', {}, true, 'directorInfo.applicantAddress')}
              {renderSelectField('Applicant position', businessData.directorInfo.applicantPosition, (value) => updateSectionField('directorInfo', 'applicantPosition', value), positionsFor(businessData.businessInfo.businessType), 'Select position', true, 'directorInfo.applicantPosition')}
              {businessData.directorInfo.applicantPosition === 'Other' ? renderField('Your position', businessData.directorInfo.applicantPositionOther, (value) => updateSectionField('directorInfo', 'applicantPositionOther', value), 'text', 'e.g. Finance manager', {}, true, 'directorInfo.applicantPositionOther') : null}
            </FieldGroup>
          </div>
        )
      case 'loan-type':
        return renderLoanType()
      case 'documents':
        return (
          <div className="grid gap-6">
            <FieldGroup title="Company documents" description="Attach each document below. They are sent when you submit the application." icon={FolderOpen} columns={2}>
              {renderProductDocuments()}
              {collateralNext}
            </FieldGroup>

            <fieldset className="rounded-lg border bg-card p-5 shadow-soft sm:p-6">
              <legend className="sr-only">Director documents</legend>
              <div className="flex flex-wrap items-start justify-between gap-3 border-b border-border pb-4">
                <div className="flex items-start gap-3">
                  <span className="grid size-9 shrink-0 place-items-center rounded-md bg-accent text-accent-foreground">
                    <Users className="size-4" aria-hidden="true" />
                  </span>
                  <div>
                    <h2 className="text-base font-semibold tracking-tight">{people.one} documents</h2>
                    <p className="mt-1 text-sm text-muted-foreground">
                      An NRC and a passport photo for each {people.one.toLowerCase()}.
                    </p>
                  </div>
                </div>
                {(businessData.documents.directorUploads || []).length < people.max && (
                  <Button type="button" variant="outline" size="sm" onClick={addDirectorUpload}>
                    <Plus />
                    Add {people.one.toLowerCase()} upload
                  </Button>
                )}
              </div>

              <div className="mt-5 space-y-4">
                {(businessData.documents.directorUploads || []).map((upload, index) => (
                  <div key={index} className="rounded-md border border-border bg-secondary/40 p-4">
                    <div className="mb-4 flex items-center justify-between gap-3">
                      <Badge variant="secondary">
                        {people.one} {index + 1}
                      </Badge>
                      {index > 0 && (
                        <Button
                          type="button"
                          variant="ghost"
                          size="sm"
                          onClick={() => removeDirectorUpload(index)}
                          className="h-8 text-destructive hover:bg-destructive/10 hover:text-destructive"
                        >
                          <Trash2 />
                          Remove
                        </Button>
                      )}
                    </div>
                    <div className="grid gap-5 md:grid-cols-2">
                      <FileUploadField
                        name={`documents.directorUploads[${index}].nrc`}
                        label={`Director ${index + 1} NRC`}
                        file={upload.nrc}
                        accept="application/pdf,.pdf"
                        required
                        error={validationErrors[`documents.directorUploads[${index}].nrc`]}
                        status={getUploadStatus(`director.${index}.nrc`)}
                        onChange={(event) => handleDirectorDocumentInputChange(index, 'nrc', event)}
                        analysis={analysisFor(`director.${index}.nrc`)}
                      />
                      <FileUploadField
                        name={`documents.directorUploads[${index}].passportPhoto`}
                        label={`Director ${index + 1} passport photo`}
                        file={upload.passportPhoto}
                        accept="application/pdf,image/*"
                        required
                        error={validationErrors[`documents.directorUploads[${index}].passportPhoto`]}
                        status={getUploadStatus(`director.${index}.passportPhoto`)}
                        onChange={(event) => handleDirectorDocumentInputChange(index, 'passportPhoto', event)}
                        analysis={analysisFor(`director.${index}.passportPhoto`)}
                      />
                    </div>
                  </div>
                ))}
              </div>
            </fieldset>
          </div>
        )
      case 'loan-terms':
        return renderLoanTerms()
      case 'overview':
        return renderBusinessOverview()
      default:
        return null
    }
  }

  return renderStepContent()
}
