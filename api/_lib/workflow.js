import { and, eq, inArray, isNull, ne, notInArray, or, sql } from 'drizzle-orm'
import { getDb, schema } from './db/client.js'
import { fail, text } from './http.js'
import { requirePermission } from './rbac.js'
import { listRoles } from './roles.js'
import { addEvent } from './applications.js'
import { getSetting } from './settings.js'
import { getPublishedWorkflow, getWorkflowVersion } from './workflowVersions.js'
import { OPEN_STATUSES, WITHDRAWABLE_STATUSES, requestableSlots } from '../../src/config/applications.js'
import { ACTION_KINDS, PHASES, actionPermission, caseSubject, SYSTEM_FINAL_IDS, actionTarget, appliesTo, awaitsDocuments, forwardEdges, isOfferDocument, resolveState, stateById, stateDocuments } from '../../src/config/workflow.js'
import { checkOtp } from './otp.js'
import { signatureFor } from './signing.js'
import { outstandingDocuments, stageDocumentsOf } from './stageDocuments.js'
import { listDocumentKinds } from './templates.js'
import { priceLoan, productFor } from '../../src/config/loanProducts.js'
import { getCollateralCatalog, getProducts } from './products.js'
import { approvalHold, valuationHold } from '../../src/config/appraisal.js'
import { checkTerms, defaultTerms, lusakaDate, summarizeTerms, termsHold } from '../../src/config/loanTerms.js'
import { assetHold, underwritingStatus } from '../../src/config/underwriting.js'
import { collateralItems } from '../../src/config/collateral.js'
import { openConditions, parseConditions } from '../../src/config/conditions.js'
import { ACTIVE_PRE_APPROVAL_STAGES, heldForPartner, heldReason, isOnPreApprovalRoute, mayActOnHeldCase } from '../../src/config/partners.js'
import { creditReportCheck, requireUsableReport } from './crb/usable.js'
import { listBranches, seesBranch } from './branches.js'
import { branchLabel } from '../../src/config/branches.js'

const { applications, applicationDocuments, appraisals, users, prescreens, consents } = schema

/*
 * The workflow engine. A case follows the workflow version it started on
 * (workflow_versions, src/config/workflow.js): it sits in one of its states, and the
 * state's actions move it on. Each action runs in a transaction against the row it read,
 * bumps `version` and writes its timeline entry, so a transition and its record can never
 * come apart. `status` is kept as the state's reporting category.
 *
 * Graph actions come from the state (`transition` with its actionId). The older action
 * names still work and resolve to the current state's action of that kind:
 *   start_review → the move that claims the case      recommend → recommend (or approve/reject)
 *   decide → approve / reject / return                 complete_stage → the stage's move on
 *   mark_disbursed → pay out                           reopen_stage → send back to that step
 *
 * Always available, whatever the state: assign, check, note, request_info /
 * cancel_request (where the state allows asking the applicant), withdraw, and
 * record_acceptance on the offer state.
 *
 * A state's required documents (stageDocuments.js) hold its forward actions, other than
 * turning the case down, until each is signed or received.
 *
 * Who may act: whoever holds the action's permission (src/config/roles.js); a state that
 * names roles narrows that to those roles (admins always). Naming a role never grants a
 * permission it lacks. An approval always stays within the
 * approver's own band, and an action marked four-eyes can't be taken by whoever
 * recommended the case or brought it in.
 */

const requireCase = (viewer, permission) => requirePermission(viewer, permission, 'Your role can’t do this on a case.')

const requireStatus = (application, allowed, message) => {
  if (!allowed.includes(application.status)) fail(409, message, 'invalid_state')
}

const reason = (input, message = 'Add a short explanation.') => {
  const value = text(input, 2000)
  if (value.length < 3) fail(400, message, 'invalid_input')
  return value
}

/** Approved amount and tenure, defaulting to what was asked for and held to the product limits. */
const terms = (application, input, settings) => {
  // Appraised terms are the loan: the dialogs no longer set the amount or tenure (loanTerms.js).
  if (application.terms) return { amount: application.terms.amount, tenure: application.terms.tenure }
  const product = productFor(application, settings.products)
  const amount = input.amount === undefined || input.amount === '' || input.amount === null ? application.amount : Number(input.amount)
  const tenure = input.tenure === undefined || input.tenure === '' || input.tenure === null ? application.tenure : Number(input.tenure)
  if (!Number.isFinite(amount) || amount < product.minAmount || amount > product.maxAmount) {
    fail(400, `The amount must be between K${product.minAmount.toLocaleString()} and K${product.maxAmount.toLocaleString()}.`, 'invalid_amount')
  }
  if (!Number.isInteger(tenure) || tenure < product.minTenure || tenure > product.maxTenure) {
    fail(400, `The tenure must be between ${product.minTenure} and ${product.maxTenure} months.`, 'invalid_tenure')
  }
  return { amount, tenure }
}

const requireAssignmentRange = (person, application) => {
  const min = person.approvalMin ?? 0
  const max = person.approvalMax ?? null
  if (application.amount < min || (max != null && application.amount > max)) {
    const upper = max == null ? 'no upper limit' : `K${max.toLocaleString()}`
    fail(403, `${person.name} cannot be assigned applications outside K${min.toLocaleString()} to ${upper}.`, 'outside_approval_range')
  }
}

const latestRecommendation = async (tx, applicationId) =>
  (
    await tx
      .select()
      .from(appraisals)
      .where(and(eq(appraisals.applicationId, applicationId), eq(appraisals.kind, 'recommendation')))
      .orderBy(appraisals.createdAt)
  ).at(-1) || null

// ---------------------------------------------------------------------------
// States
// ---------------------------------------------------------------------------

/** The name a stage-like state goes by in messages ("Document check", not "Assessment: Document check"). */
const stepName = (state) => state.stageLabel || state.label

/** The case's workflow and the state it is in. Pass the transaction as `db` when inside one. */
const locate = async (application, db = null) => {
  const flow = await getWorkflowVersion(application.workflowVersion, db)
  const state = stateById(flow.definition, application.state) || stateById(flow.definition, flow.definition.start)
  return { flow, state }
}

/**
 * What entering `targetId` sets on a case: the state (a state for other products is
 * passed through), its category as `status`, the time it arrived, an empty queue slot,
 * and the offer's deadline when it is the offer state.
 */
export const entryChanges = (flow, application, targetId, settings, now = new Date()) => {
  const target = resolveState(flow.definition, targetId, caseSubject(application))
  if (!target) throw new Error(`Workflow v${flow.version} has no state “${targetId}” for ${application.loanType} loans.`)
  const changes = {
    state: target.id,
    workflowVersion: flow.version,
    status: flow.analysis.categories[target.id],
    stateEnteredAt: now,
    stateAssignee: null,
  }
  if (target.type === 'offer') {
    if (!settings?.offers) throw new Error('Entering the offer state needs the offer settings (its deadline).')
    changes.offerExpiresAt = new Date(now.getTime() + settings.offers.expiryDays * 86400000)
  }
  return { target, changes }
}

/** A state's way on for this product: its first move. */
const moveOf = (state) => (state?.actions || []).find((action) => action.kind === 'move') || null

/** Every state the forward edges reach from `id`, in the case's product. */
const laterStates = (definition, id, product) => {
  const found = new Set()
  const stack = [id]
  while (stack.length) {
    const state = resolveState(definition, stack.pop(), product)
    for (const edge of forwardEdges(state)) {
      const next = resolveState(definition, edge.to, product)
      if (next && !found.has(next.id)) {
        found.add(next.id)
        stack.push(next.id)
      }
    }
  }
  return found
}

/** The steps between the current state and the first one holding an action of `kinds`, for "finish these first". */
const stepsBefore = (definition, state, product, kinds) => {
  const steps = []
  let current = state
  const seen = new Set()
  while (current && !seen.has(current.id)) {
    seen.add(current.id)
    if ((current.actions || []).some((action) => kinds.includes(action.kind))) return steps
    steps.push(current)
    const move = moveOf(current)
    current = move ? resolveState(definition, move.to, product) : null
  }
  return null
}

const requireStepsDone = (definition, state, product, kinds) => {
  const steps = stepsBefore(definition, state, product, kinds)
  if (steps?.length) fail(409, `Finish these stages first: ${steps.map(stepName).join(', ')}.`, 'stages_incomplete')
}

/** Clears the recorded progress of `from` and every later step in the same part of the journey. */
const progressWithout = (flow, application, fromId) => {
  const phase = flow.analysis.phases[fromId]
  const cleared = [fromId, ...laterStates(flow.definition, fromId, application.loanType)].filter((id) => flow.analysis.phases[id] === phase)
  const stageProgress = { ...(application.stageProgress || {}) }
  cleared.forEach((id) => delete stageProgress[id])
  return stageProgress
}

