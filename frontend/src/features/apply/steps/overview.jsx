import { Printer } from 'lucide-react'
import dayjs from 'dayjs'
import { aiFailureMessage, isRetryableAiFailure } from '../api/aiApi'
import { itemLabel } from '@/domain/collateral'
import { formatKwacha } from '@/domain/loanProducts'
import { asksForGuarantors, guarantorsOf } from '@/domain/guarantors'
import { employerField, idField, positionLabel } from '@/domain/applicantRules'
import { Button } from '@/shared/ui/button'
import { ApplicationSummary, AttachmentList, SummaryHighlights, SummarySection } from '../components/ApplicationSummary'
import { PrescreenGuidance } from '../components/PrescreenGuidance'
import { SubmitConsents } from '../components/SubmitConsents'
import { CRB_ENABLED } from '../formDefaults'
import { PurposeSummary } from '../components/LoanEstimate'
import { NORMAL, purposeType } from '@/domain/loanPurposes'

/**
 * The Overview step: the summary of the application, its consents and the AI guidance.
 * Moved verbatim out of WizardStep (WizardSteps.jsx): ctx holds what it read there.
 */
export function makeOverview(ctx) {
  const {
    allowCrb, crb, applicantEmail, assistedBy, businessData, collateralCatalog, consentCode, consentCodeState, stepAt, goToStep, personalData,
    prescreen, prescreenView, product, retryPrescreen, sendConsentCode, setAllowCrb, setConsentCode, setPreviewAttachment, consentCodeRequired,
    agentConfirmed, onAgentConfirmed, renderSummaryRow, renderSummarySection, summaryHighlights, loanTermRows, activeData, collateralRule, people,
    isZambianApplicant, collateralItems, personalAttachments, businessAttachments, purposeCatalog, purpose, ownLoans, estimate,
  } = ctx

  const collateralSummaryRows = collateralItems.map((item, index) =>
    renderSummaryRow(
      `${itemLabel(item, collateralCatalog)}${collateralItems.length > 1 ? ` (${index + 1})` : ''}`,
      [item.description, Number(item.value) > 0 ? formatKwacha(item.value) : ''].filter(Boolean).join(' · ')
    )
  )

  const renderCollateralSummary = () =>
    collateralRule === 'none' ? null : renderSummarySection('Collateral', collateralSummaryRows.length ? collateralSummaryRows : [renderSummaryRow('Pledged', 'None')], 3)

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

  return { renderPersonalOverview, renderBusinessOverview }
}
