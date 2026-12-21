import { hasPermission } from '@/domain/roles'
import { money } from '@/shared/ui/workspace'

export const withinAssignmentRange = (person, amount) =>
  Number(amount) >= (person.approvalMin ?? 0) && (person.approvalMax == null || Number(amount) <= person.approvalMax)

// A report younger than this is reused when a case is opened, as the Django adapter did.
export const CRB_FRESH_HOURS = 24

/** Brings a panel on the assessment tab into view (after the render that opens it). */
export const scrollToPanel = (id) => requestAnimationFrame(() => document.getElementById(id)?.scrollIntoView({ behavior: 'smooth', block: 'start' }))

/**
 * The case's tabs, and the one it opens on: Loan terms once the case has terms or is at the
 * terms stage; Underwriting at, or past, the underwriting stage; the older Collateral tab only
 * on workflow versions without those stages. The stage's own work opens by default (a legal
 * officer, who only verifies, starts on the collateral).
 */
export const caseTabs = ({ application, documents, workflow, user, showSettlements = false }) => {
  const stages = workflow?.workStages || {}
  // Pre-screening's figures get their own tab while the case is at that stage, like Loan terms and Underwriting.
  const atPrescreening = application.status === 'submitted'
  const oldFlow = Boolean(workflow?.state?.appraisal) || (!stages.terms && !stages.underwriting)
  const verifications = application.verifications || {}
  const underwritingDone =
    Boolean(application.terms) || Object.keys(application.valuations || {}).length > 0 || Object.keys(verifications.legal || {}).length > 0 || Object.keys(verifications.documents || {}).length > 0
  const showTerms = Boolean(application.terms) || stages.terms === 'current'
  const showUnderwriting = stages.underwriting === 'current' || (stages.underwriting === 'passed' && underwritingDone)
  const tabs = [
    ['analysis', 'AI Analysis'],
    ...(atPrescreening ? [['prescreening', 'Pre-screening']] : []),
    ['details', 'Details'],
    ['documents', `Documents (${documents.length})`],
    ...(showTerms ? [['terms', 'Loan terms']] : []),
    ...(showSettlements ? [['settlements', 'Settlements']] : []),
    ...(showUnderwriting ? [['underwriting', 'Underwriting']] : []),
    ...(oldFlow ? [['legal', 'Collateral']] : []),
    ['workflow', 'Workflow'],
  ]
  const verifierOnly = hasPermission(user, 'legal.verify') && !hasPermission(user, 'cases.work')
  // Whoever only verifies settlements and clearance letters has nothing to do on the other tabs.
  const settlementsOnly = showSettlements && hasPermission(user, 'obligations.verify') && !['cases.work', 'cases.decide', 'legal.verify'].some((permission) => hasPermission(user, permission))
  const initial = settlementsOnly
    ? 'settlements'
    : stages.terms === 'current' && showTerms && !verifierOnly
      ? 'terms'
      : stages.underwriting === 'current'
        ? 'underwriting'
        : verifierOnly
          ? showUnderwriting
            ? 'underwriting'
            : oldFlow
              ? 'legal'
              : 'analysis'
          : 'analysis'
  return { tabs, initial }
}

/** Where the Loan terms and Underwriting stages stand, for the Stages panel: [{ key, label, state, detail }]. */
export const workStatus = (application, workflow) => {
  const stages = workflow?.workStages || {}
  const lines = []
  if (stages.terms) {
    const saved = application.terms
    const current = stages.terms === 'current'
    lines.push({
      key: 'terms',
      label: 'Loan terms',
      state: current ? (workflow.state.termsHold ? 'current' : 'ready') : stages.terms === 'passed' ? 'done' : 'ahead',
      detail: saved ? `Saved: ${money(saved.amount)} over ${saved.tenure} months, ${saved.annualRate}% a year.` : current ? 'Not saved yet. The stage moves on once they are.' : stages.terms === 'ahead' ? 'Not reached yet.' : 'None saved.',
    })
  }
  if (stages.underwriting) {
    const status = workflow.state.underwriting
    const current = stages.underwriting === 'current'
    lines.push({
      key: 'underwriting',
      label: 'Underwriting',
      state: current ? (status?.complete ? 'ready' : 'current') : stages.underwriting === 'passed' ? 'done' : 'ahead',
      detail: current ? (status?.complete ? 'Complete.' : `Waiting for ${status?.hold || 'the checks'}.`) : stages.underwriting === 'passed' ? 'Done.' : 'Not reached yet.',
    })
  }
  return lines
}