// ---------------------------------------------------------------------------
// Graph actions
// ---------------------------------------------------------------------------

/** The permissions a work stage's own work needs, beyond its actions' (loanTerms.js, underwriting.js). */
const WORK_PERMISSIONS = { terms: ['cases.work'], underwriting: ['cases.work', 'legal.verify'] }

/**
 * Whether `viewer` works on cases in `state`: someone who may take one of its actions (on
 * the offer, record the acceptance; on a work stage, do its work — the loan terms
 * `cases.work`, underwriting `cases.work` or `legal.verify`) and, where the state names
 * roles, holds one of them. Admins work everywhere. What decides which cases staff see
 * (visibility.js) and which they may change (findVisibleApplication, workflowView.readOnly);
 * who may take or be assigned a case is worksOn's.
 *
 * Given the state's workflow `definition`: on a version with no underwriting stage, the legal
 * sign-off holds approval, so `legal.verify` works any state that approves or recommends.
 */
export const worksOnStage = (viewer, state, definition = null) => {
  if (!state || state.type === 'final') return false
  if (viewer.role === 'admin') return true
  if (state.roles?.length && !state.roles.includes(viewer.role)) return false
  const held = (permission) => Boolean(viewer.permissions?.includes(permission))
  if (state.type === 'offer') return held('offers.record')
  if ((WORK_PERMISSIONS[state.work] || []).some(held)) return true
  if (held('legal.verify') && definition && !definition.states?.some((entry) => entry.work === 'underwriting') && (state.actions || []).some((action) => ['approve', 'recommend'].includes(action.kind))) return true
  return (state.actions || []).some((action) => held(actionPermission(action)))
}

/**
 * Who holds a case at its stage: whoever took it there; at a stage that names no roles,
 * failing that, the case's officer. Null when nobody does.
 */
export const caseHolder = (application, state) => application.stateAssignee || (state?.roles?.length ? null : application.assignedOfficer) || null

/**
 * Whether `viewer` may change the case at its current stage: they hold it there (took it,
 * or were handed it). Administrators always; nobody on a closed case.
 */
export const holdsCase = (viewer, application, state) => {
  if (viewer.role === 'admin') return true
  if (!state || state.type === 'final') return false
  if (caseHolder(application, state) === viewer.id) return true
  // A legal officer takes the legal checks, not the case: theirs alongside its holder.
  return legalOnly(viewer) && legalHolderOf(application) === viewer.id
}

/** Someone who verifies (legal.verify) without working cases: they take the legal checks, not the case. */
export const legalOnly = (viewer) => Boolean(viewer.permissions?.includes('legal.verify')) && !viewer.permissions?.includes('cases.work')

/** Who took the legal checks at the case's current stage, or null. */
export const legalHolderOf = (application) => {
  const holder = application.checks?.legalHolder
  return holder?.state === application.state ? holder.id : null
}

export const requireHoldsCase = (viewer, application, state) => {
  if (!holdsCase(viewer, application, state)) fail(403, 'Take the case first: only the person who has taken it at this stage can change it.', 'not_taken')
}

/**
 * Whether `viewer` may work a case in `state` themselves: take it, be assigned it, have it in
 * their queue. Someone who may take one of its actions (on the offer, record the acceptance)
 * and, where the state names roles, holds one of them. Narrower than worksOnStage, which also
 * counts a work stage's own permissions (a legal officer verifies at Underwriting but doesn't
 * become the case's officer there). Admins work everywhere.
 */
export const worksOn = (viewer, state) => {
  if (!state || state.type === 'final') return false
  if (viewer.role === 'admin') return true
  if (state.roles?.length && !state.roles.includes(viewer.role)) return false
  if (state.type === 'offer') return Boolean(viewer.permissions?.includes('offers.record'))
  return (state.actions || []).some((action) => viewer.permissions?.includes(actionPermission(action)))
}

/**
 * The branch `viewer` picks an unbranched case up for by taking `action` on it (visibility.js),
 * or null: the first staff member with a branch to act on it, by any action but a note.
 * Administrators, customers, partner staff and the system never do.
 */
export const claimingBranch = (viewer, application, action) =>
  !application.branchId && viewer.branchId && !['admin', 'customer'].includes(viewer.role) && viewer.scope !== 'partner' && action !== 'note' ? viewer.branchId : null

export { seesBranch }

/**
 * Who a case can be assigned to at the stage it is in: active staff whose role works on that
 * stage (worksOn: the stage's roles, and the permission for one of its actions), whose amount
 * range takes the case, and, where the stage's decision needs a second person (four eyes),
 * not the one who brought it in or recommended it. Administrators work on every stage, so
 * they take a case themselves rather than being offered here. Each comes with how many open
 * cases they already have, to spread the work.
 * Returns { state, people: [{ id, name, role, roleLabel, openCases }] }.
 */
export const stageAssignees = async (application, { db = null, state: given = null, branchId = application.branchId } = {}) => {
  const conn = db || (await getDb())
  const state = given || (await locate(application, conn)).state
  const roles = await listRoles()
  const fourEyes = (state.actions || []).some((action) => action.options?.fourEyes)
  const recommendation = fourEyes ? await latestRecommendation(conn, application.id) : null
  const excluded = new Set(fourEyes ? [application.sourcedBy, recommendation?.officerId].filter(Boolean) : [])
  const inRange = (person) => application.amount >= (person.approvalMin ?? 0) && (person.approvalMax == null || application.amount <= person.approvalMax)
  const staff = await conn
    .select({ id: users.id, name: users.name, role: users.role, branchId: users.branchId, approvalMin: users.approvalMin, approvalMax: users.approvalMax })
    .from(users)
    .where(and(eq(users.status, 'active'), ne(users.role, 'admin')))
  const qualified = staff
    // Only those who would see the case: its branch (`branchId`), or staff at no branch.
    .filter((person) => seesBranch(person, branchId))
    .map((person) => ({ person, role: roles.find((entry) => entry.key === person.role) }))
    .filter(({ person, role }) => role && !excluded.has(person.id) && inRange(person) && worksOn({ role: person.role, permissions: role.permissions }, state))
  const ids = qualified.map(({ person }) => person.id)
  const loads = ids.length
    ? await conn
        .select({ id: applications.assignedOfficer, count: sql`count(*)` })
        .from(applications)
        .where(and(inArray(applications.assignedOfficer, ids), inArray(applications.status, OPEN_STATUSES)))
        .groupBy(applications.assignedOfficer)
    : []
  const openCases = Object.fromEntries(loads.map((row) => [row.id, Number(row.count) || 0]))
  return {
    state,
    people: qualified
      .map(({ person, role }) => ({ id: person.id, name: person.name, role: person.role, roleLabel: role.label, openCases: openCases[person.id] || 0 }))
      .sort((a, b) => a.name.localeCompare(b.name)),
  }
}

/**
 * The cases in `viewer`'s queue, as a query condition: open cases in states they work on,
 * not waiting on the applicant, and not taken by someone else — in a state that names
 * roles, by whoever took it there; otherwise by the case's officer.
 */
export const queueCondition = async (viewer) => {
  const db = await getDb()
  const versions = (await db.selectDistinct({ version: applications.workflowVersion }).from(applications).where(notInArray(applications.state, SYSTEM_FINAL_IDS)))
    .map((row) => row.version)
    .filter(Boolean)
  const flows = await Promise.all(versions.map((version) => getWorkflowVersion(version)))
  const parts = []
  for (const flow of flows) {
    const mine = flow.definition.states.filter((state) => worksOn(viewer, state))
    const byRole = mine.filter((state) => state.roles?.length).map((state) => state.id)
    const byPermission = mine.filter((state) => !state.roles?.length).map((state) => state.id)
    const version = eq(applications.workflowVersion, flow.version)
    if (byRole.length) parts.push(and(version, inArray(applications.state, byRole), or(isNull(applications.stateAssignee), eq(applications.stateAssignee, viewer.id))))
    if (byPermission.length) parts.push(and(version, inArray(applications.state, byPermission), or(isNull(applications.assignedOfficer), eq(applications.assignedOfficer, viewer.id))))
  }
  if (!parts.length) return sql`false`
  return and(or(...parts), ne(applications.status, 'info_requested'))
}

