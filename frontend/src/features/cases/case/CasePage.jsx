import React from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { AlertTriangle, Eye, Loader2 } from 'lucide-react'
import { cn } from '@/shared/lib/utils'
import { LOAN_TYPE_LABELS, OPEN_STATUSES, channelLabel, statusLabel } from '@/domain/applications'
import { hasPermission, roleLabel } from '@/domain/roles'
import { hasObligations } from '@/domain/obligations'
import { useAuth } from '@/features/auth'
import { FormError, StatusBadge, dateTime, money, timeAgo, useToast } from '@/shared/ui/workspace'
import { AffordabilityPanel, AppraisalsPanel, ConditionsPanel, ConsentPanel, CrbPanel, LmsPanel, LocationPanel, SignaturesPanel, StageDocumentsPanel, StagesPanel, QualificationPanel } from './CasePanels'
import { CaseSummary } from './CaseSummary'
import { conditionsOf } from '@/domain/conditions'
import { FREQUENCIES } from '@/domain/loanTerms'
import { LegalReview } from './LegalReview'
import { LoanTermsPanel } from './LoanTermsPanel'
import { UnderwritingPanel } from './UnderwritingPanel'
import { PreApprovalPanel } from './PreApprovalPanel'
import { KycPanel } from './KycPanel'
import { PrescreenStats } from './PrescreenStats'
import { ObligationsPanel } from './ObligationsPanel'
import { allowsCreditCheck } from '@/domain/consent'
import { crbApplies } from '@/domain/applicantRules'
import { MouBadge } from '@/shared/ui/MouBadge'
import { heldReason, mayActOnHeldCase } from '@/domain/partners'
import { withinAssignmentRange, scrollToPanel, caseTabs, workStatus } from './caseTabs'
import { useCase } from './useCase'
import { Documents, IdentityFlags } from './CaseDocuments'
import { BackLink, Fact, Details, BranchPanel } from './CaseDetails'
import { HandoffDialog, CaseDialogs } from './CaseDialogs'
import { CaseActions } from './CaseActions'

