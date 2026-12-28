import React, { Suspense, lazy } from 'react'
import { ArrowLeft, ArrowRight, Loader2, LogOut, Send } from 'lucide-react'
import TermsModal from '../components/TermsModal'
import SuccessModal from '../components/SuccessModal'
// The face-detection model is large; it loads only when someone opens the camera.
const FaceCaptureCamera = lazy(() => import('../components/FaceCaptureCamera').then((module) => ({ default: module.FaceCaptureCamera })))
import footerLogo from '@/assets/izyane-black.svg'
import { clearAssistedFlag } from '@/shared/lib/assisted'
import { Button } from '@/shared/ui/button'
import { Badge } from '@/shared/ui/badge'
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/shared/ui/dialog'
import { StepProgress } from '../components/StepProgress'
import { ErrorSummary } from '../components/ErrorSummary'
import { DocumentPreviewDialog } from '../components/DocumentPreviewDialog'
import { WizardStep } from '../steps/WizardSteps'
import { DraftContactConsent } from '../components/DraftContactConsent'
import { ConfirmItsYou, VerifyContactDialog } from '../components/VerifyContactDialog'
import { fillForm } from '@/domain/kyc'
import { AgentCustomerLookup } from '../components/AgentCustomerLookup'
import { AssistingAs } from '../components/AssistingAs'
import { useApplyFlow } from '../hooks/useApplyFlow'
import { useApplyForm } from '../hooks/useApplyForm'
import { useApplyDocuments } from '../hooks/useApplyDocuments'
import { usePrefill } from '../hooks/usePrefill'
import { useApplySubmit } from '../hooks/useApplySubmit'
import { useApplyPurpose } from '../hooks/useApplyPurpose'
import { UppercaseFields } from '@/shared/form/UppercaseFields'

function DashboardPage() {
  const flow = useApplyFlow()
  const form = useApplyForm(flow)
  const documents = useApplyDocuments(flow, form)
  const prefill = usePrefill(flow, form)
  const purpose = useApplyPurpose(flow, form, documents)
  const submit = useApplySubmit(flow, form, documents, prefill, purpose)
  const {
    confirmChosenProduct, setConfirmChosenProduct, navigate, offered, loanTypes, collateralCatalog, applicantVerification, kycLookups, branches,
    assistedConsentCode, branchId, setBranchId, products, product, awaitingProduct, choosingProduct, selectedLoanType, stepTitles, currentStep, step,
    stepAt, onApplicantStep,
  } = flow
  const {
    personalData, setPersonalData, businessData, setBusinessData, loanData, setLoanData, previewAttachment, setPreviewAttachment, showTerms,
    setShowTerms, showSuccess, setShowSuccess, submitting, submitError, validationErrors, submittedApplication, customerOptions, allowCrb,
    setAllowCrb, assistedBy, consentCode, setConsentCode, consentCodeState, agentConfirmed, setAgentConfirmed, customerAgrees, errorSummaryRef,
    localDraftSummary, resumeLocalDraft, startFreshDraft, draftFilingBranch, remoteSyncError, draftExists, documentSyncError, attachKycReference,
    minAmount, minTenure, maxTenure, eligibility, maxAmount, price, totalRepayable, monthlyRepayment, interestLabel, updateSectionField,
    getUploadStatus, crb, matchType, match, chooseMatchedProduct, chooseProduct, purposeCatalog, chosenPurpose, settling,
  } = form
  const {
    missingDocuments, documentIncome, documentIncomeProblem, documentIncomeValid, incomeManual, setIncomeManual, analysisFor, addCollateralProofs,
    removeCollateralProofFile, handleDocumentInputChange, hasCamera, showCameraCapture, setShowCameraCapture, handleCameraCapture,
    handleDirectorDocumentInputChange, addGuarantor, updateGuarantor, removeGuarantor, addCollateralItem, updateCollateralItem, removeCollateralItem,
    addDirectorUpload, removeDirectorUpload, updateDirectorField, addDirector, removeDirector, resetForm,
  } = documents
  const {
    verifyDialog, setVerifyDialog, contactDetails, onContactVerified, confirmFirst, startTicket, startError, onStartVerified, lastLoan, setLastLoan,
    fillFromLastLoan, filledFromRecord, prefilledFromPrevious, confirmedFields,
  } = prefill
  const {
    handleBack, goToStep, exiting, handleSaveAndExit, handleResumeExisting, isFinalStep, prescreen, retryPrescreen, prescreenView, handleFormSubmit,
    applicantEmail, sendConsentCode, onAcceptTerms, awaitingEstimate,
  } = submit
  const { ownLoans, estimate, purposeActions } = purpose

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

// The application form is the one place where what is typed is turned into capitals
// (shared/lib/upperCaseInput.js).
function ApplyPage() {
  return (
    <UppercaseFields>
      <DashboardPage />
    </UppercaseFields>
  )
}

export default ApplyPage