/** The action's permission, and one of the state's roles where it names any. Admins always. */
const authorize = (viewer, state, action) => {
  if (viewer.role === 'admin') return
  const roles = state.roles || []
  if (roles.length && !roles.includes(viewer.role)) fail(403, `Your role can’t complete “${stepName(state)}”.`, 'forbidden')
  requireCase(viewer, actionPermission(action))
}

const assertFourEyes = async (tx, viewer, application) => {
  const recommendation = await latestRecommendation(tx, application.id)
  if (recommendation?.officerId === viewer.id) fail(403, 'A different person must decide a case you recommended.', 'four_eyes')
  if (application.sourcedBy === viewer.id) fail(403, 'A different person must decide a case you brought in.', 'four_eyes')
}

/** Finds the current state's action an older action name stands for, with the errors those names always gave. */
const resolveLegacyAction = (flow, state, application, input) => {
  const { definition } = flow
  const product = caseSubject(application)
  const find = (predicate) => (state.actions || []).find(predicate) || null
  switch (input.action) {
    case 'start_review': {
      const action = find((entry) => entry.kind === 'move' && entry.options?.claim)
      if (!action) fail(409, 'Only a newly submitted case can be started.', 'invalid_state')
      return action
    }
    case 'recommend': {
      const direct = find((entry) => entry.kind === 'recommend')
      if (direct) return direct
      const single = find((entry) => (input.verdict === 'decline' ? entry.kind === 'reject' : entry.kind === 'approve') && entry.options?.singleStep)
      if (single) return single
      if (flow.analysis.phases[state.id] === 'review' && state.id !== definition.start) requireStepsDone(definition, state, product, ['recommend', 'approve'])
      return fail(409, 'Start the review before recommending.', 'invalid_state')
    }
    case 'decide': {
      const kinds = { approve: 'approve', decline: 'reject', return: 'return' }
      if (!kinds[input.verdict]) fail(400, 'Choose approve, decline or send back.', 'invalid_input')
      const action = find((entry) => entry.kind === kinds[input.verdict] && !entry.options?.singleStep)
      if (action) return action
      if (flow.analysis.categories[state.id] === 'pending_approval') requireStepsDone(definition, state, product, ['approve', 'reject'])
      return fail(409, 'This case is not waiting for a decision.', 'invalid_state')
    }
    case 'mark_disbursed': {
      const action = find((entry) => entry.kind === 'pay_out')
      if (action) return action
      if (state.type === 'offer') fail(409, 'The customer must accept the offer before it is paid out.', 'invalid_state')
      if (flow.analysis.phases[state.id] !== 'review') requireStepsDone(definition, state, product, ['pay_out'])
      return fail(409, 'Only an approved loan can be marked as paid out.', 'invalid_state')
    }
    case 'complete_stage': {
      const stage = stateById(definition, input.stage)
      if (!stage?.trackProgress || !appliesTo(stage, product)) fail(400, 'This stage isn’t part of this case’s flow.', 'invalid_input')
      if (stage.id === state.id) return moveOf(state)
      if (flow.analysis.phases[stage.id] === flow.analysis.phases[state.id] && laterStates(definition, state.id, product).has(stage.id)) {
        fail(409, `Finish “${stepName(state)}” first.`, 'stage_order')
      }
      if (application.stageProgress?.[stage.id]?.done) fail(409, 'Every stage here is already done.', 'invalid_state')
      return fail(409, `“${stepName(stage)}” can only be done ${PHASES[flow.analysis.phases[stage.id]].toLowerCase()}.`, 'invalid_state')
    }
    default:
      return null
  }
}

/**
 * Whether a workflow version has an underwriting stage (underwriting.js): there, approval waits
 * for the assets as underwriting records them; older versions keep appraisal.js's holds.
 */
const hasUnderwriting = (definition) => (definition?.states || []).some((entry) => entry.work === 'underwriting')

/** What holds an approval on this version, in one phrase; null when nothing does. */
const approvalHoldFor = (definition, application, documents, catalog, workflowSettings) =>
  hasUnderwriting(definition) ? assetHold(application, catalog, workflowSettings, { documents }) : approvalHold(application, documents, catalog, workflowSettings)

/** What holds a recommendation to approve (or leaving an appraisal stage): the valuations. */
const valuationHoldFor = (definition, application, catalog, workflowSettings) =>
  hasUnderwriting(definition) ? assetHold(application, catalog, workflowSettings, { only: 'valuation' }) : valuationHold(application, catalog, workflowSettings)

/** Runs a graph action: checks who and what, does the action's own work, and enters its target. */
const runTransition = async (tx, viewer, application, flow, state, action, input, settings) => {
  if (!action) fail(400, 'Unknown action.', 'invalid_input')
  const kind = ACTION_KINDS[action.kind]
  authorize(viewer, state, action)
  if (application.status === 'info_requested') fail(409, 'This case is waiting on the applicant. Cancel the request, or wait for their reply.', 'invalid_state')

  const verdict = action.kind === 'recommend' ? input.verdict : null
  if (action.kind === 'recommend' && !['approve', 'decline'].includes(verdict)) fail(400, 'Choose approve or decline.', 'invalid_input')
  const rationale =
    action.kind === 'recommend'
      ? reason(input.rationale, 'Explain the recommendation for the approver.')
      : ['approve', 'reject'].includes(action.kind)
        ? reason(input.rationale, 'Explain the decision.')
        : action.kind === 'return' || action.options?.requireNote
          ? reason(input.rationale ?? input.reason ?? input.note, 'Say why the case is being sent back.')
          : text(input.note ?? input.reference, 1000)
  const recommendTerms = action.kind === 'recommend' && verdict === 'approve' ? terms(application, input, settings) : null
  // Leaving the Appraisal stage forward needs every pledged item valued; so does recommending
  // approval, in case a valuation was taken back since (appraisal.js). A decline never waits.
  if ((state.appraisal && kind?.forward && action.kind !== 'reject') || recommendTerms) {
    const hold = valuationHoldFor(flow.definition, application, settings.collateralCatalog, settings.workflow)
    if (hold) fail(409, `${recommendTerms ? 'Recommending approval' : 'Moving on'} waits for ${hold}.`, 'valuation_incomplete')
  }

  // Leaving the terms stage forward waits for valid terms (loanTerms.js). A decline — a reject,
  // or a recommendation to decline — never waits.
  const declining = action.kind === 'reject' || (action.kind === 'recommend' && verdict === 'decline')
  if (state.work === 'terms' && kind?.forward && !declining && termsHold(application, productFor(application, settings.products))) {
    fail(409, 'Moving on waits for the loan terms.', 'terms_incomplete')
  }

  // Leaving underwriting forward waits for each section it has: valuation and legal
  // verification of every asset, and every required document verified (underwriting.js).
  if (state.work === 'underwriting' && kind?.forward && !declining) {
    const documents = await tx.select().from(applicationDocuments).where(eq(applicationDocuments.applicationId, application.id))
    const { hold } = underwritingStatus(application, documents, productFor(application, settings.products), settings.collateralCatalog, settings.workflow)
    if (hold) fail(409, `Moving on waits for: ${hold}.`, 'underwriting_incomplete')
  }

  const neededChecks = [...(state.requiredChecks || []), ...(action.kind === 'recommend' && verdict !== 'approve' ? [] : action.options?.checks || [])]
  const missing = [...new Set(neededChecks)].filter((key) => !application.checks?.[key]?.done)
  if (missing.length) {
    const label = (key) => (flow.definition.checklist || []).find((check) => check.key === key)?.label?.toLowerCase() || key
    fail(400, `Complete these checks first: ${missing.map(label).join(', ')}.`, 'checks_incomplete')
  }
  if (action.options?.fourEyes) await assertFourEyes(tx, viewer, application)
  // A workflow may let the first stage approve: there, a case still on the pre-approval route
  // gets its offer without a review, so it needs the same credit report as issue_offer.
  if (action.kind === 'approve' && state.id === flow.definition.start && isOnPreApprovalRoute(application)) await requireUsableReport(tx, application)
  if (awaitsDocuments(action, verdict)) {
    const outstanding = await outstandingDocuments(tx, application, state, settings.documentKinds, flow.definition)
    if (outstanding.length) fail(409, `These documents must be signed or received before the case moves on: ${outstanding.join(', ')}.`, 'documents_outstanding')
  }

  const changes = {}
  let event
  const result = { kind: action.kind }
  if (state.trackProgress && kind.forward) {
    changes.stageProgress = { ...(application.stageProgress || {}), [state.id]: { done: true, note: rationale || null, by: viewer.id, byName: viewer.name, at: new Date().toISOString() } }
  }

  if (action.kind === 'move') {
    if (action.options?.claim) {
      if (!application.assignedOfficer) requireAssignmentRange(viewer, application)
      changes.assignedOfficer = application.assignedOfficer || viewer.id
      event = { type: 'status', message: 'Review started', visibleToCustomer: true }
      // A pre-approved case taken into the usual review leaves the pre-approval route.
      if (isOnPreApprovalRoute(application)) {
        changes.preApproval = leftRoute(application, 'An officer started the usual review.', viewer)
        event.message = 'Review started (taken off the pre-approval route)'
      }
    } else {
      event = { type: state.trackProgress ? 'stage' : 'status', message: state.trackProgress ? `${stepName(state)}: done${rationale ? ` (${rationale})` : ''}` : `${action.label}${rationale ? ` (${rationale})` : ''}` }
    }
  } else if (action.kind === 'return') {
    changes.stageProgress = progressWithout(flow, application, actionTarget(flow.definition, action, caseSubject(application)).id)
    event = { type: 'decision', message: `Sent back for more work: ${rationale}` }
  } else if (action.kind === 'recommend') {
    await tx.insert(appraisals).values({
      applicationId: application.id,
      kind: 'recommendation',
      verdict,
      amount: recommendTerms?.amount ?? null,
      tenure: recommendTerms?.tenure ?? null,
      conditions: text(input.conditions, 2000) || null,
      rationale,
      officerId: viewer.id,
      officerName: viewer.name,
    })
    changes.assignedOfficer = application.assignedOfficer || viewer.id
    event = { type: 'recommendation', message: `Recommended ${verdict === 'approve' ? `approval of K${recommendTerms.amount.toLocaleString()} over ${recommendTerms.tenure} months` : 'decline'}: ${rationale}` }
    result.recommended = true
  } else if (action.kind === 'approve' || action.kind === 'reject') {
    Object.assign(result, await decision(tx, viewer, application, action, input, rationale, settings, flow, changes))
    event = result.event
  } else if (action.kind === 'pay_out') {
    const open = openConditions(application)
    if (open.length) fail(409, `Tick off the offer’s conditions first: ${open.map((condition) => condition.text).join('; ')}.`, 'conditions_open')
    // The schedule runs from the payout date once the money is out.
    if (application.terms) changes.terms = { ...application.terms, paidOutOn: lusakaDate() }
    event = { type: 'status', message: rationale ? `Paid out (${rationale})` : 'Paid out', visibleToCustomer: true }
  }

  // A return to a state that's off goes to the one before it; entering passes the rest through.
  const { target, changes: entry } = entryChanges(flow, application, actionTarget(flow.definition, action, caseSubject(application))?.id || action.to, settings)
  result.handToLms = Boolean(target.handToLms)
  result.enteredOffer = target.type === 'offer'
  // Starting the review (a claiming move) takes the case into the stage it enters, where they work it.
  if (action.options?.claim && target.roles?.length && worksOn(viewer, target)) entry.stateAssignee = viewer.id
  return { changes: { ...changes, ...entry }, event, result, target }
}