export function CasePage() {
  const { id } = useParams()
  const { user } = useAuth()
  const navigate = useNavigate()
  const notify = useToast()
  const { state, tab, setTab, documentId, setDocumentId, tabs, dialog, setDialog, handoff, setHandoff, figureRequest, setFigureRequest, assignees, held, readOnly, may, act, post, put, upload, crbPull, pullCrb, obligations, refresh } = useCase(id, user, notify)

  if (state.status === 'loading') {
    return (
      <p className="flex items-center gap-2 text-sm text-muted-foreground">
        <Loader2 className="size-4 animate-spin" aria-hidden="true" />
        Opening the case…
      </p>
    )
  }
  if (state.status === 'error') {
    return (
      <div className="space-y-4">
        <BackLink />
        <FormError message={state.code === 'not_found' ? 'This application doesn’t exist, or it isn’t one your role can see.' : state.message} />
      </div>
    )
  }

  const { application, documents, prescreen, appraisals, consents, locations, crbReports, lmsConfigured, crbProvider, offersRequireSignature, signatures, stageDocuments, workflow, product, collateralCatalog, earlyOffer } = state
  const canTake = withinAssignmentRange(user, application.amount)
  const lastRecommendation = appraisals.find((appraisal) => appraisal.kind === 'recommendation')
  const hasCrbConsent = allowsCreditCheck(consents)
  // From the summary: show that part of the case and bring it into view.
  const showTab = (value) => {
    setTab(value)
    tabs.current?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }
  const checklistEditable = may.work && (['submitted', 'in_review', 'info_requested'].includes(application.status) || workflow?.state.checks.length > 0)
  // An ordinary case has the tab only while its purpose could still be changed, and only where the feature is on.
  const changeable = may.work && ['submitted', 'in_review', 'info_requested'].includes(application.status)
  const showSettlements = obligations.status === 'error' || hasObligations(obligations.view) || Boolean(obligations.view?.enabled && changeable)
  const { tabs: tabList, initial: initialTab } = caseTabs({ application, documents, workflow, user, showSettlements })
  const currentTab = tab && tabList.some(([value]) => value === tab) ? tab : initialTab
  const caseOpen = OPEN_STATUSES.includes(application.status)
  const terms = application.terms

  return (
    <div className="space-y-6">
      <BackLink />

      <header className="flex flex-col gap-4 border-b pb-6 xl:flex-row xl:items-end xl:justify-between">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-3">
            <h1 className="text-[1.75rem] font-semibold leading-tight tracking-tight text-foreground">{application.companyName || application.applicantName}</h1>
            <StatusBadge status={application.status} label={statusLabel(application.status)} />
            {workflow && workflow.state.label !== statusLabel(application.status) ? <span className="text-sm font-medium text-muted-foreground">{workflow.state.label}</span> : null}
            {/* An MoU loan stays marked as one, on the route or moved to the full review. */}
            {application.preApproval ? <MouBadge partnerName={application.preApproval.partnerName} /> : null}
          </div>
          <p className="mt-1.5 text-sm text-muted-foreground">
            {application.reference}, {(product?.name || LOAN_TYPE_LABELS[application.loanType]).toLowerCase()}
            {application.companyName ? `, applicant ${application.applicantName}` : ''}, submitted {dateTime(application.submittedAt)}
            {hasPermission(user, 'audit.view') ? (
              <>
                {' · '}
                <Link to={`/admin/audit?entity=application:${application.id}`} className="underline underline-offset-2 hover:text-foreground">
                  View audit trail
                </Link>
              </>
            ) : null}
          </p>
          <dl className="mt-4 flex flex-wrap gap-x-8 gap-y-3">
            <Fact label="Asked for" value={`${money(application.amount)} over ${application.tenure} months`} />
            {application.approvedAmount ? (
              <Fact label="Approved" value={`${money(application.approvedAmount)} over ${application.approvedTenure} months`} />
            ) : terms ? (
              <Fact label="Proposed" value={`${money(terms.amount)} over ${terms.tenure} months`} />
            ) : null}
            {terms?.summary ? (
              <Fact
                label="Instalment"
                value={`${money(application.approvedAmount ? application.monthlyInstalment : terms.summary.instalment)} ${(FREQUENCIES[terms.frequency]?.label || '').toLowerCase()}`}
              />
            ) : (
              <Fact label="Monthly instalment" value={money(application.monthlyInstalment)} />
            )}
            <Fact label="Brought in by" value={application.sourcedByName ? `${application.sourcedByName} (${roleLabel(application.sourcedByRole).toLowerCase()})` : channelLabel(application.channel)} />
            <Fact label="Officer" value={application.assignedOfficerName || 'Unassigned'} />
            {application.status === 'approved' && application.offerExpiresAt ? (
              <Fact label="Offer" value={`Waiting for the customer, until ${dateTime(application.offerExpiresAt)}`} />
            ) : null}
            {application.acceptedAt ? <Fact label="Offer accepted" value={dateTime(application.acceptedAt)} /> : null}
          </dl>
          {readOnly ? (
            <p className="mt-4 flex items-center gap-2 text-sm text-muted-foreground">
              <Eye className="size-4 shrink-0" aria-hidden="true" />
              Read only — this case is at a stage your role doesn’t work on.
            </p>
          ) : null}
        </div>
        <CaseActions
          application={application}
          readOnly={readOnly}
          workflow={workflow}
          may={may}
          userId={user.id}
          canTake={canTake}
          hasEligibleOfficers={!assignees || assignees.people.some((person) => person.id !== application.assignedOfficer)}
          onOpen={setDialog}
          onClaim={(action) => act('transition', { actionId: action.id }, action.id === 'start_review' ? `${action.toLabel} started` : `Moved to ${action.toLabel}`)}
          onTake={() => act('assign', { officerId: user.id }, 'The case is yours')}
          onTakeHere={() => act('take', {}, 'The case is yours at this stage')}
          onShowWorkflow={() => showTab('workflow')}
          earlyOffer={earlyOffer}
          onApproveOffer={() => act('approve_offer', {}, 'Offer approved')}
          onAcceptSigned={() => post('/offer/accept-signed', {}, 'Offer approved').catch((error) => notify(error.message, { tone: 'error' }))}
        />
      </header>

      <PreApprovalPanel
        application={application}
        preApproval={workflow?.preApproval}
        canIssue={!held && !readOnly && (hasPermission(user, 'offers.issue') || mayActOnHeldCase(user))}
        heldMessage={held ? heldReason(application) : null}
        onIssue={(terms) => act('issue_offer', terms, 'Offer issued')}
        onLeave={(input) => act('leave_pre_approval', input, 'Sent to full review')}
      />

      {application.identityFlags?.length ? <IdentityFlags flags={application.identityFlags} /> : null}

      {application.status === 'info_requested' && application.infoRequest ? (
        <div className="flex items-start gap-3 rounded-lg border border-warning/40 bg-warning/10 p-4 text-sm">
          <AlertTriangle className="mt-0.5 size-4 shrink-0 text-warning" aria-hidden="true" />
          <p>
            <span className="font-medium text-foreground">Waiting on the applicant: </span>
            <span className="text-muted-foreground">
              {application.infoRequest.message} (asked by {application.infoRequest.requestedBy}, {timeAgo(application.infoRequest.requestedAt)})
            </span>
            {application.infoRequest.documents?.length ? (
              <span className="mt-1 block text-xs text-muted-foreground">
                New copies asked for: {application.infoRequest.documents.map((entry) => entry.label).join(', ')}. Each is checked automatically when it arrives.
              </span>
            ) : null}
          </p>
        </div>
      ) : null}

      <div className="space-y-4">
        <nav ref={tabs} className="flex scroll-mt-4 gap-1 overflow-x-auto border-b" aria-label="Case sections">
          {tabList.map(([value, label]) => (
            <button
              key={value}
              type="button"
              onClick={() => setTab(value)}
              aria-current={currentTab === value ? 'page' : undefined}
              className={cn(
                '-mb-px shrink-0 whitespace-nowrap border-b-2 px-3 py-2 text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring',
                currentTab === value ? 'border-primary text-foreground' : 'border-transparent text-muted-foreground hover:text-foreground'
              )}
            >
              {label}
            </button>
          ))}
        </nav>

        {/* While the case is at pre-screening: its figures at a glance. */}
        {currentTab === 'prescreening' ? (
          <PrescreenStats
            application={application}
            product={product}
            prescreen={prescreen}
            crbReports={crbReports}
            affordability={
              <div id="case-figures" className="scroll-mt-4 self-start">
                <AffordabilityPanel application={application} prescreen={prescreen} editRequest={figureRequest} collapsible onSaveFigures={may.work ? (values) => post('/figures', values, 'Figures saved; the rules ran again') : null} />
              </div>
            }
          />
        ) : null}

        {/* The assessment, with the figures and bureau report the rules rest on. */}
        {currentTab === 'analysis' ? (
          <div className="space-y-4">
            <CaseSummary
              // The bureau report opens from the CRB score card, so it isn't shown on its own below.
              crbDetail={
                <CrbPanel
                  reports={crbReports}
                  provider={crbProvider}
                  hasConsent={hasCrbConsent}
                  applies={crbApplies(application.loanType, application.data)}
                  canRun={may.work}
                  pulling={crbPull.status === 'pulling'}
                  error={crbPull.status === 'error' ? crbPull.message : null}
                  onRun={() => pullCrb('Credit report added')}
                />
              }
              application={application}
              documents={documents}
              prescreen={prescreen}
              zra={application.checks?.zra}
              crb={{ reports: crbReports, provider: crbProvider, hasConsent: hasCrbConsent, applies: crbApplies(application.loanType, application.data) }}
              // Settings → AI: with insights off, no AI review shows, not even one made before.
              showAi={may.view && state.aiInsights !== false}
              canRerun={may.work}
              onRerun={() => post('/prescreen', {}, 'Policy rules run again')}
              onOpenDocument={(value) => {
                setDocumentId(value)
                showTab('documents')
              }}
              onOpenDetails={() => showTab('details')}
              // The buttons on rules it couldn't check, where this person may take the step.
              actions={{
                // Figures are entered in Affordability, on the Pre-screening tab: only while the case is there.
                enter_figure:
                  may.work && application.status === 'submitted'
                    ? () => {
                        setFigureRequest((count) => count + 1)
                        showTab('prescreening')
                        scrollToPanel('case-figures')
                      }
                    : null,
                ask_applicant:
                  may.work && workflow?.state?.askApplicant && application.status !== 'info_requested'
                    ? () => setDialog({ type: 'request_info' })
                    : null,
                run_crb: may.work && crbProvider ? () => scrollToPanel('case-crb') : null,
                rerun: may.work ? () => post('/prescreen', {}, 'Policy rules run again') : null,
                settings: user?.role === 'admin' ? () => navigate('/admin/settings?tab=crb') : null,
              }}
            />
            <div className="grid items-start gap-4 lg:grid-cols-2">
              {application.data?.eligibility ? <QualificationPanel application={application} product={product} /> : null}
            </div>
          </div>
        ) : null}

        {/* What the applicant told us, where they were, and what they agreed to. */}
        {currentTab === 'details' ? (
          <Details
            application={application}
            collateralCatalog={collateralCatalog}
            cards={[
              <BranchPanel key="branch" application={application} canMove={user?.role === 'admin' && !held} onMove={(branchId) => put('/branch', { branchId }, (data) => `${branchId ? 'Moved to the other branch' : 'Branch removed'}${data.unassigned?.length ? `. ${data.unassigned.join(' and ')} can’t see it there, so the case was unassigned from them.` : ''}`)} />,
              ...(application.kyc ? [<KycPanel key="kyc" application={application} />] : []),
              ...(consents.length ? [<ConsentPanel key="consent" consents={consents} />] : []),
            ]}
            wide={<LocationPanel points={locations} facts={prescreen?.facts} onLogVisit={may.note ? (position) => post('/visits', position, 'Visit logged') : null} />}
          />
        ) : null}

        {/* What they sent, and what we sent them to sign. */}
        {currentTab === 'documents' ? (
          <div className="space-y-4">
            <Documents application={application} product={product} documents={documents} selectedId={documentId} onSelect={setDocumentId} onUpload={may.upload ? (form) => upload('/documents', form, 'Document added') : null} />
            <div className="grid items-start gap-4 lg:grid-cols-2">
              <StageDocumentsPanel
                documents={stageDocuments}
                applicationId={application.id}
                canWork={may.work && !['declined', 'withdrawn', 'expired'].includes(application.status)}
                onResend={() => post('/stage-documents/send', {}, 'Documents emailed to the applicant again')}
                onReceived={(document, note) => post(`/stage-documents/${document.id}/received`, { note }, `${document.label} marked received`)}
              />
              <SignaturesPanel signatures={signatures} applicationId={application.id} />
            </div>
          </div>
        ) : null}

        {/* The loan as the appraiser structures it: editable at the terms stage, by whoever works the case there. */}
        {currentTab === 'terms' ? (
          <LoanTermsPanel
            application={application}
            product={product}
            editable={may.work && workflow?.state?.work === 'terms'}
            onSave={(values) => act('save_terms', { terms: values }, 'Loan terms saved')}
          />
        ) : null}

        {/* A loan that settles others, or an applicant with reported accounts: the figures, letters and payments. */}
        {currentTab === 'settlements' ? <ObligationsPanel obligations={obligations} user={user} may={may} held={held} onChanged={refresh} /> : null}

        {/* Underwriting: each asset's valuation and legal verification, and the required documents. */}
        {currentTab === 'underwriting' ? (
          <UnderwritingPanel
            application={application}
            documents={documents}
            product={product}
            collateralCatalog={collateralCatalog}
            status={workflow?.state?.underwriting}
            requires={workflow?.state?.underwritingRequires}
            canValue={may.work && caseOpen}
            canLegal={may.verify && caseOpen}
            canVerifyDocuments={(may.work || may.verify) && caseOpen}
            onSaveValuation={(index, values) => put(`/valuations/${index}`, values, 'Valuation saved; the rules ran again')}
            onUploadReport={(index, file) => {
              const form = new FormData()
              form.append('file', file)
              return upload(`/valuations/${index}/report`, form, 'Valuation report added')
            }}
            onSaveLegal={(index, values) => put(`/legal/${index}`, values, 'Legal verification saved')}
            onUploadLegal={(index, slot, file, label) => {
              const form = new FormData()
              if (label) form.append('label', label)
              form.append('file', file)
              return upload(`/legal/${index}/documents/${slot}`, form, 'Document attached')
            }}
            onVerifyDocument={(itemId, status, note) =>
              post('/verifications', { target: 'document', id: itemId, status, note }, status === 'verified' ? 'Marked verified' : status === 'issue' ? 'Issue recorded' : 'Check cleared')
            }
            onComment={(target, itemId, text) => post('/verifications/comments', { target, id: itemId, text }, 'Comment added')}
          />
        ) : null}

        {/* Older workflow versions: the collateral's valuation (Appraisal) and the legal officer's check (Underwriting). */}
        {currentTab === 'legal' ? (
          <LegalReview
            application={application}
            documents={documents}
            collateralCatalog={collateralCatalog}
            canVerify={may.verify}
            holdsApproval={Boolean(workflow?.state?.legalReview)}
            canValue={may.work}
            onValue={(index, values) => put(`/valuations/${index}`, values, 'Valuation saved; the rules ran again')}
            onUploadReport={(index, file) => {
              const form = new FormData()
              form.append('file', file)
              return upload(`/valuations/${index}/report`, form, 'Valuation report added')
            }}
            canComment={may.verify || may.work}
            onVerify={(target, itemId, status, note) =>
              post('/verifications', { target, id: itemId, status, note }, status === 'verified' ? 'Marked verified' : status === 'issue' ? 'Issue recorded' : 'Check cleared')
            }
            onComment={(target, itemId, text) => post('/verifications/comments', { target, id: itemId, text }, 'Comment added')}
          />
        ) : null}

        {/* Where the case is: its stages and checks, the decisions on it, and the hand-off to the LMS. */}
        {currentTab === 'workflow' ? (
          <div className="grid items-start gap-4 lg:grid-cols-2">
            <StagesPanel
              workflow={workflow}
              work={workStatus(application, workflow)}
              application={application}
              canReopen={may.work}
              onComplete={(stage) => setDialog({ type: 'complete_stage', stage })}
              onReopen={(stage) => setDialog({ type: 'reopen_stage', stage })}
            />
            <AppraisalsPanel appraisals={appraisals} />
            {conditionsOf(application).length ? (
              <ConditionsPanel application={application} canTick={may.work || may.disburse} onSet={(condition, met, note) => post(`/conditions/${condition.id}`, { met, note }, met ? 'Condition met' : 'Condition reopened')} />
            ) : null}
            <LmsPanel
              application={application}
              lmsConfigured={lmsConfigured}
              canAct={may.lms}
              onSend={() => post('/lms/send', {}, 'Sent to the LMS').catch((error) => notify(error.message, { tone: 'error' }))}
              onReconcile={() => setDialog({ type: 'reconcile' })}
            />
            {!workflow?.steps?.length && !appraisals.length && !(lmsConfigured || application.lmsSyncStatus !== 'not_configured') ? (
              <p className="text-sm text-muted-foreground">No stages, decisions or LMS hand-off for this case yet.</p>
            ) : null}
          </div>
        ) : null}

      </div>

      <HandoffDialog handoff={handoff} onStay={() => setHandoff(null)} onLeave={() => navigate('/admin/applications')} />
      <CaseDialogs
        product={product}
        collateralCatalog={collateralCatalog}
        dialog={dialog}
        onClose={() => setDialog(null)}
        application={application}
        lastRecommendation={lastRecommendation}
        assignees={assignees}
        user={user}
        act={act}
        post={post}
        requireSignature={offersRequireSignature}
        verification={{
          workflow,
          editable: checklistEditable,
          onToggle: (check, done) => act('check', { check, done }, done ? 'Check recorded' : 'Check reopened').catch((error) => notify(error.message, { tone: 'error' })),
        }}
      />
    </div>
  )
}
