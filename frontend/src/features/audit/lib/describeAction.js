import { roleLabel } from '@/domain/roles'

// Plain-language names for recorded actions. Unknown ones fall back to the raw code,
// so a new action is still visible before it gets a label here.
const ACTION_LABELS = {
  'auth.login': 'Signed in',
  'auth.logout': 'Signed out',
  'auth.login_failed': 'Failed sign-in attempt',
  'auth.demo_login': 'Opened a demo session',
  'auth.customer_login': 'Customer signed in',
  'auth.invite_accepted': 'Accepted their invitation',
  'auth.password_reset': 'Reset their password',
  'auth.password_reset_requested': 'Asked for a password reset',
  'user.invited': 'Invited a team member',
  'user.updated': 'Changed a team member’s account',
  'user.invite_resent': 'Resent an invitation',
  'user.password_reset_sent': 'Sent a password reset link',
  'application.submitted': 'Application submitted',
  'application.viewed': 'Opened an application',
  'application.document_viewed': 'Viewed a document',
  'application.document_added': 'Added a document',
  'application.assign': 'Assigned a case',
  'application.start_review': 'Started a review',
  'application.request_info': 'Asked the applicant for information',
  'application.info_response': 'Applicant replied to a request',
  'application.check': 'Updated the verification checklist',
  'application.save_terms': 'Saved the loan terms',
  'application.recommend': 'Recommended a decision',
  'application.decide': 'Made a credit decision',
  'application.note': 'Added a note',
  'application.mark_disbursed': 'Marked a loan as paid out',
  'application.prescreen_rerun': 'Re-ran the policy rules',
  'application.visit_logged': 'Logged a field visit',
  'application.crb_checked': 'Pulled a credit report',
  'application.lms_send': 'Sent a case to the LMS',
  'application.lms_reconciled': 'Reconciled an LMS hand-off',
  'rules.draft_saved': 'Saved a draft of the policy rules',
  'rules.draft_discarded': 'Discarded the policy rules draft',
  'rules.published': 'Published new policy rules',
  'settings.updated': 'Changed settings',
  'application.record_acceptance': 'Recorded a customer’s acceptance',
  'application.offer_accepted': 'Customer accepted an offer',
  'application.withdraw': 'Withdrew an application',
  'application.withdrawn': 'Customer withdrew an application',
  'auth.login_recovery_code': 'Signed in with a recovery code',
  'auth.two_factor_enabled': 'Turned on two-step sign-in',
  'auth.two_factor_disabled': 'Turned off two-step sign-in',
  'auth.sessions_revoked': 'Signed out other browsers',
  'legal.draft_saved': 'Saved a draft of the terms or privacy notice',
  'legal.draft_discarded': 'Discarded a terms or privacy draft',
  'legal.published': 'Published new terms or privacy notice',
  'privacy.searched': 'Looked up a person’s data',
  'privacy.exported': 'Exported a person’s data',
  'privacy.erased': 'Erased a person’s data',
  'retention.purged': 'Removed applications past their retention period',
  'settings.lms_tested': 'Tested the LMS connection',
  'settings.ai_tested': 'Tested an AI provider',
  'system.maintenance_run': 'Ran the daily maintenance',
  'demo.seeded': 'Added sample applications',
  'demo.cleared': 'Removed sample applications',
  'role.created': 'Added a role',
  'role.updated': 'Changed a role',
  'role.reset': 'Reset a role to its defaults',
  'role.deleted': 'Deleted a role',
  'role.restored': 'Restored a role',
  'user.deleted': 'Deleted a team member',
  'application.collateral_valued': 'Valued the collateral',
  'application.legal_saved': 'Saved the legal verification',
  'application.legal_document_added': 'Added a legal document',
  'application.condition_met': 'Ticked off an offer condition',
  'application.condition_reopened': 'Reopened an offer condition',
  'application.crb_failed': 'Credit report couldn’t be pulled',
  'application.document_received': 'Received a document from the applicant',
  'application.document_signed': 'Customer signed a document',
  'application.document_uploaded': 'Uploaded a document',
  'application.documents_generated': 'Generated the offer documents',
  'application.documents_sent': 'Sent documents to the customer',
  'application.figures_entered': 'Entered figures for the rules',
  'application.verification_verified': 'Verified an item',
  'application.verification_rejected': 'Rejected an item',
  'application.verification_pending': 'Reset an item’s verification',
  'application.take': 'Took a case',
  'application.take_state': 'Took a case at its stage',
  'application.issue_offer': 'Issued a pre-approved offer',
  'application.leave_pre_approval': 'Sent a pre-approved case to full review',
  'application.cancel_request': 'Cancelled a request to the applicant',
  'draft.viewed': 'Opened an unfinished application',
  'draft.resumed': 'Resumed an unfinished application',
  'draft.reminded': 'Reminded an applicant to finish',
  'kyc.looked_up': 'Looked up a customer record',
  'partner.employment_confirmed': 'Partner confirmed employment',
  'partner.employment_refused': 'Partner refused employment',
  'partner.request_viewed': 'Partner opened a request',
  'partner.document_viewed': 'Partner viewed a document',
  'partner.staff_list_uploaded': 'Uploaded a partner’s staff list',
  'partner.staff_list_viewed': 'Viewed a partner’s staff list',
  'partner.staff_looked_up': 'Checked an NRC on a staff list',
  'partner.staff_added': 'Added someone to a staff list',
  'partner.staff_edited': 'Edited someone on a staff list',
  'partner.staff_removed': 'Removed someone from a staff list',
  'workflow.draft_saved': 'Saved a draft of the workflow',
  'workflow.draft_discarded': 'Discarded the workflow draft',
  'workflow.published': 'Published a new workflow',
  'workflow.version_restored': 'Restored an earlier workflow',
  'workflow.cases_moved': 'Moved open cases to the new workflow',
  'rules.version_restored': 'Restored earlier policy rules',
  'template.draft_saved': 'Saved a document template draft',
  'template.draft_discarded': 'Discarded a document template draft',
  'template.published': 'Published a document template',
  'settings.crb_tested': 'Tested the credit bureau connection',
  'settings.kyc_tested': 'Tested the customer records connection',
  'settings.zra_tested': 'Tested the ZRA connection',
  'settings.logo_updated': 'Changed the logo',
  'settings.logo_removed': 'Removed the logo',
  'settings.product_deleted': 'Deleted a loan product',
  'privacy.previewed': 'Previewed a person’s data',
  'privacy.request_logged': 'Logged a data request',
  'privacy.request_updated': 'Updated a data request',
  'zra.applicant_lookup': 'Checked a TPIN with ZRA',
  'zra.uat_authenticated': 'Signed in to ZRA (test)',
  'zra.uat_lookup': 'Looked up a TPIN with ZRA (test)',
  'data.wiped': 'Wiped workspace data',
}