/** Approve or reject: the terms, the approver's band, the appraisal record and the customer's message. */
const decision = async (tx, viewer, application, action, input, rationale, settings, flow, changes) => {
  const singleStep = Boolean(action.options?.singleStep)
  const recommendation = singleStep ? null : await latestRecommendation(tx, application.id)
  const conditions = text(input.conditions, 2000) || recommendation?.conditions || null
  const record = (verdict, approved) =>
    tx.insert(appraisals).values({
      applicationId: application.id,
      // With one person deciding, their recommendation is the decision (as it always was).
      kind: singleStep ? 'recommendation' : 'decision',
      verdict,
      amount: approved?.amount ?? null,
      tenure: approved?.tenure ?? null,
      conditions,
      rationale,
      officerId: viewer.id,
      officerName: viewer.name,
    })

  if (action.kind === 'reject') {
    await record('decline', null)
    changes.decidedAt = new Date()
    if (singleStep) changes.assignedOfficer = application.assignedOfficer || viewer.id
    return {
      decided: 'declined',
      event: { type: 'decision', message: `Declined: ${rationale}`, customerMessage: 'We were not able to approve this application.', visibleToCustomer: true },
      notify: { headline: 'An update on your application', body: 'We were not able to approve your application this time. You are welcome to apply again in future.' },
    }
  }

  // The appraisal first, as the workspace asks: on a version with an underwriting stage, each
  // asset valued and legally verified as underwriting records it (underwriting.js); on older
  // ones, every collateral item valued, and every item and proof file verified (appraisal.js).
  const documents = await tx.select().from(applicationDocuments).where(eq(applicationDocuments.applicationId, application.id))
  const hold = approvalHoldFor(flow.definition, application, documents, settings.collateralCatalog, settings.workflow)
  if (hold) fail(409, `Approval waits for ${hold}.`, 'approval_held')

  const approved = terms(application, { amount: input.amount ?? recommendation?.amount, tenure: input.tenure ?? recommendation?.tenure }, settings)
  const min = viewer.approvalMin ?? 0
  const max = viewer.approvalMax ?? null
  if (approved.amount < min) fail(403, `You can only approve amounts of K${min.toLocaleString()} or more.`, 'under_limit')
  if (max != null && approved.amount > max) fail(403, `Approvals above K${max.toLocaleString()} are outside your limit.`, 'over_limit')
  await record('approve', approved)

  Object.assign(changes, { decidedAt: new Date(), approvedAmount: approved.amount, approvedTenure: approved.tenure })
  // The conditions, as a checklist the loan isn't booked or paid out without (conditions.js).
  changes.checks = { ...(application.checks || {}), conditions: parseConditions(conditions) }
  if (singleStep) changes.assignedOfficer = application.assignedOfficer || viewer.id
  if (application.terms?.summary) {
    Object.assign(changes, { totalRepayable: application.terms.summary.totalRepayable, monthlyInstalment: application.terms.summary.instalment })
  } else if (approved.amount !== application.amount || approved.tenure !== application.tenure) {
    const price = priceLoan(approved.amount, approved.tenure, productFor(application, settings.products))
    Object.assign(changes, { totalRepayable: price.total, monthlyInstalment: price.monthly })
  }
  const toOffer = actionTarget(flow.definition, action, caseSubject(application))?.type === 'offer'
  return {
    decided: 'approved',
    approved: true,
    event: { type: 'decision', message: `Approved K${approved.amount.toLocaleString()} over ${approved.tenure} months${conditions ? `. Conditions: ${conditions}` : ''}`, visibleToCustomer: true },
    notify: {
      headline: 'Your loan has been approved',
      body: toOffer
        ? `Good news: your application has been approved for K${approved.amount.toLocaleString()} over ${approved.tenure} months. Sign in to review and accept the offer within ${settings.offers.expiryDays} days.`
        : `Good news: your application has been approved for K${approved.amount.toLocaleString()} over ${approved.tenure} months. We will contact you about the next steps.`,
    },
  }
}

// ---------------------------------------------------------------------------
// Actions available in any state
// ---------------------------------------------------------------------------

// ---------------------------------------------------------------------------
// Pre-approved partner loans (src/config/partners.js)
// ---------------------------------------------------------------------------

/** The case's pre-approval record, taken off the route to the usual review. */
const leftRoute = (application, reason, viewer) => ({ ...application.preApproval, stage: 'review', reason, movedBy: viewer?.name || null, at: new Date().toISOString() })

/** The offer state the workflow's approval leads to, for this case; null when there is none. */
const offerTargetOf = (definition, application) => {
  const subject = caseSubject(application)
  for (const state of definition.states || []) {
    for (const action of state.actions || []) {
      if (action.kind !== 'approve') continue
      const target = actionTarget(definition, action, subject)
      if (target?.type === 'offer') return target
    }
  }
  return null
}

/**
 * Why the offer can't be issued on a pre-approved case yet, or null when it can: the partner
 * has confirmed, pre-screening didn't recommend a decline, and the issuer didn't bring the case
 * in. Approval limits don't apply: the MoU (and the product's pre-approved limit) set them.
 * The latest credit report must be usable too (crb/usable.js): issueBlocker adds that.
 */
const routeBlocker = async (db, viewer, application, flow) => {
  const stage = application.preApproval?.stage
  if (stage === 'prescreen') return 'Pre-screening hasn’t finished yet.'
  if (stage === 'partner') return `Waiting for ${application.preApproval.partnerName} to confirm the applicant works there.`
  if (stage !== 'issue' || application.status !== 'submitted' || application.state !== flow.definition.start) return 'This case isn’t waiting for its offer.'
  if (!offerTargetOf(flow.definition, application)) return 'The workflow has no offer to send: approvals here don’t lead to an offer.'
  if (application.sourcedBy && application.sourcedBy === viewer.id) return 'A different person must issue the offer on a case you brought in.'
  const [prescreen] = await db.select({ outcome: prescreens.outcome }).from(prescreens).where(eq(prescreens.applicationId, application.id)).limit(1)
  if (!prescreen) return 'Pre-screening hasn’t finished yet.'
  if (prescreen.outcome === 'decline') return 'The credit rules recommend a decline: send it to full review.'
  return null
}

