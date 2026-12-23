import React from 'react'
import {
  Briefcase,
  Building2,
  Calculator,
  CheckCircle2,
  FileSearch,
  Eye,
  FileText,
  Loader2,
  Paperclip,
  Fingerprint,
  FolderOpen,
  Home,
  Landmark,
  Phone,
  Plus,
  Printer,
  Trash2,
  User,
  Users,
  Wallet,
} from 'lucide-react'
import { LocalizationProvider } from '@mui/x-date-pickers/LocalizationProvider'
import { DatePicker } from '@mui/x-date-pickers/DatePicker'
import { AdapterDayjs } from '@mui/x-date-pickers/AdapterDayjs'
import dayjs from 'dayjs'
import { aiFailureMessage, isRetryableAiFailure } from '../../services/aiApi'
import { COLLATERAL_REQUIREMENTS, MAX_COLLATERAL_ITEMS, acceptedItems, collateralLendingValue, collateralRequirement, collateralValue, describeTerms, itemLabel, lendingValue, pledgeTerms, typeLabel } from '@/config/collateral'
import { describeInterest, formatKwacha, subcategoryOf } from '@/config/loanProducts'
import { cn } from '@/lib/utils'
import { INCOME_LABELS, compareIncome } from '@/config/eligibility'
import { GUARANTOR_REQUIREMENTS, MAX_GUARANTORS, RELATIONSHIPS, asksForGuarantors, guarantorsOf } from '@/config/guarantors'
import { acceptsPhotos, collateralProofs, readDocument } from '@/utils/documentSlots'
import { EMPLOYMENT_OPTIONS, businessPeople, employerField, idField, positionLabel, positionsFor, presentDocuments } from '@/config/applicantRules'

import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { Badge } from '@/components/ui/badge'
import { FormField } from '@/components/form/FormField'
import { FieldGroup } from '@/components/form/FieldGroup'
import { FileUploadField } from '@/components/form/FileUploadField'
import {
  ApplicationSummary,
  AttachmentList,
  SummaryHighlights,
  SummaryRow,
  SummarySection,
} from '@/components/application/ApplicationSummary'
import { PrescreenGuidance } from '@/components/application/PrescreenGuidance'
import { SubmitConsents } from '@/components/application/SubmitConsents'
import { MouBadge, isMouProduct } from '@/components/MouBadge'
import { LoanPurpose } from '@/components/application/LoanPurpose'
import { LoanEstimate, PurposeSummary } from '@/components/application/LoanEstimate'
import { datePickerSlotProps } from '@/components/form/DateField'
import { NORMAL, purposeSlots, purposeType } from '@/config/loanPurposes'

import {
  BUSINESS_TYPE_OPTIONS,
  CRB_ENABLED,
  GENDER_OPTIONS,
  MARITAL_STATUS_OPTIONS,
  NATIONALITY_OPTIONS,
  RELATIONSHIP_OPTIONS,
} from './formDefaults'