/** An action without a label here, in words: "application.send_to_credit" → "Send to credit". */
export const humanize = (code) => {
  const words = String(code).split('.').pop().replace(/_/g, ' ')
  return words.charAt(0).toUpperCase() + words.slice(1)
}

/** The plain name of an action: its label, the workflow's own name for it, or its code in words. */
export const actionLabel = (entry) => ACTION_LABELS[entry.action] || entry.detail?.actionLabel || humanize(entry.action)

// The settings each key holds, as the Settings page names them.
const SETTING_LABELS = {
  workflow: 'Credit workflow',
  offers: 'Offers',
  lms: 'Loan management system',
  stages: 'Stages',
  products: 'Loan products',
  loanTypes: 'Loan categories',
  collateral: 'Collateral',
  partners: 'Partners',
  crb: 'Credit bureau',
  kyc: 'Customer records',
  ai: 'AI review',
  branding: 'Branding',
  notifications: 'Notifications',
  retention: 'Data retention',
  sms: 'Text messages',
  email: 'Email',
  zra: 'ZRA',
  security: 'Security',
}
export const settingLabel = (key) => SETTING_LABELS[key] || humanize(key)

export const CATEGORIES = [
  { value: 'all', label: 'All activity' },
  { value: 'auth.', label: 'Sign-ins and passwords' },
  { value: 'user.', label: 'Team changes' },
  { value: 'role.', label: 'Roles and permissions' },
  { value: 'application.', label: 'Applications' },
  { value: 'rules.', label: 'Policy rules' },
  { value: 'settings.', label: 'Settings' },
  { value: 'privacy.', label: 'Data requests' },
  { value: 'workflow.', label: 'Workflow' },
  { value: 'partner.', label: 'Partners and staff lists' },
  { value: 'template.', label: 'Document templates' },
  { value: 'draft.', label: 'Unfinished applications' },
]