const issueBlocker = async (db, viewer, application, flow) =>
  (await routeBlocker(db, viewer, application, flow)) || (await creditReportCheck(db, application)).message

const UTILITY = {
  /**
   * Issues the offer on a pre-approved case the partner confirmed: the decision is recorded
   * as an approval would be, and the case enters the offer state its workflow's approval
   * leads to. The handler then sends the offer documents and tells the customer.
   */
  async issue_offer(tx, viewer, application, input, ctx) {
    requireCase(viewer, 'offers.issue')
    const blocker = await routeBlocker(tx, viewer, application, ctx.flow)
    if (blocker) fail(blocker.startsWith('A different person') ? 403 : 409, blocker, blocker.startsWith('A different person') ? 'four_eyes' : 'invalid_state')
    const { reportId } = await requireUsableReport(tx, application)
    const { settings } = ctx
    const product = productFor(application, settings.products)
    const approved = terms(application, input, settings)
    const cap = product.preApproval?.maxAmount
    if (cap && approved.amount > cap) fail(400, `The pre-approved limit is K${cap.toLocaleString()}.`, 'invalid_amount')
    const { partnerName, mouReference, partnerDecision } = application.preApproval
    const conditions = text(input.conditions, 2000) || null
    const rationale = `Pre-approved under the ${partnerName} MoU${mouReference ? ` (${mouReference})` : ''}; employment confirmed by ${partnerDecision?.byName || partnerName}.`
    await tx.insert(appraisals).values({
      applicationId: application.id,
      kind: 'decision',
      verdict: 'approve',
      amount: approved.amount,
      tenure: approved.tenure,
      conditions,
      rationale,
      officerId: viewer.id,
      officerName: viewer.name,
    })
    const target = offerTargetOf(ctx.flow.definition, application)
    const { changes: entry } = entryChanges(ctx.flow, application, target.id, settings)
    const changes = {
      ...entry,
      decidedAt: new Date(),
      approvedAmount: approved.amount,
      approvedTenure: approved.tenure,
      assignedOfficer: application.assignedOfficer || viewer.id,
      checks: { ...(application.checks || {}), conditions: parseConditions(conditions) },
      preApproval: { ...application.preApproval, stage: 'issued', issued: { by: viewer.id, byName: viewer.name, at: new Date().toISOString() } },
    }
    if (approved.amount !== application.amount || approved.tenure !== application.tenure) {
      const price = priceLoan(approved.amount, approved.tenure, product)
      Object.assign(changes, { totalRepayable: price.total, monthlyInstalment: price.monthly })
    }
    return {
      changes,
      event: { type: 'decision', message: `Offer issued: K${approved.amount.toLocaleString()} over ${approved.tenure} months, pre-approved under the ${partnerName} MoU${conditions ? `. Conditions: ${conditions}` : ''}`, visibleToCustomer: true },
      kind: 'issue_offer',
      decided: 'approved',
      approved: true,
      handToLms: Boolean(target.handToLms),
      enteredOffer: true,
      auditDetail: { creditReportId: reportId },
      notify: {
        headline: 'Your loan has been approved',
        body: `Good news: your application has been approved for K${approved.amount.toLocaleString()} over ${approved.tenure} months. Sign in to review and accept the offer within ${settings.offers.expiryDays} days.`,
      },
    }
  },

  /** Takes a pre-approved case off the route, to the usual review. */
  async leave_pre_approval(tx, viewer, application, input) {
    requireCase(viewer, 'offers.issue')
    if (!ACTIVE_PRE_APPROVAL_STAGES.includes(application.preApproval?.stage)) fail(409, 'This case isn’t on the pre-approval route.', 'invalid_state')
    const why = reason(input.rationale ?? input.reason, 'Say why it needs the full review.')
    const { refusal } = await creditReportCheck(tx, application)
    return {
      changes: { preApproval: leftRoute(application, why, viewer) },
      event: { type: 'status', message: `Taken off the pre-approval route for the usual review: ${why}` },
      // Whether the credit report would have allowed the offer, for the audit only.
      auditDetail: refusal ? { creditReport: refusal } : {},
    }
  },

  /** Someone takes a case, or a manager hands it to a colleague who can act at its stage. */
  async assign(tx, viewer, application, input, ctx) {
    if (ctx.state.type === 'final') fail(409, 'This case is closed.', 'invalid_state')
    const officerId = input.officerId || viewer.id
    // Taking it is anyone's who works cases; handing it to someone else is a manager's (cases.assign).
    requireCase(viewer, officerId === viewer.id ? 'cases.work' : 'cases.assign')
    const [person] = await tx.select().from(users).where(eq(users.id, officerId)).limit(1)
    if (!person || person.status !== 'active') fail(400, 'Choose an active member of staff.', 'invalid_officer')
    // Their amount range first: it says exactly why, where "can't act here" would not.
    requireAssignmentRange(person, application)
    // The branch the case is at once this is done (assigning picks an unbranched case up, for
    // the assigner's branch, else the assignee's): nobody is handed a case they couldn't open.
    const branchId = application.branchId || claimingBranch(viewer, application, 'assign') || (person.branchId && person.role !== 'admin' ? person.branchId : null)
    if (!seesBranch(person, branchId)) fail(400, `${person.name} works at another branch and can’t see this case.`, 'invalid_officer')
    if (officerId === viewer.id) {
      // Taking it themselves: they must work on this stage, within their amount range.
      if (!worksOn(viewer, ctx.state)) fail(403, `Your role doesn’t work on “${stepName(ctx.state)}”.`, 'forbidden')
    } else if (!(await stageAssignees(application, { db: tx, state: ctx.state, branchId })).people.some((entry) => entry.id === person.id)) {
      // Anyone else: only someone who can act at this stage (stageAssignees says who).
      fail(400, `${person.name} can’t act on “${stepName(ctx.state)}” for this case. Choose someone who works on this stage.`, 'invalid_officer')
    }
    return {
      changes: { assignedOfficer: person.id, stateAssignee: person.id, ...(!application.branchId && branchId ? { branchId } : {}) },
      event: { type: 'assignment', message: person.id === viewer.id ? `${viewer.name} took the case` : `Assigned to ${person.name}` },
    }
  },

  /** Takes the case from its state's queue: theirs to work in this state (and the case's officer, if it has none). */
  async take(tx, viewer, application, input, ctx) {
    if (ctx.state.type === 'final') fail(409, 'This case is closed.', 'invalid_state')
    // A legal officer takes the legal checks here, leaving the case with whoever holds it.
    if (legalOnly(viewer) && worksOnStage(viewer, ctx.state, ctx.flow.definition)) {
      const holder = legalHolderOf(application)
      if (holder && holder !== viewer.id) fail(409, 'Someone else has taken the legal checks here.', 'taken')
      return {
        changes: { checks: { ...(application.checks || {}), legalHolder: { id: viewer.id, state: application.state } } },
        event: { type: 'assignment', message: `${viewer.name} took the legal checks (${stepName(ctx.state)})` },
      }
    }
    if (!worksOn(viewer, ctx.state)) fail(403, `Your role doesn’t work on “${stepName(ctx.state)}”.`, 'forbidden')
    const holder = caseHolder(application, ctx.state)
    if (holder && holder !== viewer.id) fail(409, 'Someone else has taken this case here.', 'taken')
    requireAssignmentRange(viewer, application)
    return {
      changes: { stateAssignee: viewer.id, assignedOfficer: application.assignedOfficer || viewer.id },
      event: { type: 'assignment', message: `${viewer.name} took the case (${stepName(ctx.state)})` },
    }
  },

  /** Asks the applicant (or their agent) for something; they answer from their page. */
  async request_info(tx, viewer, application, input, ctx) {
    requireCase(viewer, 'cases.work')
    if (!ctx.state.askApplicant || application.status === 'info_requested') fail(409, 'Information can only be requested while a case is being reviewed.', 'invalid_state')
    // Documents named here are uploaded against their slot, checked by the AI, and replace the earlier copy.
    const wanted = new Set(Array.isArray(input.documents) ? input.documents.map(String) : [])
    const documents = requestableSlots(productFor(application, ctx.settings?.products), application.data)
      .filter((entry) => wanted.has(entry.slot))
      .map(({ slot, label }) => ({ slot, label }))
    const message = documents.length && !text(input.message, 2000) ? `Please send a new copy of: ${documents.map((entry) => entry.label).join(', ')}.` : reason(input.message, 'Say what the applicant needs to send or explain.')
    return {
      changes: { status: 'info_requested', infoRequest: { message, documents, requestedBy: viewer.name, requestedAt: new Date().toISOString() } },
      event: { type: 'info_request', message, visibleToCustomer: true },
      notify: { headline: 'We need something from you', body: `Please send us the following so we can continue with your application: ${message}` },
    }
  },

  /** Saves the loan terms the appraiser structured; only while the case is at the terms stage. */
  async save_terms(tx, viewer, application, input, ctx) {
    requireCase(viewer, 'cases.work')
    if (ctx.state.work !== 'terms') fail(409, 'The loan terms are set at the appraisal stage.', 'invalid_state')
    const product = productFor(application, ctx.settings.products)
    const { terms, errors } = checkTerms(input.terms && typeof input.terms === 'object' ? input.terms : defaultTerms(product, application), product)
    if (Object.keys(errors).length) fail(400, 'Check the loan terms.', 'invalid_terms', { errors })
    const summary = summarizeTerms(terms)
    const money = (value) => `K${value.toLocaleString('en-US', { maximumFractionDigits: 2 })}`
    return {
      changes: { terms: { ...terms, summary, savedBy: viewer.id, savedByName: viewer.name, savedAt: new Date().toISOString() } },
      event: {
        type: 'note',
        message: `Loan terms saved: ${money(terms.amount)} over ${terms.tenure} months, ${terms.annualRate}% a year (${terms.calculation === 'reducing' ? 'reducing balance' : 'flat'}), ${summary.periods} instalments of ${money(summary.instalment)}`,
      },
      auditDetail: { amount: terms.amount, tenure: terms.tenure },
    }
  },

  /** Withdraws a request to the applicant that is no longer needed. */
  async cancel_request(tx, viewer, application, input, ctx) {
    requireCase(viewer, 'cases.work')
    requireStatus(application, ['info_requested'], 'Nothing is waiting on the applicant.')
    return {
      changes: { status: ctx.flow.analysis.categories[ctx.state.id], infoRequest: null },
      event: { type: 'info_request', message: `Request to the applicant withdrawn${text(input.reason, 500) ? `: ${text(input.reason, 500)}` : ''}`, customerMessage: 'We no longer need anything from you for now.', visibleToCustomer: true },
    }
  },

  /** Ticks or clears a checklist item. */
  async check(tx, viewer, application, input, ctx) {
    requireCase(viewer, 'cases.work')
    const listed = [...(ctx.state.requiredChecks || []), ...(ctx.state.actions || []).flatMap((action) => action.options?.checks || [])]
    if (!['submitted', 'in_review', 'info_requested'].includes(application.status) && !listed.includes(input.check)) {
      fail(409, 'The checklist is locked once a recommendation is made.', 'invalid_state')
    }
    const item = (ctx.flow.definition.checklist || []).find((check) => check.key === input.check)
    if (!item) fail(400, 'Unknown check.', 'invalid_input')
    const done = Boolean(input.done)
    const note = text(input.note, 500)
    const checks = { ...(application.checks || {}), [input.check]: { done, note, by: viewer.name, at: new Date().toISOString() } }
    return {
      changes: { checks },
      event: { type: 'check', message: `${item.label}: ${done ? 'done' : 'reopened'}${note ? ` (${note})` : ''}` },
    }
  },

  /**
   * The customer accepted the offer in person: the agent or officer enters the code the
   * customer received by email, as proof it was them.
   */
  async record_acceptance(tx, viewer, application, input, ctx, context) {
    requireCase(viewer, 'offers.record')
    if (ctx.state.type !== 'offer') fail(409, 'There is no offer waiting to be accepted.', 'invalid_state')
    if (application.offerExpiresAt && new Date(application.offerExpiresAt) < new Date()) fail(409, 'This offer has expired.', 'offer_expired')
    // The handler checks the customer's code before the transaction (handlers/workflow.js).
    if (!context?.codeVerified) {
      const code = text(input.code, 12)
      if (!code) fail(400, 'Enter the code the customer received by email.', 'invalid_input')
      const otpError = await checkOtp({ email: application.applicantEmail, code, purpose: 'offer' })
      if (otpError) fail(otpError.status, otpError.message.replace('The code entered', 'The customer’s code'), 'invalid_code')
    }
    // With signing on, the handler has the customer sign first (signing.js) and passes the result.
    const signature = ctx.settings.offers.requireSignature ? await signatureFor(tx, application.id, input.signatureId) : null
    if (ctx.settings.offers.requireSignature && !signature) fail(400, 'The customer needs to sign the offer first.', 'signature_required')
    const { target, changes } = entryChanges(ctx.flow, application, ctx.state.offer.onAccept, ctx.settings)
    return {
      changes: { ...changes, acceptedAt: new Date() },
      event: {
        type: 'status',
        message: signature ? `Offer accepted and signed by ${signature.signerName}, in person with ${viewer.name}` : `Offer accepted by the customer, recorded by ${viewer.name}`,
        visibleToCustomer: true,
      },
      accepted: true,
      handToLms: Boolean(target.handToLms),
      consumeOtpFor: application.applicantEmail,
    }
  },

  /**
   * Approves the offer at an offer stage that doesn't send the Offer letter, once every
   * document it needs is done (one signed earlier on the same terms counts): on to where
   * acceptance leads, as any acceptance.
   */
  async approve_offer(tx, viewer, application, input, ctx) {
    requireCase(viewer, 'offers.record')
    if (ctx.state.type !== 'offer') fail(409, 'There is no offer waiting here.', 'invalid_state')
    const outstanding = await outstandingDocuments(tx, application, ctx.state, ctx.settings.documentKinds, ctx.flow.definition)
    const approval = offerApproval(application, ctx.state, ctx.flow.definition, outstanding)
    if (approval.expired) fail(409, 'This offer has expired.', 'offer_expired')
    if (approval.offerLetter) fail(409, 'This stage sends the offer letter: the customer accepts it (or record their acceptance).', 'invalid_state')
    if (outstanding.length) fail(409, `These documents must be signed or received first: ${outstanding.join(', ')}.`, 'documents_outstanding')
    const signedNames = (await stageDocumentsOf(application.id, tx)).filter((document) => document.done).map((document) => document.label)
    const { target, changes } = entryChanges(ctx.flow, application, ctx.state.offer.onAccept, ctx.settings)
    await tx.insert(consents).values({
      applicationId: application.id,
      type: 'offer',
      granted: true,
      noticeVersion: `offer:K${application.approvedAmount ?? application.amount}x${application.approvedTenure ?? application.tenure}m:total K${application.totalRepayable}${signedNames.length ? `:signed ${signedNames.join(', ')}` : ''}`,
      method: 'staff_approved',
      capturedBy: viewer.id,
      ip: null,
    })
    return {
      changes: { ...changes, acceptedAt: new Date() },
      event: { type: 'status', message: `Offer approved by ${viewer.name}${signedNames.length ? ` (signed: ${signedNames.join(', ')})` : ''}`, visibleToCustomer: true },
      accepted: true,
      handToLms: Boolean(target.handToLms),
    }
  },

  /** Withdraws the application at the customer's request (recorded by staff). */
  async withdraw(tx, viewer, application, input, ctx) {
    requireCase(viewer, 'offers.record')
    requireStatus(application, WITHDRAWABLE_STATUSES, 'This application can no longer be withdrawn.')
    const why = reason(input.reason, 'Note why the customer is withdrawing.')
    const { changes } = entryChanges(ctx.flow, application, 'withdrawn', ctx.settings)
    return {
      changes: { ...changes, withdrawnAt: new Date(), closedReason: why },
      event: { type: 'status', message: `Withdrawn at the customer’s request: ${why}`, customerMessage: 'The application was withdrawn at your request.', visibleToCustomer: true },
    }
  },

  async note(tx, viewer, application, input) {
    requireCase(viewer, 'applications.note')
    const message = reason(input.message, 'Write the note.')
    return { changes: {}, event: { type: 'note', message } }
  },

  /** Sends the case back to a step it already finished in this part of the journey, undoing it and those after it. */
  async reopen_stage(tx, viewer, application, input, ctx) {
    requireCase(viewer, 'cases.work')
    const stage = stateById(ctx.flow.definition, input.stage)
    if (!stage || !application.stageProgress?.[stage.id]?.done) fail(400, 'This stage isn’t done.', 'invalid_input')
    const { phases } = ctx.flow.analysis
    const sameStretch = phases[stage.id] === phases[ctx.state.id] && laterStates(ctx.flow.definition, stage.id, application.loanType).has(ctx.state.id)
    if (!sameStretch) fail(409, 'This part of the flow is over; the stage can no longer be reopened.', 'invalid_state')
    const why = reason(input.reason, 'Say why the stage is being reopened.')
    const { changes } = entryChanges(ctx.flow, application, stage.id, ctx.settings)
    return {
      changes: { ...changes, status: application.status === 'info_requested' ? 'info_requested' : changes.status, stageProgress: progressWithout(ctx.flow, application, stage.id) },
      event: { type: 'stage', message: `${stepName(stage)}: reopened (${why})` },
    }
  },
}