/**
 * The wizard's field renderers and the content of each step, for both products. Split
 * out of DashboardPage.tailwind.jsx, which keeps the state, validation and submission;
 * everything here reads what it needs from the props it is given.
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

  // ---------------------------------------------------------------------------
  // Field renderers
  // ---------------------------------------------------------------------------

  const renderField = (label, value, onChange, type = 'text', placeholder = '', inputProps = {}, required = false, errorKey = '') => {
    const name = errorKey || label
    // Confirmed with a code at the start (or the ID looked up on the customer's record): not asked again.
    const confirmed = confirmedFields.has(errorKey) && String(value ?? '').trim()
    if (confirmed) inputProps = { ...inputProps, readOnly: true }
    return (
      <FormField key={label} name={name} label={label} required={required} error={validationErrors[errorKey]} hint={confirmed ? 'Confirmed when you started.' : undefined}>
        {(field) => (
          type === 'tel' ? (
            <div className="flex h-11 overflow-hidden rounded-md border border-input bg-background transition-colors focus-within:ring-2 focus-within:ring-ring focus-within:ring-offset-2 has-[input[aria-invalid=true]]:border-destructive">
              <span className="flex items-center border-r border-input bg-muted px-3.5 text-base text-muted-foreground">+260</span>
              <Input
                {...field}
                type={type}
                value={value ?? ''}
                onChange={(event) => onChange(event.target.value)}
                placeholder={placeholder}
                className="h-full rounded-none border-0 px-3.5 focus-visible:ring-0"
                {...inputProps}
              />
            </div>
          ) : (
            <Input
              {...field}
              type={type}
              value={value ?? ''}
              onChange={(event) => onChange(event.target.value)}
              placeholder={placeholder}
              {...inputProps}
            />
          )
        )}
      </FormField>
    )
  }

  const renderSelectField = (label, value, onChange, options, placeholder, required = false, errorKey = '') => {
    const name = errorKey || label
    return (
      <FormField key={label} name={name} label={label} required={required} error={validationErrors[errorKey]}>
        {(field) => (
          <Select {...field} value={value ?? ''} onChange={(event) => onChange(event.target.value)}>
            <option value="">{placeholder}</option>
            {options.map((option) => {
              const { value: optionValue, label: optionLabel } = typeof option === 'string' ? { value: option, label: option } : option
              return (
                <option key={optionValue} value={optionValue}>
                  {optionLabel}
                </option>
              )
            })}
          </Select>
        )}
      </FormField>
    )
  }

  // Optional, and left out where no branches are set up: the branch nearest the applicant.
  // No choice when the branch is already decided: staff with a branch filing for a customer
  // (their branch), or a customer finishing a draft staff started (that person's branch).
  const renderBranchField = () =>
    staffBranch ? (
      <p key="branch" className="text-sm text-muted-foreground">
        {staffBranchIsTheirs ? 'This application will go to your branch, ' : 'This application will go to our '}
        <span className="font-medium text-foreground">{staffBranch.name}</span>
        {staffBranchIsTheirs ? '.' : ' branch, where it was started.'}
      </p>
    ) : branches.length ? (
      <FormField key="branch" name="branchId" label="Your nearest branch (optional)">
        {(field) => (
          <Select {...field} value={branchId} onChange={(event) => onBranchChange(event.target.value)}>
            <option value="">No preference</option>
            {branches.map((branch) => (
              <option key={branch.id} value={branch.id}>
                {branch.town ? `${branch.name} (${branch.town})` : branch.name}
              </option>
            ))}
          </Select>
        )}
      </FormField>
    ) : null

  const renderDateField = (label, value, onChange, required = false, errorKey = '') => {
    const name = errorKey || label
    return (
      <FormField key={label} name={name} label={label} required={required} error={validationErrors[errorKey]}>
        {({ id }) => (
          <LocalizationProvider dateAdapter={AdapterDayjs}>
            <DatePicker
              value={value ? dayjs(value) : null}
              onChange={(selected) => onChange(selected ? selected.format('YYYY-MM-DD') : '')}
              slotProps={datePickerSlotProps(id)}
            />
          </LocalizationProvider>
        )}
      </FormField>
    )
  }

  const renderBirthDateField = (label, value, onChange, required = false, errorKey = '') => {
    const name = errorKey || label
    return (
      <FormField
        key={label}
        name={name}
        label={label}
        required={required}
        error={validationErrors[errorKey]}
        hint="You must be between 18 and 65."
      >
        {({ id }) => (
          <LocalizationProvider dateAdapter={AdapterDayjs}>
            <DatePicker
              value={value ? dayjs(value) : null}
              onChange={(selected) => onChange(selected ? selected.format('YYYY-MM-DD') : '')}
              minDate={dayjs().subtract(65, 'year')}
              maxDate={dayjs().subtract(18, 'year')}
              slotProps={datePickerSlotProps(id)}
            />
          </LocalizationProvider>
        )}
      </FormField>
    )
  }

  const renderUploadField = (label, field, file, required = false, acceptTypes = '.pdf', errorKey = '', cameraCapable = false, description = '') => (
    <FileUploadField
      key={field}
      name={errorKey || `documents.${field}`}
      label={label}
      description={description}
      file={file}
      accept={acceptTypes}
      required={required}
      error={validationErrors[errorKey]}
      status={getUploadStatus(field)}
      onChange={(event) => handleDocumentInputChange(field, event)}
      cameraFirst={cameraCapable && hasCamera}
      onUseCamera={() => setShowCameraCapture(true)}
      analysis={analysisFor(field)}
    />
  )

  const renderSummaryRow = (label, value) => <SummaryRow key={label} label={label} value={value} />

  const renderSummarySection = (title, rows, stepIndex) => (
    <SummarySection key={title} title={title} stepIndex={stepIndex} onEdit={goToStep}>
      {rows}
    </SummarySection>
  )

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

  // The product's documents, in the order it lists them, each where its file lives (utils/documentSlots.js).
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

  /** The upload fields for the product's documents, or a note when it asks for none. */
  const renderProductDocuments = () =>
    product.documents.length ? (
      presentDocuments(product, activeData).map((document) =>
        document.skipped ? (
          <div key={document.slot} className="rounded-md border border-dashed bg-muted/30 px-4 py-3 text-sm">
            <p className="font-medium text-foreground">{document.label}</p>
            <p className="mt-0.5 text-muted-foreground">{document.skipped}</p>
          </div>
        ) : renderUploadField(
          document.label,
          document.slot,
          readDocument(activeData.documents, document.slot),
          document.required,
          acceptsPhotos(document.slot) ? 'application/pdf,image/*' : '.pdf',
          `documents.${document.slot}`,
          document.slot === 'passportPhoto',
          document.description
        )
      )
    ) : (
      <p className="text-sm text-muted-foreground md:col-span-2">This loan doesn’t need any documents from you.</p>
    )

  // Said on the documents step, so collateral proof isn't looked for here.
  const collateralNext =
    collateralRule !== 'none' || collateralFrom ? (
      <p className="flex items-start gap-2 rounded-md bg-accent/60 px-4 py-3 text-sm text-accent-foreground md:col-span-2">
        <Landmark className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
        <span>
          {collateralFrom ? `Loans of ${formatKwacha(collateralFrom)} or more need collateral.` : `This loan ${collateralRule === 'required' ? 'needs' : 'can take'} collateral.`} You’ll list what
          you’re pledging, and attach its proof, on the next step.
        </span>
      </p>
    ) : null

  const collateralSummaryRows = collateralItems.map((item, index) =>
    renderSummaryRow(
      `${itemLabel(item, collateralCatalog)}${collateralItems.length > 1 ? ` (${index + 1})` : ''}`,
      [item.description, Number(item.value) > 0 ? formatKwacha(item.value) : ''].filter(Boolean).join(' · ')
    )
  )

  const renderCollateralSummary = () =>
    collateralRule === 'none' ? null : renderSummarySection('Collateral', collateralSummaryRows.length ? collateralSummaryRows : [renderSummaryRow('Pledged', 'None')], 3)

  // ---------------------------------------------------------------------------
  // Steps
  // ---------------------------------------------------------------------------

  /**
   * What the applicant pledges, when the product asks: a row per item (the lender's
   * collateral item, a description, the applicant's estimate of its value) with an optional
   * proof each. Each shows what can be lent against it after its type's haircut and LTV.
   */
  const renderCollateral = () => {
    const items = acceptedItems(product, collateralCatalog)
    const groups = collateralCatalog.types.map((type) => ({ type, items: items.filter((item) => item.type === type.key) })).filter((group) => group.items.length)
    const mustCover = collateralRule === 'required' && product.collateral?.mustCover
    const pledged = collateralValue(collateralItems)
    const lending = collateralLendingValue(collateralItems, collateralCatalog)
    const required = collateralRule === 'required'
    return (
      <fieldset className="rounded-lg border bg-card p-5 shadow-soft sm:p-6">
        <legend className="sr-only">Collateral</legend>
        <div className="flex flex-wrap items-start justify-between gap-3 border-b border-border pb-4">
          <div className="flex items-start gap-3">
            <span className="grid size-9 shrink-0 place-items-center rounded-md bg-accent text-accent-foreground">
              <Landmark className="size-4" aria-hidden="true" />
            </span>
            <div>
              <h2 className="flex items-baseline gap-2 text-base font-semibold tracking-tight">
                Collateral
                <span className={required ? 'text-xs font-medium text-destructive' : 'text-xs font-normal text-muted-foreground'}>
                  {COLLATERAL_REQUIREMENTS[collateralRule]?.label.toLowerCase()}
                </span>
              </h2>
              <p className="mt-1 text-sm text-muted-foreground">
                {collateralFrom
                  ? `Loans of ${formatKwacha(collateralFrom)} or more need security. List what you are pledging and what each item is worth.`
                  : required
                    ? 'This loan needs security. List what you are pledging and what each item is worth.'
                    : 'You can pledge security for this loan. List each item and what it is worth.'}
                {mustCover ? ` Together, their lending value must reach ${formatKwacha(loanData.amount)}.` : ''}
              </p>
            </div>
          </div>
          {collateralItems.length < MAX_COLLATERAL_ITEMS ? (
            <Button type="button" variant="outline" size="sm" onClick={addCollateralItem}>
              <Plus />
              {collateralItems.length ? 'Add another item' : 'Add an item'}
            </Button>
          ) : null}
        </div>

        {validationErrors.collateral ? (
          <p id="field-collateral" tabIndex={-1} role="alert" className="mt-4 text-sm font-medium text-destructive">
            {validationErrors.collateral}
          </p>
        ) : null}

        <div className="mt-5 space-y-4">
          {collateralItems.length ? (
            collateralItems.map((item, index) => {
              const chosen = items.find((entry) => entry.code === item.code)
              return (
                <div key={index} className="rounded-md border border-border bg-secondary/40 p-4">
                  <div className="mb-4 flex items-center justify-between gap-3">
                    <Badge variant="secondary">Item {index + 1}</Badge>
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      onClick={() => removeCollateralItem(index)}
                      className="h-8 text-destructive hover:bg-destructive/10 hover:text-destructive"
                    >
                      <Trash2 />
                      Remove
                    </Button>
                  </div>
                  <div className="grid gap-5 md:grid-cols-3">
                    <FormField
                      name={`collateral.items.${index}.code`}
                      label="Collateral"
                      required
                      error={validationErrors[`collateral.items.${index}.code`]}
                      hint={chosen ? `${typeLabel(chosen.type, collateralCatalog)} · ${describeTerms(pledgeTerms(item, collateralCatalog))}` : undefined}
                    >
                      {(field) => (
                        <Select {...field} value={item.code || ''} onChange={(event) => updateCollateralItem(index, 'code', event.target.value)}>
                          <option value="">Select what you’re pledging</option>
                          {groups.map((group) => (
                            <optgroup key={group.type.key} label={group.type.label}>
                              {group.items.map((entry) => (
                                <option key={entry.code} value={entry.code}>
                                  {entry.name}
                                </option>
                              ))}
                            </optgroup>
                          ))}
                        </Select>
                      )}
                    </FormField>
                    <FormField name={`collateral.items.${index}.description`} label="Description" required error={validationErrors[`collateral.items.${index}.description`]} hint="For example make and registration, or plot number.">
                      {(field) => <Input {...field} value={item.description || ''} maxLength={200} onChange={(event) => updateCollateralItem(index, 'description', event.target.value)} />}
                    </FormField>
                    <FormField
                      name={`collateral.items.${index}.value`}
                      label="Estimated value (K)"
                      required
                      error={validationErrors[`collateral.items.${index}.value`]}
                      hint={chosen && Number(item.value) > 0 ? `Lending value ${formatKwacha(lendingValue(item, collateralCatalog))}` : undefined}
                    >
                      {(field) => <Input {...field} inputMode="numeric" value={item.value || ''} placeholder="e.g. 150000" onChange={(event) => updateCollateralItem(index, 'value', event.target.value)} />}
                    </FormField>
                    <div className="md:col-span-3">{renderCollateralProofs(index)}</div>
                  </div>
                </div>
              )
            })
          ) : (
            <p className="text-sm text-muted-foreground">{required ? 'Add at least one item.' : 'No collateral added.'}</p>
          )}
          {collateralItems.length ? (
            <p className="text-sm text-muted-foreground">
              Total pledged: <span className="font-semibold text-foreground">{formatKwacha(pledged)}</span> · lending value{' '}
              <span className="font-semibold text-foreground">{formatKwacha(lending)}</span>
              {mustCover ? ` of ${formatKwacha(loanData.amount)} needed` : ''}
            </p>
          ) : null}
        </div>
      </fieldset>
    )
  }

  /**
   * The income they typed against what their documents show (the payslip's net pay, or a
   * business's monthly bank credits): agreed, or flagged with the figure to use instead.
   * Never blocking — the officer sees the same comparison on the case.
   */
  const renderIncomeCheck = () => {
    const check = compareIncome(loanData.income, documentIncome)
    if (!check) return null
    const source = selectedLoanType === 'personal' ? 'payslip' : 'bank statements'
    return check.differs ? (
      <div role="status" className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-warning/40 bg-warning/10 px-4 py-3 text-sm md:col-span-2">
        <span>
          Your {source} {selectedLoanType === 'personal' ? 'shows' : 'show'} <span className="font-semibold">{formatKwacha(check.found)}</span>, but you entered{' '}
          <span className="font-semibold">{formatKwacha(check.stated)}</span>. An officer will compare them before deciding.
        </span>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() => {
            // Back to the document's figure (kept in step with it while it is valid).
            if (documentIncomeValid) setIncomeManual(false)
            setLoanData((prev) => ({ ...prev, income: String(Math.floor(check.found)) }))
          }}
        >
          Use {formatKwacha(Math.floor(check.found))}
        </Button>
      </div>
    ) : (
      <p className="text-sm text-success md:col-span-2">Matches your {source} ({formatKwacha(check.found)}).</p>
    )
  }

  /** What they earn (from the loan finder, or entered here): it sets what they qualify for and the largest amount. */
  const renderIncome = () => {
    const words = INCOME_LABELS[selectedLoanType]
    const source = selectedLoanType === 'personal' ? 'payslip' : 'bank statements'
    const setFigure = (field) => (event) => setLoanData((prev) => ({ ...prev, [field]: event.target.value.replace(/[^0-9]/g, '') }))
    return (
      <FieldGroup title="What you earn" description="This decides what you qualify for. We check it against your documents." icon={Wallet} columns={2}>
        {documentIncomeValid && !incomeManual ? (
          // Read from a valid payslip (or bank statements): shown, not typed.
          <div id="field-loanData.income" tabIndex={-1} className="space-y-1.5">
            <p className="text-sm font-medium text-foreground">{words.label} (K)</p>
            <p className="flex items-center gap-2 text-2xl font-bold tracking-tight text-foreground">
              {formatKwacha(Math.floor(documentIncome))}
              <span className="inline-flex items-center gap-1 rounded-full bg-success/10 px-2 py-0.5 text-xs font-medium text-success">
                <CheckCircle2 className="size-3.5" aria-hidden="true" />
                From your {source}
              </span>
            </p>
            <button
              type="button"
              onClick={() => setIncomeManual(true)}
              className="rounded text-sm font-medium text-primary underline-offset-4 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            >
              Enter a different figure
            </button>
            {validationErrors['loanData.income'] ? <p role="alert" className="text-sm font-medium text-destructive">{validationErrors['loanData.income']}</p> : null}
          </div>
        ) : (
          <FormField
            name="loanData.income"
            label={`${words.label} (K)`}
            required
            error={validationErrors['loanData.income']}
            hint={documentIncome && documentIncomeProblem && documentIncomeProblem !== 'unread' ? `We couldn’t use the figure on your ${source}: ${documentIncomeProblem} ${words.hint}` : words.hint}
          >
            {(field) => <Input {...field} inputMode="numeric" value={loanData.income || ''} placeholder="e.g. 12000" onChange={setFigure('income')} />}
          </FormField>
        )}
        <FormField name="loanData.commitments" label="Other loan repayments a month (K)" hint={settling ? 'Everything you repay on other loans today, including the ones this loan settles.' : 'What you already repay on other loans. Leave blank if none.'}>
          {(field) => <Input {...field} inputMode="numeric" value={loanData.commitments || ''} placeholder="0" onChange={setFigure('commitments')} />}
        </FormField>
        {documentIncomeValid && !incomeManual ? null : renderIncomeCheck()}
        {eligibility?.status === 'eligible' ? (
          <p className="text-sm text-foreground md:col-span-2">
            You qualify for up to <span className="font-semibold">{formatKwacha(eligibility.maxAmount)}</span>, with repayments of up to {formatKwacha(eligibility.budget)} a month.
          </p>
        ) : eligibility?.status === 'ineligible' ? (
          <p className="text-sm font-medium text-destructive md:col-span-2">{eligibility.reason}</p>
        ) : null}
      </FieldGroup>
    )
  }

  /**
   * "We'll match you": the loan type's products the applicant qualifies for, from their
   * documents (the server runs the product eligibility rules), to choose one from; with
   * what the terms are worked out on — the income the documents show, or the one they type
   * when the documents gave none — and any document the chosen product still needs.
   */
  const renderMatch = () => {
    const words = INCOME_LABELS[selectedLoanType]
    const ready = match.status === 'ready' || match.status === 'refreshing'
    const income = ready ? match.income : null
    const nameOf = (id) => offeredProducts.find((entry) => entry.id === id)?.name || id
    // A reason every loan shares (someone else's name on a payslip, say) is said once, above
    // the list, with the document to replace; each loan then shows only its own.
    const results = ready ? match.products : []
    const noneFit = ready && !results.some((result) => result.status === 'eligible')
    const shared = results.length > 1 && results.every((result) => result.reasons.length) ? results[0].reasons.filter((reason) => results.every((result) => result.reasons.includes(reason))) : []
    const problems = ready ? match.documentProblems || [] : []
    // Only the loans open to them are listed: those they qualify for, those held back only by a
    // document they may continue past, and those still waiting on their income figure.
    const open = results.filter((result) => result.status !== 'ineligible' || result.canContinue)
    const setFigure = (field) => (event) => setLoanData((prev) => ({ ...prev, [field]: event.target.value.replace(/[^0-9]/g, '') }))
    return (
      <>
        <FieldGroup
          title={choosingProduct ? 'The loans you qualify for' : 'Your matched loan'}
          description={choosingProduct ? 'Worked out from the documents you uploaded and your answers. Choose one to set the amount and tenure.' : 'You can still switch to another loan you qualify for.'}
          icon={Wallet}
          columns={2}
        >
          {income?.source === 'documents' ? (
            <p className="text-sm text-foreground md:col-span-2">
              {words.label} from your {selectedLoanType === 'personal' ? 'payslips' : 'bank statements'}: <span className="font-semibold">{formatKwacha(income.income)}</span>
            </p>
          ) : (
            <FormField
              name="loanData.statedIncome"
              label={`${words.label} (K)`}
              required
              error={validationErrors['loanData.income']}
              hint={ready ? `We couldn’t read it from your documents, so we’ll use this and check it later. ${words.hint}` : words.hint}
            >
              {(field) => <Input {...field} inputMode="numeric" value={loanData.statedIncome || ''} placeholder="e.g. 12000" onChange={setFigure('statedIncome')} />}
            </FormField>
          )}
          <FormField name="loanData.commitments" label="Other loan repayments a month (K)" hint="What you already repay on other loans. Leave blank if none.">
            {(field) => <Input {...field} inputMode="numeric" value={loanData.commitments || ''} placeholder="0" onChange={setFigure('commitments')} />}
          </FormField>

          <div className="space-y-2 md:col-span-2" aria-live="polite">
            {validationErrors['loanData.product'] ? (
              <p id="field-loanData.product" tabIndex={-1} role="alert" className="text-sm font-medium text-destructive">
                {validationErrors['loanData.product']}
              </p>
            ) : null}
            {match.status === 'loading' || match.status === 'idle' ? (
              <p className="text-sm text-muted-foreground">Checking which loans you qualify for…</p>
            ) : match.status === 'error' ? (
              <p className="text-sm text-destructive">{match.message}</p>
            ) : (
              <>
                {noneFit || shared.length || problems.length ? (
                  <div className="space-y-2 rounded-md border border-warning/40 bg-warning/10 p-3 text-sm">
                    <p className="font-medium text-foreground">{noneFit ? 'None of our loans fit yet' : 'Worth putting right'}</p>
                    {noneFit && results.some((result) => result.canContinue) ? (
                      <p className="text-muted-foreground">Replace the document below, or choose “Continue anyway” on a loan: an officer will look at the issue before deciding.</p>
                    ) : null}
                    {shared.length ? (
                      <ul className="list-disc space-y-0.5 pl-5 text-foreground">
                        {shared.map((reason) => (
                          <li key={reason}>{reason}</li>
                        ))}
                      </ul>
                    ) : null}
                    {problems.length ? (
                      <ul className="space-y-1">
                        {problems.map((entry) => (
                          <li key={entry.slot}>
                            <span className="font-medium text-foreground">{entry.label}:</span> <span className="text-muted-foreground">{entry.problems.join(' ')}</span>
                          </li>
                        ))}
                      </ul>
                    ) : null}
                    {problems.length ? (
                      <Button type="button" variant="outline" size="sm" onClick={() => goToStep(stepAt('documents'))}>
                        Replace {problems.length === 1 ? 'the document' : 'the documents'}
                      </Button>
                    ) : noneFit ? (
                      <Button type="button" variant="outline" size="sm" onClick={() => goToStep(0)}>
                        Check your answers
                      </Button>
                    ) : null}
                  </div>
                ) : null}
                {open.length ? null : <p className="text-sm text-muted-foreground">None of our loans are open to you on these figures yet.</p>}
                <ul className={open.length ? 'divide-y rounded-md border' : 'hidden'}>
                  {open.map((result) => {
                    const chosen = !choosingProduct && result.id === product.id
                    return (
                      <li key={result.id} className={chosen ? 'bg-primary/5 p-3' : 'p-3'}>
                        <div className="flex flex-wrap items-start justify-between gap-3">
                          <div className="min-w-0">
                            <p className="font-medium text-foreground">{nameOf(result.id)}</p>
                            {result.status === 'eligible' ? (
                              <p className="text-sm text-success">
                                You qualify for up to {formatKwacha(result.maxAmount)}, repaying up to {formatKwacha(result.budget)} a month.
                              </p>
                            ) : result.status === 'ineligible' ? (
                              <p className="text-sm text-muted-foreground">{result.reasons.filter((reason) => !shared.includes(reason)).join(' ') || 'See above.'}</p>
                            ) : (
                              <p className="text-sm text-muted-foreground">Enter your {words.short} to check this one.</p>
                            )}
                            {result.unchecked.length ? <p className="mt-0.5 text-xs text-muted-foreground">Checked later: {result.unchecked.join('; ')}.</p> : null}
                          </div>
                          {result.status === 'eligible' ? (
                            <Button type="button" size="sm" variant={chosen ? 'secondary' : 'default'} disabled={chosen} onClick={() => onChooseProduct(result.id)}>
                              {chosen ? 'Chosen' : 'Choose'}
                            </Button>
                          ) : result.canContinue ? (
                            <div className="flex flex-col items-end gap-1">
                              <Button
                                type="button"
                                size="sm"
                                variant={chosen ? 'secondary' : 'outline'}
                                disabled={chosen}
                                onClick={() => onChooseProduct(result.id, { acceptDocumentIssues: true })}
                              >
                                {chosen ? 'Chosen' : 'Continue anyway'}
                              </Button>
                              <span className="max-w-[14rem] text-right text-xs text-muted-foreground">Up to {formatKwacha(result.maxAmount)}. An officer reviews the document issue first.</span>
                            </div>
                          ) : null}
                        </div>
                      </li>
                    )
                  })}
                </ul>
              </>
            )}
          </div>
        </FieldGroup>

        {missingDocuments.length ? (
          <div id="field-documents.missing" tabIndex={-1} className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-warning/40 bg-warning/10 px-4 py-3 text-sm">
            <span>
              The {product.name} also needs: <span className="font-medium">{missingDocuments.map((document) => document.label).join(', ')}</span>.
            </span>
            <Button type="button" variant="outline" size="sm" onClick={() => goToStep(stepAt('documents'))}>
              Add {missingDocuments.length === 1 ? 'it' : 'them'}
            </Button>
          </div>
        ) : null}
      </>
    )
  }

  /**
   * A pledged item's proof files: as many PDFs and photos as it takes (title deed, white
   * book, valuation, photos of the asset), each checked on its own and verified by the
   * lender's legal officer. Optional.
   */
  const renderCollateralProofs = (index) => {
    const proofs = collateralProofs(activeData.documents, index)
    const error = validationErrors[`documents.collateral.${index}`]
    const inputId = `collateral-proofs-${index}`
    return (
      <div className="space-y-2" id={`field-documents.collateral.${index}`} tabIndex={-1}>
        <div>
          <p className="text-sm font-medium text-foreground">
            Proof of ownership or value <span className="font-normal text-muted-foreground">(optional)</span>
          </p>
          <p className="text-xs text-muted-foreground">Add every document and photo that shows it is yours and what it is worth: a title deed, white book, valuation, invoice, photos. PDFs or photos.</p>
        </div>
        {proofs.length ? (
          <ul className="divide-y rounded-md border bg-card">
            {proofs.map(({ slot, file }, position) => {
              const check = analysisFor(slot)
              return (
                <li key={slot} className="flex flex-wrap items-center gap-3 px-3 py-2 text-sm">
                  <FileText className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-foreground">{file.name}</span>
                    <span className="block text-xs text-muted-foreground">
                      {check?.status === 'analyzing' ? (
                        <span className="inline-flex items-center gap-1">
                          <Loader2 className="size-3 animate-spin" aria-hidden="true" />
                          Checking…
                        </span>
                      ) : check?.notes?.length ? (
                        check.notes.map((note) => note.message || note).join(' ')
                      ) : (
                        `${Math.max(1, Math.round(file.size / 1024))} KB`
                      )}
                    </span>
                  </span>
                  <Button type="button" variant="ghost" size="sm" className="h-8" onClick={() => setPreviewAttachment({ label: `Collateral ${index + 1} proof ${position + 1}`, file })}>
                    <Eye />
                    View
                  </Button>
                  <Button type="button" variant="ghost" size="sm" className="h-8 text-destructive hover:bg-destructive/10 hover:text-destructive" onClick={() => removeCollateralProofFile(slot)} aria-label={`Remove ${file.name}`}>
                    <Trash2 />
                  </Button>
                </li>
              )
            })}
          </ul>
        ) : null}
        <label
          htmlFor={inputId}
          className="inline-flex cursor-pointer items-center gap-2 rounded-md border border-dashed border-input px-3 py-2 text-sm font-medium text-foreground hover:bg-muted/40 focus-within:ring-2 focus-within:ring-ring"
        >
          <Paperclip className="size-4" aria-hidden="true" />
          {proofs.length ? 'Add more files' : 'Add files'}
          <input id={inputId} type="file" multiple accept="application/pdf,image/*" className="sr-only" onChange={(event) => addCollateralProofs(index, event)} />
        </label>
        {error ? (
          <p role="alert" className="text-sm text-destructive">
            {error}
          </p>
        ) : null}
      </div>
    )
  }

  /** The guarantors the product asks for: a row each (name, NRC, phone, relationship, address), up to MAX_GUARANTORS. */
  const renderGuarantors = () => {
    const people = activeData.guarantors || []
    const required = product.guarantors?.requirement === 'required'
    const field = (index, key, label, props = {}) => (
      <FormField name={`guarantors.${index}.${key}`} label={label} required={key !== 'email'} error={validationErrors[`guarantors.${index}.${key}`]} hint={props.hint}>
        {(input) => <Input {...input} value={people[index]?.[key] || ''} placeholder={props.placeholder} inputMode={props.inputMode} onChange={(event) => updateGuarantor(index, key, event.target.value)} />}
      </FormField>
    )
    return (
      <fieldset className="rounded-lg border bg-card p-5 shadow-soft sm:p-6">
        <legend className="sr-only">Guarantors</legend>
        <div className="flex flex-wrap items-start justify-between gap-3 border-b border-border pb-4">
          <div className="flex items-start gap-3">
            <span className="grid size-9 shrink-0 place-items-center rounded-md bg-accent text-accent-foreground">
              <Users className="size-4" aria-hidden="true" />
            </span>
            <div>
              <h2 className="flex items-baseline gap-2 text-base font-semibold tracking-tight">
                Guarantors
                <span className={required ? 'text-xs font-medium text-destructive' : 'text-xs font-normal text-muted-foreground'}>{GUARANTOR_REQUIREMENTS[product.guarantors.requirement].label.toLowerCase()}</span>
              </h2>
              <p className="mt-1 text-sm text-muted-foreground">Someone who agrees to repay the loan if you can’t. We may contact them before we decide.</p>
            </div>
          </div>
          {people.length < MAX_GUARANTORS ? (
            <Button type="button" variant="outline" size="sm" onClick={addGuarantor}>
              <Plus />
              {people.length ? 'Add another guarantor' : 'Add a guarantor'}
            </Button>
          ) : null}
        </div>
        {validationErrors.guarantors ? (
          <p id="field-guarantors" tabIndex={-1} role="alert" className="mt-4 text-sm font-medium text-destructive">
            {validationErrors.guarantors}
          </p>
        ) : null}
        <div className="mt-5 space-y-4">
          {people.length ? (
            people.map((_, index) => (
              <div key={index} className="rounded-md border border-border bg-secondary/40 p-4">
                <div className="mb-4 flex items-center justify-between gap-3">
                  <Badge variant="secondary">Guarantor {index + 1}</Badge>
                  <Button type="button" variant="ghost" size="sm" onClick={() => removeGuarantor(index)} className="h-8 text-destructive hover:bg-destructive/10 hover:text-destructive">
                    <Trash2 />
                    Remove
                  </Button>
                </div>
                <div className="grid gap-5 md:grid-cols-2">
                  {field(index, 'name', 'Full name')}
                  {field(index, 'nrc', 'NRC', { placeholder: '123456/78/9' })}
                  {field(index, 'phone', 'Phone', { placeholder: '971234567', inputMode: 'numeric' })}
                  {field(index, 'email', 'Email (optional)')}
                  <FormField name={`guarantors.${index}.relationship`} label="How they know you" required error={validationErrors[`guarantors.${index}.relationship`]}>
                    {(input) => (
                      <Select {...input} value={people[index]?.relationship || ''} onChange={(event) => updateGuarantor(index, 'relationship', event.target.value)}>
                        <option value="">Choose…</option>
                        {RELATIONSHIPS.map((relationship) => (
                          <option key={relationship} value={relationship}>
                            {relationship}
                          </option>
                        ))}
                      </Select>
                    )}
                  </FormField>
                  {field(index, 'address', 'Where they live')}
                </div>
              </div>
            ))
          ) : (
            <p className="text-sm text-muted-foreground">{required ? 'Add at least one guarantor.' : 'No guarantor added.'}</p>
          )}
        </div>
      </fieldset>
    )
  }

  const renderGuarantorSummary = () =>
    asksForGuarantors(product)
      ? renderSummarySection(
          'Guarantors',
          guarantorsOf(activeData).length
            ? guarantorsOf(activeData).map((person, index) => renderSummaryRow(`Guarantor ${index + 1}`, [person.name, person.nrc, person.relationship].filter(Boolean).join(' · ')))
            : [renderSummaryRow('Named', 'None')],
          3
        )
      : null

  /**
   * The Loan type step: the loans of this form, by loan type, and each type's "we'll match
   * you" application. The next step asks for the documents of the loan chosen here.
   */
  const renderLoanType = () => (
    <div className="grid gap-6">
      {renderLoanChoice()}
      {purposeActions ? (
        <LoanPurpose
          catalog={purposeCatalog}
          purpose={purpose}
          product={product}
          documents={activeData.documents}
          ownLoans={ownLoans}
          errors={validationErrors}
          getUploadStatus={getUploadStatus}
          actions={purposeActions}
        />
      ) : null}
    </div>
  )

  const renderLoanChoice = () => {
    // Picked on the landing page: that loan to confirm, and the rest only if they ask.
    if (confirmChosenProduct && products.some((entry) => entry.id === product.id)) return renderChosenProduct()
    const types = loanTypes.filter((type) => type.form === selectedLoanType && products.some((entry) => !entry.matching && entry.loanType === type.key))
    const card = (option, body) => {
      const chosen = option.id === product.id
      return (
        <button
          key={option.id}
          type="button"
          role="radio"
          aria-checked={chosen}
          onClick={() => onSelectProduct(option.id)}
          className={cn(
            'flex h-full flex-col gap-1 rounded-lg border bg-card p-4 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring',
            option.matching && 'border-dashed',
            chosen ? 'border-primary ring-1 ring-primary' : 'hover:bg-muted/40'
          )}
        >
          {body}
        </button>
      )
    }
    return (
      <div className="grid gap-6">
        {types.map((type) => {
          const options = products.filter((entry) => !entry.matching && entry.loanType === type.key)
          const matcher = products.find((entry) => entry.matching && entry.loanType === type.key)
          return (
            <FieldGroup key={type.key} title={type.label} description="Choose the loan you are applying for. The next step asks for the documents it needs." icon={Wallet} columns={2}>
              <div role="radiogroup" aria-label={type.label} className="grid gap-3 md:col-span-2 md:grid-cols-2">
                {options.map((option) => {
                  const required = (option.documents || []).filter((document) => document.required).length
                  return card(
                    option,
                    <>
                      <span className="flex items-start justify-between gap-2">
                        <span className="font-semibold text-foreground">{option.name}</span>
                        {option.id === product.id ? <CheckCircle2 className="size-5 shrink-0 text-primary" aria-hidden="true" /> : null}
                      </span>
                      <span className="text-xs font-medium uppercase tracking-wide text-muted-foreground">{subcategoryOf(option, loanTypes)?.label}</span>
                      {isMouProduct(option) ? <MouBadge partnerName={option.preApproval.partnerName} className="self-start" /> : null}
                      {option.description ? <span className="text-sm text-muted-foreground">{option.description}</span> : null}
                      <span className="mt-2 text-sm text-foreground">
                        {formatKwacha(option.minAmount)} – {formatKwacha(option.maxAmount)} · {option.minTenure} to {option.maxTenure} months
                      </span>
                      <span className="text-xs text-muted-foreground">
                        Interest {describeInterest(option)} · {required} {required === 1 ? 'document' : 'documents'} to upload
                      </span>
                    </>
                  )
                })}
                {matcher
                  ? card(
                      matcher,
                      <>
                        <span className="flex items-start justify-between gap-2">
                          <span className="flex items-center gap-2 font-semibold text-foreground">
                            <FileSearch className="size-4 text-primary" aria-hidden="true" />
                            Not sure which? We’ll match you
                          </span>
                          {matcher.id === product.id ? <CheckCircle2 className="size-5 shrink-0 text-primary" aria-hidden="true" /> : null}
                        </span>
                        <span className="text-sm text-muted-foreground">
                          Upload your documents and we show the {type.label.toLowerCase()} they qualify you for, so you can choose one.
                        </span>
                      </>
                    )
                  : null}
              </div>
            </FieldGroup>
          )
        })}
      </div>
    )
  }

  /** The loan picked on the landing page, to confirm before the documents it needs; "See other loans" lists them all. */
  const renderChosenProduct = () => {
    const required = (product.documents || []).filter((document) => document.required).length
    return (
      <FieldGroup title="Your loan" description="You chose this loan on our website. The next step asks for the documents it needs." icon={Wallet} columns={2}>
        <div className="flex flex-col gap-4 rounded-lg border border-primary bg-card p-5 ring-1 ring-primary md:col-span-2 sm:flex-row sm:items-start sm:justify-between">
          <div className="min-w-0 space-y-1.5">
            <p className="flex flex-wrap items-center gap-2">
              <CheckCircle2 className="size-5 shrink-0 text-primary" aria-hidden="true" />
              <span className="text-lg font-semibold text-foreground">{product.matching ? 'We’ll match you to a loan' : product.name}</span>
              {isMouProduct(product) ? <MouBadge partnerName={product.preApproval.partnerName} /> : null}
            </p>
            {!product.matching ? <p className="text-xs font-medium uppercase tracking-wide text-muted-foreground">{subcategoryOf(product, loanTypes)?.label}</p> : null}
            {product.description ? <p className="text-sm text-muted-foreground">{product.description}</p> : null}
            {!product.matching ? (
              <>
                <p className="pt-1 text-sm text-foreground">
                  {formatKwacha(product.minAmount)} – {formatKwacha(product.maxAmount)} · {product.minTenure} to {product.maxTenure} months
                </p>
                <p className="text-xs text-muted-foreground">
                  Interest {describeInterest(product)} · {required} {required === 1 ? 'document' : 'documents'} to upload
                </p>
              </>
            ) : null}
          </div>
          <Button type="button" variant="outline" size="sm" className="shrink-0 self-start" onClick={onExploreProducts}>
            See other loans
          </Button>
        </div>
      </FieldGroup>
    )
  }

  /**
   * A loan chosen on the Loan type step, checked against the documents uploaded (the server's
   * product eligibility rules, as for "we'll match you"). When they rule it out, the loans of
   * its type the documents do qualify them for are offered instead. Never blocking: the
   * officer sees the same checks on the case.
   */
  const renderDocumentCheck = () => {
    const ready = match.status === 'ready' || match.status === 'refreshing'
    if (match.status === 'loading') return <p className="text-sm text-muted-foreground">Checking your documents against this loan…</p>
    if (!ready) return null
    const own = match.products.find((result) => result.id === product.id)
    if (!own || own.status === 'unknown') return null
    const nameOf = (id) => products.find((entry) => entry.id === id)?.name || id
    if (own.status === 'eligible') {
      return (
        <p role="status" className="flex items-start gap-2 rounded-md bg-success/10 px-4 py-3 text-sm text-foreground">
          <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-success" aria-hidden="true" />
          <span>
            Your documents qualify you for the {product.name}, up to <span className="font-semibold">{formatKwacha(own.maxAmount)}</span>.
          </span>
        </p>
      )
    }
    const alternatives = match.products.filter((result) => result.id !== product.id && result.status === 'eligible')
    const problems = match.documentProblems || []
    return (
      <div role="status" className="space-y-3 rounded-lg border border-warning/40 bg-warning/10 p-4 text-sm">
        <div>
          <p className="font-semibold text-foreground">Your documents don’t meet the {product.name}’s requirements</p>
          {own.reasons.length ? (
            <ul className="mt-1 list-disc space-y-0.5 pl-5 text-foreground">
              {own.reasons.map((reason) => (
                <li key={reason}>{reason}</li>
              ))}
            </ul>
          ) : null}
        </div>
        {problems.length ? (
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-muted-foreground">
              {problems.map((entry) => `${entry.label}: ${entry.problems.join(' ')}`).join(' ')}
            </span>
            <Button type="button" variant="outline" size="sm" onClick={() => goToStep(stepAt('documents'))}>
              Replace {problems.length === 1 ? 'the document' : 'the documents'}
            </Button>
          </div>
        ) : null}
        {alternatives.length ? (
          <div>
            <p className="font-medium text-foreground">Based on your documents, you qualify for:</p>
            <ul className="mt-2 divide-y rounded-md border bg-card">
              {alternatives.map((result) => (
                <li key={result.id} className="flex flex-wrap items-center justify-between gap-3 p-3">
                  <span>
                    <span className="block font-medium text-foreground">{nameOf(result.id)}</span>
                    <span className="block text-success">
                      Up to {formatKwacha(result.maxAmount)}, repaying up to {formatKwacha(result.budget)} a month.
                    </span>
                  </span>
                  <Button type="button" size="sm" onClick={() => onChooseProduct(result.id)}>
                    Switch to this loan
                  </Button>
                </li>
              ))}
            </ul>
          </div>
        ) : (
          <p className="text-muted-foreground">None of our other loans of this type fit your documents either. You can still apply: an officer will look at it.</p>
        )}
      </div>
    )
  }

  const renderLoanTerms = () => (
    // Three blocks: what they earn, then the loan and its repayments, then collateral and
    // guarantors. Wide screens put the loan beside the other two; narrow ones stack them in
    // that order, so the amount is chosen before the collateral it decides.
    <div className={choosingProduct ? 'grid gap-6' : 'grid gap-6 xl:grid-cols-[1.35fr_1fr] xl:grid-rows-[auto_1fr]'}>
      <div className="grid content-start gap-6">
        {matchType ? renderMatch() : (
          <>
            {renderDocumentCheck()}
            {renderIncome()}
          </>
        )}
      </div>

      {choosingProduct ? null : (
        <div className="grid content-start gap-6 xl:col-start-2 xl:row-span-2 xl:row-start-1">
          <FieldGroup title="Choose your loan" description="Drag the slider or type an exact amount." icon={Wallet} columns={2}>
            <div className="md:col-span-2">
              <p className="text-sm text-muted-foreground">Loan amount</p>
              <p className="mt-1 text-4xl font-bold tracking-tight text-foreground">
                K{loanData.amount.toLocaleString()}
              </p>
              <input
                type="range"
                min={minAmount}
                max={maxAmount}
                step="100"
                value={loanData.amount}
                onChange={(event) => setLoanData((prev) => ({ ...prev, amount: Number(event.target.value) }))}
                aria-label="Loan amount"
                className="mt-5 w-full accent-primary"
              />
              <div className="mt-2 flex justify-between text-xs font-medium text-muted-foreground">
                <span>K{minAmount.toLocaleString()}</span>
                <span>K{maxAmount.toLocaleString()}</span>
              </div>
            </div>

            {renderField('Enter amount', loanData.amount, (value) => {
              const amount = Number(value.replace(/[^0-9]/g, '') || 0)
              const constrained = Math.min(Math.max(amount, minAmount), maxAmount)
              setLoanData((prev) => ({ ...prev, amount: constrained }))
            }, 'number', `Between ${minAmount} and ${maxAmount}`, { min: minAmount, max: maxAmount }, true)}

            {renderField('Tenure (months)', loanData.tenure, (value) => {
              const tenure = Number(value)
              if (tenure >= minTenure && tenure <= maxTenure) {
                setLoanData((prev) => ({ ...prev, tenure }))
              }
            }, 'number', `${minTenure} to ${maxTenure}`, { min: minTenure, max: maxTenure }, true)}
          </FieldGroup>

          <div className="rounded-lg border bg-card p-6 shadow-soft">
            <div className="flex items-center gap-3 border-b border-border pb-4">
              <span className="grid size-9 shrink-0 place-items-center rounded-md bg-accent text-accent-foreground">
                <Calculator className="size-4" aria-hidden="true" />
              </span>
              <h2 className="text-base font-semibold tracking-tight">Repayment summary</h2>
            </div>

            <div className="mt-5 rounded-md bg-secondary/60 p-4 text-center">
              <p className="text-xs font-semibold uppercase tracking-[0.12em] text-muted-foreground">
                Monthly repayment
              </p>
              <p className="mt-1.5 text-3xl font-bold tracking-tight text-foreground">
                K{monthlyRepayment.toFixed(2)}
              </p>
            </div>

            <dl className="mt-5 space-y-0.5">
              <SummaryRow label="Loan amount" value={`K${loanData.amount.toLocaleString()}`} />
              <SummaryRow label="Tenure" value={`${loanData.tenure} months`} />
              <SummaryRow label={interestLabel} value={`K${price.interest.toFixed(2)}`} />
              <SummaryRow label="Facility fee" value={`K${price.fee.toFixed(2)}`} />
            </dl>

            <div className="mt-5 flex items-center justify-between gap-4 rounded-md bg-primary px-4 py-3.5 text-primary-foreground">
              <span className="text-sm font-semibold">Total repayable</span>
              <span className="text-lg font-bold tabular-nums">K{totalRepayable.toFixed(2)}</span>
            </div>
          </div>

          {settling ? (
            <div id="field-purpose-estimate" tabIndex={-1}>
              <LoanEstimate estimate={estimate} amount={loanData.amount} minimum={minAmount} maximum={maxAmount} onAmount={(amount) => setLoanData((prev) => ({ ...prev, amount }))} />
            </div>
          ) : null}
        </div>
      )}

      {choosingProduct ? null : (
        <div className="grid content-start gap-6 xl:col-start-1 xl:row-start-2">
          {collateralRule !== 'none' ? (
            renderCollateral()
          ) : collateralFrom ? (
            <p className="flex items-start gap-2 rounded-md bg-accent/60 px-4 py-3 text-sm text-accent-foreground">
              <Landmark className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
              <span>No collateral is needed for this amount. Loans of {formatKwacha(collateralFrom)} or more need it.</span>
            </p>
          ) : null}
          {asksForGuarantors(product) ? renderGuarantors() : null}
        </div>
      )}
    </div>
  )

  const overviewIntro = (
    <>
      <div className="flex flex-wrap items-center justify-between gap-3 print:hidden">
        <p className="text-sm text-muted-foreground">
          Please review your details below before submitting. Use Edit to change a section, or Preview to check an
          attachment.
        </p>
        <Button type="button" variant="outline" size="sm" onClick={() => window.print()}>
          <Printer />
          Print / Save as PDF
        </Button>
      </div>
      <SubmitConsents
        partnerName={product.preApproval?.enabled ? product.preApproval.partnerName || 'your employer' : null}
        allowCrb={allowCrb}
        onAllowCrb={setAllowCrb}
        crbEnabled={crb ? crb.enabled : CRB_ENABLED}
        crbAskConsent={crb ? crb.askConsent : true}
        assistedBy={assistedBy}
        customerEmail={applicantEmail}
        consentCode={consentCode}
        onConsentCode={setConsentCode}
        consentCodeState={consentCodeState}
        onSendConsentCode={sendConsentCode}
        consentCodeRequired={consentCodeRequired}
        agentConfirmed={agentConfirmed}
        onAgentConfirmed={onAgentConfirmed}
      />
      <PrescreenGuidance
        status={prescreenView.status}
        guidance={prescreen.result?.applicantGuidance}
        message={prescreenView.status === 'error' ? aiFailureMessage(prescreenView.reason) : undefined}
        onRetry={prescreenView.status === 'error' && isRetryableAiFailure(prescreenView.reason) ? retryPrescreen : undefined}
      />
    </>
  )

  const generatedOn = dayjs().format('D MMMM YYYY')

  const purposeSummary =
    purposeType(purpose) === NORMAL ? null : (
      <PurposeSummary catalog={purposeCatalog} purpose={purpose} ownLoans={ownLoans.loans} estimate={estimate} stepIndex={stepAt('loan-type')} onEdit={goToStep} />
    )

  const renderPersonalOverview = () => (
    <div className="grid gap-6">
      {overviewIntro}
      <ApplicationSummary loanTypeLabel={product.name} generatedOn={generatedOn}>
        <div className="grid gap-5 pt-5">
          <SummaryHighlights items={summaryHighlights} />
          {renderSummarySection('Personal information', [
          renderSummaryRow('Full name', [personalData.personalInfo.firstName, personalData.personalInfo.middleName, personalData.personalInfo.surname].filter(Boolean).join(' ')),
          renderSummaryRow('Phone', personalData.personalInfo.phone),
          renderSummaryRow('Email', personalData.personalInfo.email),
          isZambianApplicant ? renderSummaryRow('NRC', personalData.personalInfo.nrc) : renderSummaryRow('Passport number', personalData.personalInfo.passportNumber),
          renderSummaryRow('Gender', personalData.personalInfo.gender),
          renderSummaryRow('Marital status', personalData.personalInfo.maritalStatus),
          renderSummaryRow('Birth date', personalData.personalInfo.birthDate),
        ], 0)}
          {renderSummarySection('Residence & Employment', [
          renderSummaryRow('Residential address', personalData.employmentInfo.residentialAddress),
          renderSummaryRow('Occupation', personalData.employmentInfo.occupation),
          employerField(personalData.employmentInfo.occupation) ? renderSummaryRow(employerField(personalData.employmentInfo.occupation).label, personalData.employmentInfo.employerName) : null,
          renderSummaryRow('Nationality', personalData.employmentInfo.nationality),
          renderSummaryRow('Principal objective of loan', personalData.employmentInfo.principalObjectiveOfLoan),
          renderSummaryRow('Next of kin', personalData.employmentInfo.nextOfKinName),
          renderSummaryRow('Next of kin phone', personalData.employmentInfo.nextOfKinPhone),
          renderSummaryRow('Next of kin email', personalData.employmentInfo.nextOfKinEmail),
          renderSummaryRow('Relationship', personalData.employmentInfo.nextOfKinRelationship),
        ], 1)}

          <SummarySection title="Documents" stepIndex={stepAt('documents')} onEdit={goToStep} plain>
            <AttachmentList attachments={personalAttachments} onPreview={setPreviewAttachment} />
          </SummarySection>

          {purposeSummary}
          {renderSummarySection('Loan terms', loanTermRows, stepAt('loan-terms'))}
          {renderCollateralSummary()}
          {renderGuarantorSummary()}
        </div>
      </ApplicationSummary>
    </div>
  )

  const renderBusinessOverview = () => (
    <div className="grid gap-6">
      {overviewIntro}
      <ApplicationSummary loanTypeLabel={product.name} generatedOn={generatedOn}>
        <div className="grid gap-5 pt-5">
          <SummaryHighlights items={summaryHighlights} />
          {renderSummarySection('Business information', [
            renderSummaryRow('Company name', businessData.businessInfo.companyName),
            renderSummaryRow('TPIN', businessData.businessInfo.tpin),
            renderSummaryRow('Type of business', businessData.businessInfo.businessType),
            renderSummaryRow('Established date', businessData.businessInfo.establishedDate),
            renderSummaryRow('Nature of business', businessData.businessInfo.natureOfBusiness),
            renderSummaryRow('Registered office', businessData.businessInfo.registeredOffice),
            renderSummaryRow('Purpose of loan', businessData.businessInfo.purposeOfLoan),
          ], 0)}
          {renderSummarySection('Applicant', [
            renderSummaryRow('Full name', [businessData.directorInfo.applicantFirstName, businessData.directorInfo.applicantMiddleName, businessData.directorInfo.applicantLastName].filter(Boolean).join(' ')),
            renderSummaryRow('Phone', businessData.directorInfo.applicantPhone),
            renderSummaryRow('Email', businessData.directorInfo.applicantEmail),
            idField(businessData.directorInfo.applicantNationality).kind === 'nrc' ? renderSummaryRow('NRC', businessData.directorInfo.applicantNrc) : renderSummaryRow('Passport number', businessData.directorInfo.applicantPassportNumber),
            renderSummaryRow('Gender', businessData.directorInfo.applicantGender),
            renderSummaryRow('Marital status', businessData.directorInfo.applicantMaritalStatus),
            renderSummaryRow('Birth date', businessData.directorInfo.applicantBirthDate),
            renderSummaryRow('Address', businessData.directorInfo.applicantAddress),
            renderSummaryRow('Position', positionLabel(businessData.directorInfo)),
            renderSummaryRow('Nationality', businessData.directorInfo.applicantNationality),
          ], 1)}
          {renderSummarySection(
            people.many,
            businessData.directorInfo.directors.flatMap((director, index) => [
              renderSummaryRow(`${people.one} ${index + 1} name`, director.name),
              renderSummaryRow(`${people.one} ${index + 1} phone`, director.phone),
              renderSummaryRow(`${people.one} ${index + 1} email`, director.email),
              renderSummaryRow(`${people.one} ${index + 1} NRC`, director.nrc),
            ]),
            1
          )}

          <SummarySection title="Documents" stepIndex={stepAt('documents')} onEdit={goToStep} plain>
            <AttachmentList attachments={businessAttachments} onPreview={setPreviewAttachment} />
          </SummarySection>

          {purposeSummary}
          {renderSummarySection('Loan terms', loanTermRows, stepAt('loan-terms'))}
          {renderCollateralSummary()}
          {renderGuarantorSummary()}
        </div>
      </ApplicationSummary>
    </div>
  )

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