export const FIELD_LABELS = { role: 'Role', status: 'Status', managerId: 'Reports to', name: 'Name', phone: 'Phone', referralCode: 'Referral code' }

export const formatValue = (key, value) => {
  if (value === null || value === undefined || value === '') return 'none'
  if (key === 'role') return roleLabel(value)
  if (key === 'managerId') return 'a relationship manager'
  return String(value)
}

export const plural = (count, one, many = `${one}s`) => `${Number(count).toLocaleString()} ${count === 1 ? one : many}`

/** One-line reading of an entry, used on the audit page and on the admin home page: what was done, and to what. */
export const describeAction = (entry) => {
  const base = actionLabel(entry)
  const detail = entry.detail || {}
  const action = entry.action
  if (action === 'user.invited' && detail.email) return `${base}: ${detail.email} as ${roleLabel(detail.role).toLowerCase()}`
  if (action === 'settings.updated' && entry.entityId) return `${base}: ${settingLabel(entry.entityId)}`
  if (action.startsWith('application.') && detail.reference) {
    const move = detail.fromStage && detail.toStage ? ` (${detail.fromStage} → ${detail.toStage})` : ''
    return `${base}: ${detail.reference}${move}`
  }
  if (action.startsWith('partner.employment_') || action.startsWith('partner.request_') || action === 'partner.document_viewed') {
    return `${base}: ${[detail.reference, detail.partnerName].filter(Boolean).join(', ')}`.replace(/: $/, '')
  }
  if (action === 'partner.staff_list_uploaded') return `${base}: ${detail.partnerName || entry.entityId}, ${plural(detail.count, 'person', 'people')}${detail.skipped ? `, ${detail.skipped} skipped` : ''}`
  if (action.startsWith('partner.staff_')) return `${base}: ${detail.partnerName || entry.entityId}${detail.count != null && /added|edited|removed/.test(action) ? ` (now ${plural(detail.count, 'person', 'people')})` : ''}`
  if ((action === 'rules.published' || action === 'workflow.published') && detail.version) return `${base} (version ${detail.version})`
  if (action.endsWith('version_restored') && detail.fromVersion) return `${base} (version ${detail.fromVersion})`
  if (action === 'workflow.cases_moved' && detail.moved != null) return `${base}: ${plural(detail.moved, 'case')} to version ${detail.version}${detail.kept ? `, ${detail.kept} kept` : ''}`
  if (action.startsWith('role.') && (detail.after?.label || detail.label)) return `${base}: ${detail.after?.label || detail.label}`
  if (action === 'user.updated' && detail.after) {
    const changes = Object.keys(detail.after).map((key) => (FIELD_LABELS[key] || key).toLowerCase())
    return `${base} (${changes.join(', ')})`
  }
  if (action.startsWith('template.') && (detail.label || detail.kind)) return `${base}: ${detail.label || humanize(detail.kind)}`
  return base
}