const loadSettings = async () => ({
  workflow: await getSetting('workflow'),
  offers: await getSetting('offers'),
  products: await getProducts(),
  collateralCatalog: await getCollateralCatalog(),
  // Read here, not in the transaction: the names of documents a state still waits for.
  documentKinds: await listDocumentKinds({ includeRetired: true }),
  // Read here too: the branch's name when an action picks up an unbranched case.
  branches: await listBranches(),
})

/**
 * Applies one action. `input.version` must match the row, so an action taken on a stale
 * screen is refused with a prompt to refresh instead of overwriting a colleague's work.
 * Returns { application, result } where result carries hints for the handler: approved,
 * accepted, handToLms, notify, consumeOtpFor, kind.
 */
const HOLD_FREE = new Set(['assign', 'take', 'note'])

/** Whether staff may approve the offer at `state` themselves, and what still holds it. */
const offerApproval = (application, state, definition, outstanding) => {
  const offerLetter = stateDocuments(state, definition).some((entry) => isOfferDocument(entry.kind))
  const expired = Boolean(application.offerExpiresAt && new Date(application.offerExpiresAt) < new Date())
  return { offerLetter, expired, outstanding, canApprove: !offerLetter && !expired && !outstanding.length }
}

export const applyAction = async (viewer, applicationId, input, context = {}) => {
  const settings = await loadSettings()
  const db = await getDb()
  // Outside the transaction: the first call builds and backfills the workflow, and the
  // case's version is read into the cache so the transaction needs no other connection.
  await getPublishedWorkflow()
  const [current] = await db.select({ workflowVersion: applications.workflowVersion }).from(applications).where(eq(applications.id, applicationId)).limit(1)
  if (current?.workflowVersion) await getWorkflowVersion(current.workflowVersion)

  return db.transaction(async (tx) => {
    const [application] = await tx.select().from(applications).where(eq(applications.id, applicationId)).limit(1)
    if (!application) fail(404, 'Application not found.', 'not_found')
    if (Number(input.version) !== application.version) {
      fail(409, 'Someone else has updated this case. Refresh to see their changes before you continue.', 'stale')
    }
    // Held for its partner (pre-screening, then waiting for the partner): only a system
    // administrator acts on it. Notes, and the customer's own actions, still go through.
    if (input?.action !== 'note' && viewer.role !== 'customer' && heldForPartner(application) && !mayActOnHeldCase(viewer)) fail(409, heldReason(application), 'held_for_partner')
    const { flow, state } = await locate(application, tx)
    const ctx = { flow, state, settings }

    // Changing a case means holding it at its stage. Not for taking or handing it on, a note,
    // a move that takes it as it goes (claim), or the second approver's four-eyes decision.
    // The agent who brought the case in may still withdraw it for the customer.
    const agentWithdrawing = input?.action === 'withdraw' && application.sourcedBy === viewer.id
    if (viewer.role !== 'customer' && !HOLD_FREE.has(input?.action) && !agentWithdrawing) {
      const move = input?.action === 'transition' ? (state.actions || []).find((entry) => entry.id === input.actionId) : !UTILITY[input?.action] ? resolveLegacyAction(flow, state, application, input) : null
      if (!(move?.options?.claim || move?.options?.fourEyes)) requireHoldsCase(viewer, application, state)
    }

    let outcome
    if (UTILITY[input?.action]) {
      const { changes, event, ...hints } = await UTILITY[input.action](tx, viewer, application, input, ctx, context)
      outcome = { changes, event, result: hints }
    } else {
      if (state.type === 'final') fail(409, 'This case is closed.', 'invalid_state')
      const action = input?.action === 'transition' ? (state.actions || []).find((entry) => entry.id === input.actionId) : resolveLegacyAction(flow, state, application, input)
      if (!action && input?.action !== 'transition') fail(400, 'Unknown action.', 'invalid_input')
      outcome = await runTransition(tx, viewer, application, flow, state, action, input, settings)
    }

    const { changes, event, result } = outcome
    // The first staff member with a branch to act on a case with none picks it up for their branch
    // (or, assigned by someone with none, the assignee's: changes.branchId).
    const claim = (!application.branchId && changes?.branchId) || claimingBranch(viewer, application, input?.action)
    const [updated] = await tx
      .update(applications)
      .set({ ...changes, ...(claim ? { branchId: claim } : {}), version: application.version + 1, updatedAt: new Date() })
      .where(and(eq(applications.id, application.id), eq(applications.version, application.version)))
      .returning()
    if (!updated) fail(409, 'Someone else has updated this case. Refresh and try again.', 'stale')

    const { customerMessage, ...entry } = event
    const moved = updated.state !== application.state
    await addEvent(tx, {
      applicationId: application.id,
      actor: viewer,
      fromStatus: updated.status !== application.status ? application.status : null,
      toStatus: updated.status !== application.status ? updated.status : null,
      ...entry,
      detail: { ...(customerMessage ? { customerMessage } : {}), ...(moved ? { fromState: application.state, toState: updated.state } : {}) },
    })
    if (claim) {
      await addEvent(tx, { applicationId: application.id, actor: viewer, type: 'branch', message: `Picked up by ${branchLabel(settings.branches, claim)}`, detail: { from: null, to: claim } })
    }
    return { application: updated, result }
  })
}

/**
 * A move the system makes rather than a person's action: the customer accepting,
 * replying or withdrawing, an offer lapsing, the LMS reporting a payout, the rules
 * declining. Guarded by the row's version (and optionally its state), so it can't
 * overwrite a change made meanwhile. Returns the updated row, or null when it lost.
 */
export const systemTransition = async (db, application, targetId, { changes = {}, event, actor = null, expectState, settings } = {}) => {
  if (expectState && application.state !== expectState) return null
  const flow = await getWorkflowVersion(application.workflowVersion, db)
  // Only the offer state needs the settings (its deadline); system moves never go there,
  // and `db` may be a transaction, so they are not read unless given.
  const { target, changes: entry } = entryChanges(flow, application, targetId, settings)
  const [updated] = await db
    .update(applications)
    .set({ ...entry, ...changes, version: application.version + 1, updatedAt: new Date() })
    .where(and(eq(applications.id, application.id), eq(applications.version, application.version)))
    .returning()
  if (!updated) return null
  const { customerMessage, ...entryEvent } = event
  await addEvent(db, {
    applicationId: application.id,
    actor,
    fromStatus: updated.status !== application.status ? application.status : null,
    toStatus: updated.status !== application.status ? updated.status : null,
    ...entryEvent,
    detail: { ...(customerMessage ? { customerMessage } : {}), fromState: application.state, toState: updated.state },
  })
  return { application: updated, target }
}

/** Where a case waiting in `application.state` goes, by what happened: the workflow's own ends and the offer's next step. */
export const stateAfter = async (application, what) => {
  const { flow, state } = await locate(application)
  if (what === 'accepted') return state.type === 'offer' ? state.offer.onAccept : null
  return { declined: 'declined', withdrawn: 'withdrawn', expired: 'expired', paid_out: 'paid_out' }[what] || null
}

/** The case's state, workflow and analysis, for handlers deciding what applies. */
export const caseWorkflow = locate

// ---------------------------------------------------------------------------
// What the case page shows
// ---------------------------------------------------------------------------

/** Why `viewer` can't take `action` here, or null when they can (the server checks again on the day). */
/** True when the viewer's role can never take `action` in `state` (not merely not yet). */
const roleCannot = (viewer, state, action) => {
  if (viewer.role === 'admin') return false
  const roles = state.roles || []
  return Boolean((roles.length && !roles.includes(viewer.role)) || !viewer.permissions?.includes(actionPermission(action)))
}

const blockedReason = (viewer, application, state, action, recommendation, roleName, outstanding, holds) => {
  if (application.status === 'info_requested') return 'Waiting on the applicant.'
  if (roleCannot(viewer, state, action)) {
    const roles = state.roles || []
    return roles.length && !roles.includes(viewer.role) ? `Waiting for ${roles.map((role) => roleName(role).toLowerCase()).join(' or ')}.` : 'Your role can’t do this.'
  }
  if (action.options?.fourEyes && (recommendation?.officerId === viewer.id || application.sourcedBy === viewer.id)) {
    return recommendation?.officerId === viewer.id ? 'You recommended this case, so a colleague makes the decision.' : 'You brought this case in, so a colleague makes the decision.'
  }
  // A recommendation may still be to decline, so it stays open; the server holds an approval.
  if (outstanding.length && action.kind !== 'recommend' && awaitsDocuments(action)) return `Waiting for signed documents: ${outstanding.join(', ')}.`
  // Declining or sending back stays open: approval waits for the valuations and the legal
  // check, and leaving Appraisal for the valuations.
  if (action.kind === 'approve' && holds.approval) return `Approval waits for ${holds.approval}.`
  if (state.appraisal && action.kind === 'move' && holds.valuation) return `Moves on once valued: waiting for ${holds.valuation}.`
  // Every forward action is held by the stage's work, except a reject and a recommendation
  // (it may be to decline, which never waits; the server checks the verdict).
  const heldByWork = ACTION_KINDS[action.kind]?.forward && !['reject', 'recommend'].includes(action.kind)
  if (state.work === 'terms' && heldByWork && holds.terms) return 'Moves on once the loan terms are saved.'
  if (state.work === 'underwriting' && heldByWork && holds.underwriting?.hold) return `Moves on once underwriting is complete: ${holds.underwriting.hold}.`
  const conditions = openConditions(application)
  if (action.kind === 'pay_out' && conditions.length) return `Payout waits for the offer’s conditions: ${conditions.map((condition) => condition.text).join('; ')}.`
  return null
}

/**
 * What the collateral holds, for the case page (appraisal.js): { legalRequired, valuation,
 * approval } — whether approval waits for the legal check at all, what holds leaving
 * Appraisal or recommending approval, and what holds an approval; null when nothing does.
 */
const appraisalFor = async (application, state, definition) => {
  const settings = await getSetting('workflow')
  const catalog = await getCollateralCatalog()
  const documents = await (await getDb()).select().from(applicationDocuments).where(eq(applicationDocuments.applicationId, application.id))
  const product = productFor(application, await getProducts())
  return {
    legalRequired: settings.requireLegalReview !== false && collateralItems(application.data).length > 0,
    valuation: valuationHoldFor(definition, application, catalog, settings),
    approval: approvalHoldFor(definition, application, documents, catalog, settings),
    terms: state.work === 'terms' ? termsHold(application, product) : null,
    underwriting: state.work === 'underwriting' ? underwritingStatus(application, documents, product, catalog, settings) : null,
  }
}

/** Whether underwriting's asset sections count (Settings → Credit workflow requireValuation / requireLegalReview). */
const underwritingRequirements = async () => {
  const settings = await getSetting('workflow')
  return { requireValuation: settings.requireValuation !== false, requireLegalReview: settings.requireLegalReview !== false }
}

/**
 * The case's place in its workflow, for the case page: its state, the recorded steps of
 * the journey, and each action there with whether this viewer may take it.
 */
export const workflowView = async (viewer, application, { recommendation = null } = {}) => {
  const { flow, state } = await locate(application)
  const { definition, analysis } = flow
  const product = caseSubject(application)
  const labels = Object.fromEntries((await listRoles()).map((role) => [role.key, role.label]))
  const roleName = (key) => labels[key] || key
  const phase = analysis.phases[state.id] || null
  const stepStates = analysis.order.map((id) => stateById(definition, id)).filter((entry) => entry?.trackProgress && appliesTo(entry, product))
  const outstanding = state.type === 'final' ? [] : await outstandingDocuments(await getDb(), application, state, await listDocumentKinds({ includeRetired: true }), definition)
  const currentStretch = new Set([state.id, ...laterStates(definition, state.id, product)])
  const appraisal = state.type === 'final' ? { legalRequired: false, valuation: null, approval: null, terms: null, underwriting: null } : await appraisalFor(application, state, definition)
  const preApproval = application.preApproval
    ? {
        ...application.preApproval,
        // Why "Issue offer" can't be used yet, for this viewer; null when it can.
        issueBlocked: !viewer.permissions?.includes('offers.issue') ? 'Your role can’t issue offers.' : await issueBlocker(await getDb(), viewer, application, flow),
        maxAmount: productFor(application, await getProducts()).preApproval?.maxAmount ?? null,
      }
    : null
  return {
    version: flow.version,
    legacy: flow.legacy,
    preApproval,
    checklist: definition.checklist || [],
    state: {
      id: state.id,
      label: state.label,
      stepName: stepName(state),
      description: state.description || '',
      type: state.type,
      roles: state.roles || [],
      askApplicant: Boolean(state.askApplicant),
      trackProgress: Boolean(state.trackProgress),
      requiredChecks: state.requiredChecks || [],
      checks: [...new Set([...(state.requiredChecks || []), ...(state.actions || []).flatMap((action) => action.options?.checks || [])])],
      onAcceptLabel: state.type === 'offer' ? resolveState(definition, state.offer?.onAccept, product)?.label || null : null,
      // Required documents not yet signed or received, which hold the case here.
      documentsOutstanding: outstanding,
      // Whether approval waits for the legal review, and what still holds a recommendation
      // to approve or an approval (the appraisal, appraisal.js); null when nothing does.
      legalReview: appraisal.legalRequired ? { required: true } : null,
      approvalHold: appraisal.approval,
      valuationHold: appraisal.valuation,
      appraisal: Boolean(state.appraisal),
      work: state.work || null,
      termsHold: appraisal.terms,
      // In the underwriting state: each section's entries and what holds Approve (underwriting.js).
      underwriting: appraisal.underwriting,
      // The sections the workspace asks underwriting for, so the case page reads a passed stage the same way.
      underwritingRequires: await underwritingRequirements(),
    },
    // Where the case stands against the flow's work stages ({ terms, underwriting }: 'current',
    // 'ahead' or 'passed'), for the case page's Loan terms and Underwriting tabs; {} on a flow without them.
    workStages: Object.fromEntries(
      (definition.states || [])
        .filter((entry) => entry.work && appliesTo(entry, product))
        .map((entry) => [entry.work, entry.id === state.id ? 'current' : currentStretch.has(entry.id) ? 'ahead' : 'passed'])
    ),
    phase,
    // At the offer: Approve (offerApproval) when the stage doesn't send the Offer letter — that
    // one the customer accepts, online or in person — and every document it needs is done.
    offer: state.type === 'offer' ? offerApproval(application, state, definition, outstanding) : null,
    worksHere: worksOn(viewer, state),
    // A case they may read but not change: at a stage their role doesn't work on.
    readOnly: viewer.role !== 'admin' && !worksOnStage(viewer, state, definition),
    steps: stepStates.map((entry) => ({
      id: entry.id,
      label: stepName(entry),
      description: entry.description || '',
      phase: analysis.phases[entry.id],
      roles: entry.roles || [],
      checks: entry.requiredChecks || [],
      current: entry.id === state.id,
      progress: application.stageProgress?.[entry.id] || null,
      // Done steps in the stretch still ahead of the case's current position can be reopened.
      reopenable: Boolean(application.stageProgress?.[entry.id]?.done) && analysis.phases[entry.id] === phase && !currentStretch.has(entry.id),
      moveActionId: moveOf(entry)?.id || null,
    })),
    actions:
      state.type === 'final'
        ? []
        : (state.actions || []).map((action) => {
            const target = actionTarget(definition, action, product)
            return {
              id: action.id,
              label: action.label,
              kind: action.kind,
              tone: ACTION_KINDS[action.kind]?.tone || 'neutral',
              to: target?.id || action.to,
              toLabel: target?.label || action.to,
              singleStep: Boolean(action.options?.singleStep),
              claim: Boolean(action.options?.claim),
              // A colleague's decision (not the case owner's): the case page offers it to others too.
              fourEyes: Boolean(action.options?.fourEyes),
              requireNote: Boolean(action.options?.requireNote),
              checks: action.options?.checks || [],
              blocked: blockedReason(viewer, application, state, action, recommendation, roleName, outstanding, appraisal),
              // Never theirs to take here (the page leaves it out), rather than not yet (greyed out).
              roleBlocked: roleCannot(viewer, state, action),
            }
          }),
  }
}
