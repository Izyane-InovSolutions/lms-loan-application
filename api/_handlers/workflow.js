import { and, asc, desc, eq, inArray, lt, ne, sql } from 'drizzle-orm'
import { getDb, schema } from '../_lib/db/client.js'
import { appOrigin, clientIp as clientIpOf, fail, text } from '../_lib/http.js'
import { can, requirePermission, requireUser } from '../_lib/rbac.js'
import { discardSignature, parseSignature, signOfferDocuments } from '../_lib/signing.js'
import { recordAudit } from '../_lib/audit.js'
import { putBlob } from '../_lib/blob.js'
import { readSingleUpload } from '../_lib/upload.js'
import { afterResponse } from '../_lib/after.js'
import { sendApplicationUpdateEmail } from '../_lib/email.js'
import { addEvent, findVisibleApplication } from '../_lib/applications.js'
import { applyAction, caseWorkflow, claimingBranch, stageAssignees, systemTransition } from '../_lib/workflow.js'
import { rolesWith } from '../_lib/roles.js'
import { queueLmsSync, syncApplicationToLms } from '../_lib/lms/sync.js'
import { runPrescreen, loadFactInputs } from '../_lib/prescreen/run.js'
import { computeFacts } from '../_lib/prescreen/facts.js'
import { MANUAL_FIGURES } from '../_lib/prescreen/reasons.js'
import { getDraftRuleset, getPublishedRuleset, listRulesetHistory, publishDraftRuleset, saveDraftRuleset } from '../_lib/prescreen/rulesets.js'
import { ELIGIBILITY_FACTS, rulesetEligibility, validateEligibilityRules } from '../../src/config/productEligibility.js'
import { buildLoanTypes, liveProducts } from '../../src/config/loanProducts.js'
import { getSetting } from '../_lib/settings.js'
import { CrbError, getCrb, refreshCrb } from '../_lib/crb/index.js'
import { CreditPullError, pullCreditReport } from '../_lib/crb/pull.js'
import { identityFor } from '../_lib/crb/identity.js'
import kv from '../_lib/kv.js'
import { reportError } from '../_lib/errors.js'
import { loadCase } from './applications.js'
import { checkOtp, consumeOtp } from '../_lib/otp.js'
import { creditStaffIds, followerIds, notifyUsers } from '../_lib/notify.js'
import { textCustomer } from '../_lib/sms.js'
import { OPEN_STATUSES, WITHDRAWABLE_STATUSES, requestableSlots } from '../../src/config/applications.js'
import { analyzeCaseUpload } from '../_lib/ai/documents.js'
import { getApplicationProduct, getCollateralCatalog, getProducts } from '../_lib/products.js'
import { conditionsOf, openConditions } from '../../src/config/conditions.js'
import { collateralItems, itemLabel } from '../../src/config/collateral.js'
import { LEGAL_CHECKS, LEGAL_ROLES, LEGAL_SLOT_PATTERN, VALUATION_METHODS, legalDocumentsOf, requiredDocumentsFor } from '../../src/config/underwriting.js'
import { ensureOfferDocuments } from '../_lib/offerDocuments.js'
import { issueStageDocuments } from '../_lib/stageDocuments.js'
import { isOfferDocument, stateDocuments } from '../../src/config/workflow.js'
import { acceptThroughEarlyOffer } from '../_lib/earlyOffer.js'
import { assertNotHeld } from '../_lib/preApproval.js'
import { FACTS, evaluateRules, flattenPolicies, rulesToPolicies, validatePolicies } from '../../src/config/creditRules.js'

const { applications, applicationDocuments, prescreens, users, locations, crbReports, consents } = schema

// ---------------------------------------------------------------------------
// Case actions
// ---------------------------------------------------------------------------

/**
 * Hands a case to the LMS in the background, once it has entered a state marked for it —
 * unless the offer's conditions aren't all met yet (conditions.js): then it waits, noted on
 * the case, and goes when the last one is ticked off (setCondition).
 */
const handToLms = async (application, actor = null) => {
  const open = openConditions(application)
  if (open.length) {
    const db = await getDb()
    await db
      .update(applications)
      .set({ checks: { ...(application.checks || {}), lmsWaitsForConditions: true } })
      .where(eq(applications.id, application.id))
    await addEvent(db, { applicationId: application.id, actor: null, type: 'lms', message: `Booking in the LMS waits for the offer’s conditions: ${open.map((condition) => condition.text).join('; ')}` })
    return
  }
  if (await queueLmsSync(application)) afterResponse('LMS hand-off', () => syncApplicationToLms(application.id, actor ? { actor } : undefined))
}

/**
 * Ticks one of the offer's conditions off (or back on), with a note of what was seen.
 * Body: { met, note }. When the last is met and booking was waiting for it, it goes now.
 */
const setCondition = async (req, res, { params }) => {
  const viewer = await requireUser(req, { anyPermission: ['cases.work', 'cases.disburse'] })
  const application = await findVisibleApplication(viewer, params.id, { change: true })
  assertNotHeld(viewer, application)
  const conditions = conditionsOf(application)
  const condition = conditions.find((entry) => entry.id === params.conditionId)
  if (!condition) fail(404, 'That condition isn’t on this offer.', 'not_found')
  const met = req.body?.met !== false
  const note = text(req.body?.note, 500) || null
  if (application.lmsSyncStatus === 'synced' && !met) fail(409, 'The loan is already booked in the LMS.', 'invalid_state')
  const next = conditions.map((entry) => (entry.id === condition.id ? { ...entry, met, note, by: viewer.id, byName: viewer.name, at: new Date().toISOString() } : entry))
  const db = await getDb()
  // Against the version read, so two people ticking at once can't lose a tick.
  const [updated] = await db
    .update(applications)
    .set({ checks: { ...(application.checks || {}), conditions: next }, version: application.version + 1, updatedAt: new Date() })
    .where(and(eq(applications.id, application.id), eq(applications.version, application.version)))
    .returning()
  if (!updated) fail(409, 'Someone else changed this case just now. Refresh and try again.', 'stale')
  await addEvent(db, { applicationId: application.id, actor: viewer, type: 'condition', message: `${met ? 'Condition met' : 'Condition reopened'}: ${condition.text}${note ? ` (${note})` : ''}` })
  await recordAudit({ req, actor: viewer, action: met ? 'application.condition_met' : 'application.condition_reopened', entityType: 'application', entityId: application.id, detail: { condition: condition.id } })
  if (!openConditions(updated).length && updated.checks?.lmsWaitsForConditions) {
    await db.update(applications).set({ checks: { ...updated.checks, lmsWaitsForConditions: false } }).where(eq(applications.id, application.id))
    await addEvent(db, { applicationId: application.id, actor: viewer, type: 'lms', message: 'Every condition is met: booking the loan in the LMS' })
    await handToLms(updated, viewer)
  }
  return loadCase(application.id, viewer)
}

/**
 * When a case is at the offer and the customer already signed the document that accepts it
 * (earlyOffer.js), accepts it now, then does what any acceptance does: the audit entry,
 * staff told, the next state's documents and the LMS hand-off. `sendDocuments: false` when
 * the caller sends them anyway. Returns true when the offer was accepted.
 */
export const acceptEarlyOffer = async (req, applicationId, { sendDocuments = true, actor = null } = {}) => {
  const accepted = await acceptThroughEarlyOffer(applicationId)
  if (!accepted) return false
  const { application } = accepted
  await recordAudit({ req, actor, action: 'application.offer_accepted', entityType: 'application', entityId: application.id, detail: { reference: application.reference, through: accepted.document.label } })
  afterResponse('staff notifications', async () =>
    notifyUsers(followerIds(application).length ? followerIds(application) : await creditStaffIds({ branchId: application.branchId }), { type: 'offer_accepted', title: `${application.reference}: offer accepted`, body: `The customer signed the ${accepted.document.label}. Ready for payout.`, applicationId: application.id }, { origin: appOrigin(req) })
  )
  if (sendDocuments) sendStageDocuments(req, application)
  if (accepted.target.handToLms) await handToLms(application)
  return true
}

/**
 * Staff accept the offer from the customer's signed early offer document (the Loan Offer),
 * where it wasn't accepted on its own: the case was already waiting when it became possible.
 */
const acceptFromSignedOffer = async (req, res, { params }) => {
  const viewer = await requireUser(req)
  requirePermission(viewer, 'offers.record', 'Your role can’t record acceptances.')
  const application = await findVisibleApplication(viewer, params.id, { change: true })
  if (!(await acceptEarlyOffer(req, application.id, { actor: viewer }))) fail(409, 'There is no signed offer on these terms to accept from.', 'invalid_state')
  return loadCase(application.id, viewer)
}

/** Makes and emails the documents the case's new state sends the applicant, if it sends any (stageDocuments.js). */
const sendStageDocuments = (req, application, actor = null) =>
  afterResponse('stage documents', () => issueStageDocuments(application.id, { origin: appOrigin(req), actor, req }))

const notifyCustomer = (req, application, notify) =>
  afterResponse('customer email', async () => {
    await sendApplicationUpdateEmail(application.applicantEmail, {
      reference: application.reference,
      headline: notify.headline,
      body: notify.body,
      url: `${appOrigin(req)}/my-applications`,
    })
    // A short text too, where an SMS provider is set up and customer texts are on.
    await textCustomer(application.applicantPhone, `${notify.headline} (${application.reference}). Details: ${appOrigin(req)}/my-applications`)
  })

/** Tells the right staff what an action means for them, by what it did rather than what it was called. */
const notifyStaffAbout = (req, viewer, action, result, application) =>
  afterResponse('staff notifications', async () => {
    const origin = appOrigin(req)
    const base = { applicationId: application.id }
    const who = application.companyName || application.applicantName
    if (action === 'assign' && application.assignedOfficer && application.assignedOfficer !== viewer.id) {
      await notifyUsers([application.assignedOfficer], { ...base, type: 'assigned', title: `${application.reference} was assigned to you`, body: `${who}, by ${viewer.name}` }, { origin })
    }
    if (result.recommended && application.status === 'pending_approval') {
      await notifyUsers(await creditStaffIds({ except: viewer.id, permission: 'cases.decide', branchId: application.branchId }), { ...base, type: 'awaiting_decision', title: `${application.reference} is waiting for a decision`, body: `${viewer.name} recommended it. ${who}` }, { origin })
    }
    if (result.decided) {
      await notifyUsers(followerIds(application).filter((id) => id !== viewer.id), { ...base, type: 'decided', title: `${application.reference} was ${result.decided}`, body: who }, { origin })
    }
    if (result.accepted) {
      await notifyUsers(followerIds(application).filter((id) => id !== viewer.id), { ...base, type: 'offer_accepted', title: `${application.reference}: offer accepted`, body: `${who}. Ready for payout.` }, { origin })
    }
  })

/**
 * In-person acceptance with signing on: the customer signs on the staff member's device
 * and reads back their emailed code. The documents are signed first, outside the
 * acceptance's transaction; if the acceptance then fails, the signed copies are removed.
 */
const signInPerson = async (req, viewer, application, input) => {
  requirePermission(viewer, 'offers.record', 'Your role can’t record acceptances.')
  if ((await caseWorkflow(application)).state.type !== 'offer') fail(409, 'There is no offer waiting to be accepted.', 'invalid_state')
  if (application.offerExpiresAt && new Date(application.offerExpiresAt) < new Date()) fail(409, 'This offer has expired.', 'offer_expired')
  return signOfferDocuments({ application, signature: parseSignature(input.signature), req, capturedBy: viewer })
}

/** The code the customer received by email, read out to the staff member recording an in-person acceptance. */
const verifyAcceptanceCode = async (req, viewer, application, input) => {
  requirePermission(viewer, 'offers.record', 'Your role can’t record acceptances.')
  const code = text(input.code, 12)
  if (!code) fail(400, 'Enter the code the customer received by email.', 'invalid_input')
  const otpError = await checkOtp({ email: application.applicantEmail, code, purpose: 'offer', req })
  if (otpError) fail(otpError.status, otpError.message.replace('The code entered', 'The customer’s code'), 'invalid_code')
  return true
}

/** A pre-approved offer refused for its credit report (crb/usable.js): the refusal rolled back, so it is recorded here. */
const auditBlockedOffer = (req, viewer, application, { refusal, reportId, message }) =>
  recordAudit({
    req,
    actor: viewer,
    action: 'application.pre_approval_blocked',
    entityType: 'application',
    entityId: application.id,
    detail: { reference: application.reference, creditReport: refusal, creditReportId: reportId, message },
  })

const act = async (req, res, { params }) => {
  const viewer = await requireUser(req, { staff: true })
  // Withdrawing, recording the customer's acceptance, adding a note and handing the case to
  // someone else (a manager's assign) stay open on any case they see; their own checks still
  // apply (applications.note, cases.assign and the stage's assignees). Taking it themselves does not.
  const body = req.body || {}
  const handing = body.action === 'assign' && Boolean(body.officerId) && body.officerId !== viewer.id
  const utility = ['withdraw', 'record_acceptance', 'note'].includes(body.action) || handing
  // Holding the case is checked per action, in the engine (workflow.js applyAction).
  const application = await findVisibleApplication(viewer, params.id, { change: !utility, hold: false })
  const input = { ...(req.body || {}) }
  const { requireSignature } = await getSetting('offers')
  // The customer's emailed code is checked once, here, where the caller's address is known
  // for the guess limits; the action itself then trusts that check.
  const codeVerified = input.action === 'record_acceptance' ? await verifyAcceptanceCode(req, viewer, application, input) : false
  const signed = input.action === 'record_acceptance' && requireSignature ? await signInPerson(req, viewer, application, input) : null
  if (signed) input.signatureId = signed.id
  let outcome
  try {
    outcome = await applyAction(viewer, application.id, input, { codeVerified })
  } catch (error) {
    await discardSignature(signed)
    if (error.creditReport) await auditBlockedOffer(req, viewer, application, error.creditReport)
    throw error
  }
  const { application: updated, result } = outcome
  // What was done, in the workflow's own words: the action's name, and the stage it left and entered.
  const before = await caseWorkflow(application).catch(() => null)
  const after = updated.state !== application.state ? await caseWorkflow(updated).catch(() => null) : null
  const actionLabel = before?.state?.actions?.find((entry) => entry.id === input.action)?.label || null
  await recordAudit({
    req,
    actor: viewer,
    action: `application.${input.action}`,
    entityType: 'application',
    entityId: application.id,
    detail: {
      reference: application.reference,
      status: updated.status,
      ...(actionLabel ? { actionLabel } : {}),
      ...(before?.state?.label ? { fromStage: before.state.label } : {}),
      ...(after?.state?.label ? { toStage: after.state.label } : {}),
      ...(input.verdict ? { verdict: String(input.verdict).slice(0, 20) } : {}),
      ...(result.auditDetail || {}),
    },
  })

  if (result.consumeOtpFor) await consumeOtp('offer', result.consumeOtpFor)
  // The offer letter is made from the published template straight away.
  if (result.approved) afterResponse('offer documents', () => ensureOfferDocuments(updated.id))
  if (updated.state !== application.state) sendStageDocuments(req, updated, viewer)
  notifyStaffAbout(req, viewer, input.action, result, updated)
  if (result.notify) notifyCustomer(req, updated, result.notify)
  // Whichever state the workflow marks for it (Workflow editor) hands the loan to the LMS.
  if (result.handToLms) await handToLms(updated, viewer)
  return loadCase(application.id, viewer)
}

const VERIFICATION_STATUSES = { verified: 'Verified', issue: 'Raised an issue with', clear: 'Cleared the legal check on' }

/**
 * The item a legal review action is about: a pledged collateral item (by index) or a document
 * on the case (by id). Returns { group, key, label } — where it is kept in
 * applications.verifications, and how the timeline names it.
 */
const verificationTarget = async (db, application, { target, id }) => {
  if (target === 'collateral') {
    const items = collateralItems(application.data)
    const index = Number(id)
    if (!Number.isInteger(index) || !items[index]) fail(404, 'That collateral item isn’t on this application.', 'not_found')
    return { group: 'collateral', key: String(index), label: `collateral item ${index + 1} (${itemLabel(items[index], await getCollateralCatalog())})` }
  }
  if (target === 'document') {
    const documentId = String(id || '')
    if (!/^[0-9a-f-]{36}$/i.test(documentId)) fail(404, 'That document isn’t on this application.', 'not_found')
    const [document] = await db
      .select({ id: applicationDocuments.id, label: applicationDocuments.label })
      .from(applicationDocuments)
      .where(and(eq(applicationDocuments.id, documentId), eq(applicationDocuments.applicationId, application.id)))
      .limit(1)
    if (!document) fail(404, 'That document isn’t on this application.', 'not_found')
    return { group: 'documents', key: document.id, label: `the ${document.label.toLowerCase()}` }
  }
  return fail(400, 'Choose a collateral item or a document.', 'invalid_input')
}

/**
 * Legal review (legal.verify) and document verification (legal.verify or cases.work, for the
 * case's required documents, underwriting.js): marks one pledged collateral item or one
 * document verified, records an issue with it (a note is needed), or clears it. Body: { target: 'collateral' |
 * 'document', id: item index | document id, status: 'verified' | 'issue' | 'clear', note }.
 * Stored in applications.verifications; a newer copy of a document starts unchecked.
 */
const verify = async (req, res, { params }) => {
  const viewer = await requireUser(req, { anyPermission: ['legal.verify', 'cases.work'] })
  const application = await findVisibleApplication(viewer, params.id, { change: true })
  assertNotHeld(viewer, application)
  const { status } = req.body || {}
  const note = text(req.body?.note, 500)
  if (!VERIFICATION_STATUSES[status]) fail(400, 'Choose verified, issue or clear.', 'invalid_input')
  if (status === 'issue' && note.length < 3) fail(400, 'Say what the issue is.', 'note_required')
  const db = await getDb()
  const { group, key, label } = await verificationTarget(db, application, req.body || {})
  // Document verification in underwriting (a required document) is the case officer's too;
  // the collateral and its proof files stay the legal officer's.
  if (!can(viewer, 'legal.verify')) {
    const documents = await db.select().from(applicationDocuments).where(eq(applicationDocuments.applicationId, application.id))
    const required = group === 'documents' && requiredDocumentsFor(application, documents, await getApplicationProduct(application)).some((document) => document.id === key)
    if (!required) fail(403, 'Your role does not have access to this.', 'forbidden')
  }

  const check = { status, note: note || null, by: viewer.id, byName: viewer.name, at: new Date().toISOString() }
  // One statement, so two people checking different items at once don't overwrite each other.
  const value =
    status === 'clear'
      ? sql`${applications.verifications} #- ${`{${group},${key}}`}::text[]`
      : sql`jsonb_set(${applications.verifications} || jsonb_build_object(${group}::text, coalesce(${applications.verifications} -> ${group}, '{}'::jsonb)), ${`{${group},${key}}`}::text[], ${JSON.stringify(check)}::jsonb)`
  await db.update(applications).set({ verifications: value, updatedAt: new Date() }).where(eq(applications.id, application.id))
  await addEvent(db, {
    applicationId: application.id,
    actor: viewer,
    type: 'verification',
    message: `${VERIFICATION_STATUSES[status]} ${label}${note ? `: ${note}` : ''}`,
    detail: { target: req.body?.target, key, status },
  })
  await recordAudit({ req, actor: viewer, action: `application.verification_${status}`, entityType: 'application', entityId: application.id, detail: { reference: application.reference, target: req.body?.target, key } })
  return loadCase(application.id, viewer)
}

/**
 * A comment on one legal review item, by the legal officer or an officer working the case:
 * what they saw, what they still need. Body: { target, id, text }. Kept with the checks, at
 * verifications.comments['collateral:0' | 'document:<id>'], oldest first, and on the timeline.
 */
const commentOnVerification = async (req, res, { params }) => {
  const viewer = await requireUser(req, { anyPermission: ['legal.verify', 'cases.work'] })
  const application = await findVisibleApplication(viewer, params.id, { change: true, hold: false })
  const message = text(req.body?.text, 1000)
  if (message.length < 2) fail(400, 'Write the comment first.', 'invalid_input')
  const db = await getDb()
  const { group, key, label } = await verificationTarget(db, application, req.body || {})
  const thread = `${group === 'collateral' ? 'collateral' : 'document'}:${key}`
  const comment = { id: crypto.randomUUID(), text: message, by: viewer.id, byName: viewer.name, at: new Date().toISOString() }
  // Appended in one statement, so comments made at the same moment are both kept.
  const comments = sql`coalesce(${applications.verifications} -> 'comments', '{}'::jsonb)`
  const value = sql`jsonb_set(${applications.verifications} || jsonb_build_object('comments', ${comments}), ${`{comments,${thread}}`}::text[], coalesce(${comments} -> ${thread}, '[]'::jsonb) || ${JSON.stringify([comment])}::jsonb)`
  await db.update(applications).set({ verifications: value, updatedAt: new Date() }).where(eq(applications.id, application.id))
  await addEvent(db, { applicationId: application.id, actor: viewer, type: 'note', message: `On ${label}: ${message}`, detail: { target: req.body?.target, key } })
  return loadCase(application.id, viewer)
}

// A valuation's figures, as an officer enters them: kwacha amounts and ISO dates.
const kwachaField = (value, label, { required = false } = {}) => {
  if ((value === '' || value === null || value === undefined) && !required) return null
  const amount = Number(String(value ?? '').replace(/[^0-9.]/g, ''))
  if (!(amount > 0)) fail(400, `Enter the ${label} in kwacha.`, 'invalid_input')
  return amount
}
const valuationDate = (value, label, { required = false } = {}) => {
  if (!value && !required) return null
  const date = new Date(String(value || ''))
  if (Number.isNaN(date.getTime()) || date > new Date()) fail(400, `Enter the date ${label}, not in the future.`, 'invalid_input')
  return date.toISOString().slice(0, 10)
}

/** The collateral item an appraisal is about, by index; 404 when the application has no such item. */
const appraisedItem = (application, index) => {
  const items = collateralItems(application.data)
  const position = Number(index)
  if (!Number.isInteger(position) || !items[position]) fail(404, 'That collateral item isn’t on this application.', 'not_found')
  return { position, item: items[position] }
}

/**
 * Appraisal: the lender's valuation of one pledged collateral item (cases.work) — who valued
 * it and when, its market and forced-sale values, whether and when it was inspected, and
 * notes. From then on the item's lending value is worked out on the market value, not the
 * applicant's estimate, so the rules run again. Body: { valuer, valuedOn, marketValue,
 * forcedSaleValue?, inspectedOn?, notes?, asset?: { type, assetId, owner, description,
 * location }, valuationAmount?, method?, valuerCompany?, valuerLicence?, valuerContact?,
 * remark? }. A report already uploaded is kept. In an underwriting state the report must be
 * attached first and the valuer's name is optional; older workflow versions keep their rule.
 */
const saveValuation = async (req, res, { params }) => {
  const viewer = await requireUser(req, { permission: 'cases.work' })
  const application = await findVisibleApplication(viewer, params.id, { change: true })
  assertNotHeld(viewer, application)
  const { position, item } = appraisedItem(application, params.index)
  const body = req.body || {}
  const previous = application.valuations?.[position] || {}
  // In an underwriting state (underwriting.js) the report comes first, and the asset is described;
  // older workflow versions keep their rule.
  const underwriting = (await caseWorkflow(application)).state.work === 'underwriting'
  if (underwriting && !previous.reportId) fail(400, 'Attach the valuation report first.', 'report_required')
  const valuer = text(body.valuer, 120)
  if (!underwriting && valuer.length < 2) fail(400, 'Say who valued it: the valuer or firm.', 'invalid_input')
  const marketValue = kwachaField(body.marketValue, 'market value', { required: true })
  const forcedSaleValue = kwachaField(body.forcedSaleValue, 'forced-sale value')
  if (forcedSaleValue && forcedSaleValue > marketValue) fail(400, 'The forced-sale value can’t be more than the market value.', 'invalid_input')
  const method = body.method ? String(body.method) : null
  if (method && !VALUATION_METHODS.some(([key]) => key === method)) fail(400, 'Choose how it was valued: market comparison, income, cost or other.', 'invalid_input')
  const given = body.asset && typeof body.asset === 'object' ? body.asset : {}
  // The asset as the application describes it, unless the valuer's details say otherwise.
  const asset = {
    type: text(given.type, 120) || previous.asset?.type || itemLabel(item, await getCollateralCatalog()),
    assetId: text(given.assetId, 120) || null,
    owner: text(given.owner, 160) || null,
    description: text(given.description, 500) || String(item.description || '').trim(),
    location: text(given.location, 200) || null,
  }
  if (underwriting && asset.description.length < 3) fail(400, 'Describe the asset.', 'invalid_input')
  const valuation = {
    asset,
    valuationAmount: kwachaField(body.valuationAmount, 'valuation amount'),
    method,
    valuerCompany: text(body.valuerCompany, 120) || null,
    valuerLicence: text(body.valuerLicence, 60) || null,
    valuerContact: text(body.valuerContact, 120) || null,
    remark: text(body.remark, 1000) || null,
    valuer: valuer || null,
    valuedOn: valuationDate(body.valuedOn, 'it was valued', { required: true }),
    marketValue,
    forcedSaleValue,
    inspectedOn: valuationDate(body.inspectedOn, 'it was inspected'),
    notes: text(body.notes, 1000) || null,
    reportId: previous.reportId || null,
    by: viewer.id,
    byName: viewer.name,
    at: new Date().toISOString(),
  }
  const db = await getDb()
  await db
    .update(applications)
    .set({ valuations: sql`jsonb_set(${applications.valuations}, ${`{${position}}`}::text[], ${JSON.stringify(valuation)}::jsonb)`, updatedAt: new Date() })
    .where(eq(applications.id, application.id))
  const stated = Number(item.value) || 0
  await addEvent(db, {
    applicationId: application.id,
    actor: viewer,
    type: 'valuation',
    message: `Valued collateral item ${position + 1} (${itemLabel(item, await getCollateralCatalog())}) at K${marketValue.toLocaleString()}${stated ? ` (the applicant estimated K${stated.toLocaleString()})` : ''}${valuer || valuation.valuerCompany ? `, by ${[valuer, valuation.valuerCompany].filter(Boolean).join(', ')}` : ''}${valuation.inspectedOn ? `, inspected ${valuation.inspectedOn}` : ''}`,
  })
  await recordAudit({ req, actor: viewer, action: 'application.collateral_valued', entityType: 'application', entityId: application.id, detail: { reference: application.reference, item: position, marketValue } })
  // The lending value is a rule input.
  await runPrescreen(application.id, { actor: viewer })
  return loadCase(application.id, viewer)
}

/** The valuer's report for one collateral item: filed on the case (slot valuation.<index>), linked to its valuation. A newer one replaces it. */
const uploadValuationReport = async (req, res, { params }) => {
  const viewer = await requireUser(req, { permission: 'cases.work' })
  const application = await findVisibleApplication(viewer, params.id, { change: true })
  assertNotHeld(viewer, application)
  const { position } = appraisedItem(application, params.index)
  const { file } = await readSingleUpload(req)
  const db = await getDb()
  const stored = await putBlob(`applications/${application.id}/valuation-${position}-${file.filename}`, file.data, { contentType: file.contentType })
  const [document] = await db
    .insert(applicationDocuments)
    .values({
      applicationId: application.id,
      slot: `valuation.${position}`,
      docType: 'valuation',
      label: `Collateral ${position + 1} valuation report`,
      pathname: stored.pathname,
      url: stored.url,
      filename: file.filename,
      contentType: file.contentType,
      size: file.size,
      source: 'staff',
      uploadedBy: viewer.id,
    })
    .returning({ id: applicationDocuments.id })
  const linked = { ...(application.valuations?.[position] || {}), reportId: document.id }
  await db
    .update(applications)
    .set({ valuations: sql`jsonb_set(${applications.valuations}, ${`{${position}}`}::text[], ${JSON.stringify(linked)}::jsonb)`, updatedAt: new Date() })
    .where(eq(applications.id, application.id))
  await addEvent(db, { applicationId: application.id, actor: viewer, type: 'document', message: `Added the valuation report for collateral item ${position + 1}` })
  return loadCase(application.id, viewer)
}

// Legal verification (underwriting.js): one record per pledged asset, at
// applications.verifications.legal[index], by the legal officer (legal.verify).

const legalChoice = (value, choices, message) => {
  if (value === undefined || value === null || value === '') return null
  if (!choices.some(([key]) => key === value)) fail(400, message, 'invalid_input')
  return value
}

/** Writes one asset's legal record in one statement, so a check on another asset isn't lost. */
const writeLegal = (db, application, position, record) =>
  db
    .update(applications)
    .set({
      verifications: sql`jsonb_set(${applications.verifications} || jsonb_build_object('legal', coalesce(${applications.verifications} -> 'legal', '{}'::jsonb)), ${`{legal,${position}}`}::text[], ${JSON.stringify(record)}::jsonb)`,
      updatedAt: new Date(),
    })
    .where(eq(applications.id, application.id))

/**
 * Saves the legal verification of one pledged asset: the title, who verified it, the six
 * checks (each done, with an optional note: undone with a note is an issue), the documents'
 * names (renamed, or added as other_<n>; files are attached separately) and a remark.
 * Body: { title: { number, owner, details }, verifiedBy: { name, firm, role, licence },
 * checks: { [key]: { done, note } }, documents?: { [slotKey]: { label } }, remark }.
 */
/** A closed case (declined, withdrawn, paid out…) keeps its legal records as they were. */
const assertOpenForLegal = (application) => {
  if (!OPEN_STATUSES.includes(application.status)) fail(409, 'This case is closed: its legal verification can no longer change.', 'invalid_state')
}

const saveLegal = async (req, res, { params }) => {
  const viewer = await requireUser(req, { permission: 'legal.verify' })
  const application = await findVisibleApplication(viewer, params.id, { change: true })
  assertNotHeld(viewer, application)
  assertOpenForLegal(application)
  const { position, item } = appraisedItem(application, params.index)
  const body = req.body || {}
  const title = body.title && typeof body.title === 'object' ? body.title : {}
  const verifiedBy = body.verifiedBy && typeof body.verifiedBy === 'object' ? body.verifiedBy : {}
  const checks = body.checks && typeof body.checks === 'object' ? body.checks : {}
  const db = await getDb()
  // Read again, so a document attached since the case was read isn't unlinked.
  const [fresh] = await db.select({ verifications: applications.verifications }).from(applications).where(eq(applications.id, application.id))
  // The files stay as attached; only names change here, and slots can be added.
  const documents = legalDocumentsOf(fresh?.verifications?.legal?.[position])
  for (const [key, entry] of Object.entries(body.documents && typeof body.documents === 'object' ? body.documents : {})) {
    if (!LEGAL_SLOT_PATTERN.test(key)) fail(400, 'That isn’t a legal document slot.', 'invalid_input')
    const label = text(entry?.label, 120)
    documents[key] = { label: label || documents[key]?.label || 'Other document', required: Boolean(documents[key]?.required), documentId: documents[key]?.documentId || null }
  }
  const record = {
    title: { number: text(title.number, 120) || null, owner: text(title.owner, 160) || null, details: text(title.details, 1000) || null },
    verifiedBy: {
      name: text(verifiedBy.name, 120) || null,
      firm: text(verifiedBy.firm, 160) || null,
      role: legalChoice(verifiedBy.role, LEGAL_ROLES, 'Choose the verifier’s role: advocate, conveyancer, legal officer or other.'),
      licence: text(verifiedBy.licence, 60) || null,
    },
    checks: Object.fromEntries(LEGAL_CHECKS.map(([key]) => [key, { done: checks[key]?.done === true, note: text(checks[key]?.note, 500) || null }])),
    documents,
    remark: text(body.remark, 1000) || null,
    by: viewer.id,
    byName: viewer.name,
    at: new Date().toISOString(),
  }
  await writeLegal(db, application, position, record)
  const done = LEGAL_CHECKS.filter(([key]) => record.checks[key].done).length
  await addEvent(db, {
    applicationId: application.id,
    actor: viewer,
    type: 'verification',
    message: `Saved the legal verification of collateral item ${position + 1} (${itemLabel(item, await getCollateralCatalog())}): ${done} of ${LEGAL_CHECKS.length} checks done`,
  })
  await recordAudit({ req, actor: viewer, action: 'application.legal_saved', entityType: 'application', entityId: application.id, detail: { reference: application.reference, item: position, checksDone: done } })
  return loadCase(application.id, viewer)
}

/**
 * Attaches a legal document to one pledged asset's slot (title_deed, search_report,
 * legal_opinion, or other_<n>, which is added, named by the `label` field): filed on the case
 * (slot legal.<index>.<slot>) and linked to the record. A newer one replaces the link.
 */
const uploadLegalDocument = async (req, res, { params }) => {
  const viewer = await requireUser(req, { permission: 'legal.verify' })
  const application = await findVisibleApplication(viewer, params.id, { change: true })
  assertNotHeld(viewer, application)
  assertOpenForLegal(application)
  const { position } = appraisedItem(application, params.index)
  const key = String(params.slot || '')
  if (!LEGAL_SLOT_PATTERN.test(key)) fail(404, 'That isn’t a legal document slot.', 'not_found')
  const { fields, file } = await readSingleUpload(req)
  const db = await getDb()
  // Read again after the upload, so a save made meanwhile isn't overwritten.
  const [fresh] = await db.select({ verifications: applications.verifications }).from(applications).where(eq(applications.id, application.id))
  const previous = fresh?.verifications?.legal?.[position] || {}
  const documents = legalDocumentsOf(previous)
  const slot = documents[key] || { label: text(fields.label, 120) || 'Other document', required: false, documentId: null }
  const stored = await putBlob(`applications/${application.id}/legal-${position}-${key}-${file.filename}`, file.data, { contentType: file.contentType })
  const [document] = await db
    .insert(applicationDocuments)
    .values({
      applicationId: application.id,
      slot: `legal.${position}.${key}`,
      docType: 'legal',
      label: `Collateral ${position + 1} ${slot.label.charAt(0).toLowerCase()}${slot.label.slice(1)}`,
      pathname: stored.pathname,
      url: stored.url,
      filename: file.filename,
      contentType: file.contentType,
      size: file.size,
      source: 'staff',
      uploadedBy: viewer.id,
    })
    .returning({ id: applicationDocuments.id })
  await writeLegal(db, application, position, { ...previous, documents: { ...documents, [key]: { ...slot, documentId: document.id } } })
  await addEvent(db, { applicationId: application.id, actor: viewer, type: 'document', message: `Added the ${slot.label.toLowerCase()} for collateral item ${position + 1}` })
  await recordAudit({ req, actor: viewer, action: 'application.legal_document_added', entityType: 'application', entityId: application.id, detail: { reference: application.reference, item: position, slot: key } })
  return loadCase(application.id, viewer)
}

/** Everyone who reviews cases, for the "assign to" picker. */
/** Who this case can be assigned to at the stage it is in (stageAssignees), for the Assign dialog. */
const listAssignees = async (req, res, { params }) => {
  const viewer = await requireUser(req, { permission: 'cases.assign' })
  const application = await findVisibleApplication(viewer, params.id)
  // An unbranched case the viewer hands on is picked up for their branch (claimingBranch).
  const { state, people } = await stageAssignees(application, { branchId: application.branchId || claimingBranch(viewer, application, 'assign') })
  return { stage: state.stageLabel || state.label, people }
}

const listOfficers = async (req) => {
  await requireUser(req, { staff: true })
  const db = await getDb()
  const reviewerRoles = await rolesWith('cases.work')
  const officers = await db
    .select({ id: users.id, name: users.name, role: users.role, approvalMin: users.approvalMin, approvalMax: users.approvalMax })
    .from(users)
    .where(and(inArray(users.role, reviewerRoles), eq(users.status, 'active')))
    .orderBy(asc(users.name))
  return { officers }
}

/**
 * A known slot named by an upload (`fields.slot`): its label and AI doc type, or null for
 * "something else". `allowed` limits it (a customer may only send what was asked for).
 */
const uploadSlot = async (application, slot, allowed = null) => {
  if (!slot || (allowed && !allowed.includes(slot))) return null
  return requestableSlots(await getApplicationProduct(application), application.data).find((entry) => entry.slot === slot) || null
}

// What a product's own (custom) document should be, for the AI check: the admin's words.
const expectedOf = (slot) => (slot?.docType === 'custom' ? { label: slot.label, description: slot.description } : null)

/** Staff add a document to a case (collected in person, or a better copy). Naming its slot replaces the earlier copy. */
const addStaffDocument = async (req, res, { params }) => {
  const viewer = await requireUser(req, { permission: 'applications.note' })
  // Adding a document changes the case: the holder's, or the agent who brought it in (for the customer).
  const seen = await findVisibleApplication(viewer, params.id)
  const application = seen.sourcedBy === viewer.id ? seen : await findVisibleApplication(viewer, params.id, { change: true })
  const { fields, file } = await readSingleUpload(req)
  const slot = await uploadSlot(application, text(fields.slot, 60))
  const label = slot?.label || text(fields.label, 120) || file.filename
  const aiAnalysis = slot ? await analyzeCaseUpload({ docType: slot.docType, file, quotaKey: `staff:${viewer.id}`, req, expected: expectedOf(slot) }) : null
  const db = await getDb()
  const stored = await putBlob(`applications/${application.id}/extra-${file.filename}`, file.data, { contentType: file.contentType })
  await db.insert(applicationDocuments).values({
    applicationId: application.id,
    slot: slot?.slot || `extra.${Date.now()}`,
    docType: slot?.docType || 'other',
    label,
    pathname: stored.pathname,
    url: stored.url,
    filename: file.filename,
    contentType: file.contentType,
    size: file.size,
    source: 'staff',
    aiAnalysis,
    uploadedBy: viewer.id,
  })
  await addEvent(db, { applicationId: application.id, actor: viewer, type: 'document', message: slot ? `Added a new copy of the ${label.toLowerCase()}, replacing the earlier one` : `Added a document: ${label}` })
  await recordAudit({ req, actor: viewer, action: 'application.document_added', entityType: 'application', entityId: application.id, detail: { label, ...(slot ? { slot: slot.slot } : {}) } })
  // The new copy's figures and findings replace the old one's in the rules and the summary.
  if (slot) await runPrescreen(application.id, { actor: viewer })
  return loadCase(application.id, viewer)
}

const FIGURE_LABELS = { netPay: 'Net monthly pay', averageMonthlyCredits: 'Average monthly bank credits', annualTurnover: 'Annual turnover', orderValue: 'Order or invoice value' }

/**
 * Figures from documents, entered by an officer: for when the AI couldn't read a payslip,
 * bank statement, tax return or invoice (no model connected, the service down, an
 * unreadable file), or read it wrongly. An entered figure is used by the credit rules in
 * place of the AI's; a blank one goes back to the AI's. Who entered it, and when, is kept
 * and shown, and the rules run again.
 */
const setFigures = async (req, res, { params }) => {
  const viewer = await requireUser(req, { permission: 'cases.work' })
  const application = await findVisibleApplication(viewer, params.id, { change: true })
  assertNotHeld(viewer, application)
  const allowed = MANUAL_FIGURES[application.loanType] || {}
  const note = text(req.body?.note, 300) || null
  const figures = { ...(application.checks?.figures || {}) }
  const changed = []
  for (const key of Object.keys(allowed)) {
    if (!(key in (req.body || {}))) continue
    const raw = req.body[key]
    if (raw === null || raw === '') {
      if (figures[key]) changed.push(`${FIGURE_LABELS[key]} cleared`)
      delete figures[key]
      continue
    }
    const value = Number(String(raw).replace(/[^0-9.]/g, ''))
    if (!Number.isFinite(value) || value <= 0 || value > 1e9) fail(400, `${FIGURE_LABELS[key]} must be an amount in kwacha.`, 'invalid_figure')
    figures[key] = { value, by: viewer.id, byName: viewer.name, at: new Date().toISOString(), note }
    changed.push(`${FIGURE_LABELS[key]} K${value.toLocaleString()}`)
  }
  if (!changed.length) fail(400, 'Enter at least one figure.', 'nothing_to_save')

  const db = await getDb()
  await db.update(applications).set({ checks: { ...(application.checks || {}), figures }, updatedAt: new Date() }).where(eq(applications.id, application.id))
  await addEvent(db, { applicationId: application.id, actor: viewer, type: 'note', message: `Figures from documents entered: ${changed.join(', ')}${note ? `. ${note}` : ''}` })
  await recordAudit({ req, actor: viewer, action: 'application.figures_entered', entityType: 'application', entityId: application.id, detail: { reference: application.reference, figures: Object.fromEntries(Object.entries(figures).map(([key, entry]) => [key, entry.value])) } })
  await runPrescreen(application.id, { actor: viewer })
  return loadCase(application.id, viewer)
}

const rerunPrescreen = async (req, res, { params }) => {
  const viewer = await requireUser(req, { permission: 'cases.work' })
  const application = await findVisibleApplication(viewer, params.id, { change: true })
  assertNotHeld(viewer, application)
  await runPrescreen(application.id, { actor: viewer })
  await recordAudit({ req, actor: viewer, action: 'application.prescreen_rerun', entityType: 'application', entityId: application.id })
  return loadCase(application.id, viewer)
}

/**
 * A field visit: where the staff member is now, with a note. Needs their device's location.
 * Like a note, open on any case they see (an agent visits its customer whatever the stage).
 */
const logVisit = async (req, res, { params }) => {
  const viewer = await requireUser(req, { permission: 'applications.note' })
  const application = await findVisibleApplication(viewer, params.id)
  const latitude = Number(req.body?.latitude)
  const longitude = Number(req.body?.longitude)
  if (!Number.isFinite(latitude) || Math.abs(latitude) > 90 || !Number.isFinite(longitude) || Math.abs(longitude) > 180) {
    fail(400, 'Your device did not provide a location.', 'invalid_location')
  }
  const accuracy = Number(req.body?.accuracy)
  const note = text(req.body?.note, 500)
  const db = await getDb()
  await db.insert(locations).values({
    applicationId: application.id,
    source: 'field_visit',
    latitude,
    longitude,
    accuracyMeters: Number.isFinite(accuracy) ? Math.round(accuracy) : null,
    note: note || null,
    capturedBy: viewer.id,
    capturedByName: viewer.name,
  })
  await addEvent(db, { applicationId: application.id, actor: viewer, type: 'visit', message: note ? `Field visit: ${note}` : 'Field visit logged' })
  await recordAudit({ req, actor: viewer, action: 'application.visit_logged', entityType: 'application', entityId: application.id })
  return loadCase(application.id, viewer)
}

/**
 * Pulls a credit bureau report, only with the applicant's recorded consent, for the
 * person the application is about. Staff wait for the answer (at most the bureau's
 * timeout); each pull is kept, so the case shows every enquiry made.
 */
const runCreditCheck = async (req, res, { params }) => {
  const viewer = await requireUser(req, { permission: 'cases.work' })
  const application = await findVisibleApplication(viewer, params.id, { change: true })
  assertNotHeld(viewer, application)
  try {
    await pullCreditReport(application, { actor: viewer, req })
  } catch (error) {
    if (!(error instanceof CreditPullError)) throw error
    fail(error.status, error.message, error.code)
  }
  return loadCase(application.id, viewer)
}

// ---------------------------------------------------------------------------
// Customer: answering an information request
// ---------------------------------------------------------------------------

const assertAwaitingCustomer = (application) => {
  if (application.status !== 'info_requested') fail(409, 'We are not waiting for anything from you on this application.', 'invalid_state')
}

/**
 * One file in reply to a request. Sent for a document the officer named (`fields.slot`),
 * it is checked by the AI like the original upload and replaces it; the applicant sees
 * any problems they can fix straight away. Anything else is kept as "other".
 */
const addCustomerDocument = async (req, res, { params }) => {
  const viewer = await requireUser(req, { roles: ['customer'] })
  const application = await findVisibleApplication(viewer, params.id)
  assertAwaitingCustomer(application)
  const { fields, file } = await readSingleUpload(req)
  const requested = (application.infoRequest?.documents || []).map((entry) => entry.slot)
  const slot = await uploadSlot(application, text(fields.slot, 60), requested)
  const label = slot?.label || text(fields.label, 120) || file.filename
  const aiAnalysis = slot ? await analyzeCaseUpload({ docType: slot.docType, file, quotaKey: application.applicantEmail, req, expected: expectedOf(slot) }) : null
  const db = await getDb()
  const stored = await putBlob(`applications/${application.id}/response-${file.filename}`, file.data, { contentType: file.contentType })
  const [document] = await db
    .insert(applicationDocuments)
    .values({
      applicationId: application.id,
      slot: slot?.slot || `response.${Date.now()}`,
      docType: slot?.docType || 'other',
      label,
      pathname: stored.pathname,
      url: stored.url,
      filename: file.filename,
      contentType: file.contentType,
      size: file.size,
      source: 'info_response',
      aiAnalysis,
      uploadedBy: viewer.id,
    })
    .returning({ id: applicationDocuments.id, slot: applicationDocuments.slot, label: applicationDocuments.label, filename: applicationDocuments.filename })
  // Only what the applicant can act on: never the authenticity concerns, which are for staff.
  const check = aiAnalysis ? { checked: true, matchesExpectedType: aiAnalysis.matchesExpectedType, detectedType: aiAnalysis.detectedType, issues: aiAnalysis.issues.map((issue) => issue.message) } : { checked: false }
  return { document: { ...document, check } }
}

const respondToRequest = async (req, res, { params }) => {
  const viewer = await requireUser(req, { roles: ['customer'] })
  const application = await findVisibleApplication(viewer, params.id)
  assertAwaitingCustomer(application)
  const message = text(req.body?.message, 2000)
  const db = await getDb()
  const [responses] = await db
    .select({ id: applicationDocuments.id })
    .from(applicationDocuments)
    .where(and(eq(applicationDocuments.applicationId, application.id), eq(applicationDocuments.source, 'info_response')))
    .orderBy(desc(applicationDocuments.createdAt))
    .limit(1)
  if (!message && !responses) fail(400, 'Write a reply or attach a document.', 'invalid_input')

  // Back to where the case was: its state's category (the state itself never changed).
  const { flow, state } = await caseWorkflow(application)
  const nextStatus = flow.analysis.categories[state.id]
  await db.transaction(async (tx) => {
    // Only from the state the customer saw: staff may have moved the case on meanwhile.
    const [updated] = await tx
      .update(applications)
      .set({ status: nextStatus, infoRequest: null, version: application.version + 1, updatedAt: new Date() })
      .where(and(eq(applications.id, application.id), eq(applications.status, application.status), eq(applications.version, application.version)))
      .returning({ id: applications.id })
    if (!updated) fail(409, 'This application changed while you were replying. Refresh the page.', 'stale')
    await addEvent(tx, {
      applicationId: application.id,
      actor: viewer,
      type: 'info_response',
      fromStatus: 'info_requested',
      toStatus: nextStatus,
      message: message || 'Sent the requested documents',
      visibleToCustomer: true,
    })
  })
  await recordAudit({ req, actor: viewer, action: 'application.info_response', entityType: 'application', entityId: application.id })
  const recipients = application.assignedOfficer ? [application.assignedOfficer] : await creditStaffIds({ branchId: application.branchId })
  afterResponse('staff notifications', () =>
    notifyUsers(recipients, { type: 'customer_replied', title: `The applicant replied on ${application.reference}`, body: message || 'They sent the requested documents.', applicationId: application.id }, { origin: appOrigin(req) })
  )
  // New documents may change the facts the rules see.
  afterResponse('prescreen after response', () => runPrescreen(application.id))
  return { ok: true }
}

// ---------------------------------------------------------------------------
// Customer: the offer, and withdrawing
// ---------------------------------------------------------------------------

const offerTerms = (application) => `offer:K${application.approvedAmount ?? application.amount}x${application.approvedTenure ?? application.tenure}m:total K${application.totalRepayable}`

/** The customer accepts the approved offer. Records the exact terms agreed to. */
const acceptOffer = async (req, res, { params }) => {
  const viewer = await requireUser(req, { roles: ['customer'] })
  const application = await findVisibleApplication(viewer, params.id)
  const { state } = await caseWorkflow(application)
  if (state.type !== 'offer' || application.status !== 'approved') fail(409, 'There is no offer waiting for you on this application.', 'invalid_state')
  // Where the offer stage doesn't send the offer letter, staff approve it: nothing for the customer to accept.
  if (!stateDocuments(state, (await caseWorkflow(application)).flow.definition).some((entry) => isOfferDocument(entry.kind))) fail(409, 'We’re finalising your offer: there’s nothing for you to accept here.', 'invalid_state')
  if (application.offerExpiresAt && new Date(application.offerExpiresAt) < new Date()) fail(409, 'This offer has expired. You are welcome to apply again.', 'offer_expired')

  // With signing on: they have read the documents and signed. No second code: they signed
  // in with one emailed to them, which the signature record says.
  const { requireSignature } = await getSetting('offers')
  let signed = null
  if (requireSignature) {
    if (req.body?.agreed !== true) fail(400, 'Confirm that you have read the offer letter.', 'agreement_required')
    const signature = parseSignature(req.body?.signature)
    signed = await signOfferDocuments({ application, signature, req, confirmedBy: 'sign_in' })
  }

  const db = await getDb()
  let accepted
  try {
    accepted = await db.transaction(async (tx) => {
      const moved = await systemTransition(tx, application, state.offer.onAccept, {
        expectState: state.id,
        actor: viewer,
        changes: { acceptedAt: new Date() },
        event: { type: 'status', message: signed ? `Offer accepted and signed by ${signed.signerName}` : 'Offer accepted', visibleToCustomer: true },
      })
      if (!moved) fail(409, 'This offer changed. Refresh the page.', 'stale')
      await tx.insert(consents).values({
        applicationId: application.id,
        type: 'offer',
        granted: true,
        noticeVersion: signed ? `${offerTerms(application)}:signature ${signed.id}` : offerTerms(application),
        method: signed ? 'signature_and_code' : 'applicant_checkbox',
        capturedBy: viewer.id,
        ip: clientIpOf(req),
      })
      return moved
    })
  } catch (error) {
    await discardSignature(signed)
    throw error
  }
  await recordAudit({ req, actor: viewer, action: 'application.offer_accepted', entityType: 'application', entityId: application.id, detail: { reference: application.reference, signature: signed?.id ?? null } })
  afterResponse('staff notifications', async () =>
    notifyUsers(followerIds(application).length ? followerIds(application) : await creditStaffIds({ branchId: application.branchId }), { type: 'offer_accepted', title: `${application.reference}: offer accepted`, body: 'Ready for payout.', applicationId: application.id }, { origin: appOrigin(req) })
  )
  sendStageDocuments(req, accepted.application, viewer)
  if (accepted.target.handToLms) await handToLms(accepted.application)
  return { ok: true }
}

/** The customer withdraws (including turning down an offer). */
const withdrawApplication = async (req, res, { params }) => {
  const viewer = await requireUser(req, { roles: ['customer'] })
  const application = await findVisibleApplication(viewer, params.id)
  if (!WITHDRAWABLE_STATUSES.includes(application.status)) fail(409, 'This application can no longer be withdrawn.', 'invalid_state')
  const why = text(req.body?.reason, 500) || (application.status === 'approved' ? 'Turned down the offer' : 'Withdrawn by the applicant')
  const db = await getDb()
  // A payout or acceptance landing at the same moment must win, not be overwritten.
  const moved = await systemTransition(db, application, 'withdrawn', {
    actor: viewer,
    changes: { withdrawnAt: new Date(), closedReason: why },
    event: { type: 'status', message: application.status === 'approved' ? `Offer turned down: ${why}` : `Withdrawn: ${why}`, visibleToCustomer: true },
  })
  if (!moved) fail(409, 'This application changed a moment ago. Refresh the page to see where it stands.', 'stale')
  await recordAudit({ req, actor: viewer, action: 'application.withdrawn', entityType: 'application', entityId: application.id, detail: { reference: application.reference } })
  return { ok: true }
}

/** Cron: offers not accepted in time lapse, and the customer is told. */
export const expireOffers = async (origin) => {
  const db = await getDb()
  // Only offers get a deadline (on entering the offer state), so these are all offers.
  const due = await db
    .select()
    .from(applications)
    .where(and(eq(applications.status, 'approved'), lt(applications.offerExpiresAt, new Date())))
  const lapsed = []
  for (const candidate of due) {
    const moved = await systemTransition(db, candidate, 'expired', {
      expectState: candidate.state,
      changes: { closedReason: 'Offer not accepted in time' },
      event: { type: 'status', message: 'The offer expired before it was accepted', visibleToCustomer: true },
    })
    if (moved) lapsed.push(moved.application)
  }
  for (const application of lapsed) {
    await sendApplicationUpdateEmail(application.applicantEmail, {
      reference: application.reference,
      headline: 'Your loan offer has expired',
      body: 'The loan offer on your application was not accepted in time, so it has lapsed. You are welcome to apply again.',
      url: `${origin}/my-applications`,
    }).catch(() => {})
  }
  return lapsed.length
}

// ---------------------------------------------------------------------------
// Credit rules and settings (admin; officers may read the rules)
// ---------------------------------------------------------------------------

const getRules = async (req) => {
  await requireUser(req, { anyPermission: ['rules.view', 'rules.manage'] })
  const [published, draft, history] = await Promise.all([getPublishedRuleset(), getDraftRuleset(), listRulesetHistory()])
  return {
    published: { version: published.version, policies: rulesToPolicies(published.rules), eligibility: rulesetEligibility(published.rules), publishedAt: published.publishedAt, note: published.note },
    draft: draft ? { policies: rulesToPolicies(draft.rules), eligibility: rulesetEligibility(draft.rules), note: draft.note } : null,
    history,
    facts: FACTS,
    // For the product eligibility rules: the figures they may test, and the products and loan types they can name.
    eligibilityFacts: ELIGIBILITY_FACTS,
    products: liveProducts(await getProducts()).map(({ id, name, loanType, form, enabled }) => ({ id, name, loanType, form, enabled })),
    loanTypes: buildLoanTypes(await getSetting('loanTypes')),
  }
}

/** Eligibility rules as sent, checked against the products and loan types that exist. */
const cleanEligibility = async (rules) =>
  validateEligibilityRules(rules, {
    productIds: liveProducts(await getProducts()).map((product) => product.id),
    loanTypeKeys: buildLoanTypes(await getSetting('loanTypes')).map((type) => type.key),
  })

const saveDraft = async (req) => {
  const actor = await requireUser(req, { permission: 'rules.manage' })
  let policies
  let eligibility
  try {
    policies = validatePolicies(req.body?.policies)
    // Left out: the eligibility rules stay as they are in the draft (or as published).
    eligibility =
      req.body?.eligibility === undefined ? rulesetEligibility(((await getDraftRuleset()) || (await getPublishedRuleset())).rules) : await cleanEligibility(req.body.eligibility)
  } catch (error) {
    fail(400, error.message, 'invalid_rules')
  }
  const draft = await saveDraftRuleset({ policies, eligibility }, text(req.body?.note, 300) || null, actor)
  await recordAudit({ req, actor, action: 'rules.draft_saved', entityType: 'ruleset', entityId: draft.id, detail: { policies: policies.length, eligibility: eligibility.length } })
  return { draft: { policies, eligibility, note: draft.note } }
}

const discardDraft = async (req) => {
  const actor = await requireUser(req, { permission: 'rules.manage' })
  const draft = await getDraftRuleset()
  if (draft) {
    const db = await getDb()
    await db.delete(schema.rulesets).where(eq(schema.rulesets.id, draft.id))
    await recordAudit({ req, actor, action: 'rules.draft_discarded', entityType: 'ruleset', entityId: draft.id })
  }
  return { ok: true }
}

/** Every published or retired version with its policies, newest first (for viewing and restoring). */
const listVersions = async (req) => {
  await requireUser(req, { anyPermission: ['rules.view', 'rules.manage'] })
  const db = await getDb()
  const rows = await db.select().from(schema.rulesets).where(ne(schema.rulesets.status, 'draft')).orderBy(desc(schema.rulesets.version)).limit(30)
  return {
    versions: rows.map((row) => ({ version: row.version, status: row.status, note: row.note, publishedAt: row.publishedAt, policies: rulesToPolicies(row.rules), eligibility: rulesetEligibility(row.rules) })),
  }
}

/** Copies an earlier version into the draft. Nothing is published until an admin does so. */
const restoreVersion = async (req) => {
  const actor = await requireUser(req, { permission: 'rules.manage' })
  const version = Number(req.body?.version)
  if (!Number.isInteger(version)) fail(400, 'Choose a version to restore.', 'invalid_version')
  const db = await getDb()
  const [row] = await db.select().from(schema.rulesets).where(eq(schema.rulesets.version, version)).limit(1)
  if (!row) fail(404, 'That version does not exist.', 'not_found')
  let policies
  let eligibility
  try {
    policies = validatePolicies(rulesToPolicies(row.rules))
    eligibility = await cleanEligibility(rulesetEligibility(row.rules))
  } catch (error) {
    fail(400, error.message, 'invalid_rules')
  }
  const draft = await saveDraftRuleset({ policies, eligibility }, `Restored from version ${version}`, actor)
  await recordAudit({ req, actor, action: 'rules.version_restored', entityType: 'ruleset', entityId: draft.id, detail: { fromVersion: version, policies: policies.length } })
  return { draft: { policies, eligibility, note: draft.note } }
}

const SIMULATION_SAMPLE = 300

/**
 * Replays recent applications' stored facts through proposed rules, so an admin sees how
 * outcomes would change before publishing. Uses the facts recorded at prescreen time.
 */
const simulate = async (req) => {
  await requireUser(req, { permission: 'rules.manage' })
  let rules
  try {
    rules = flattenPolicies(validatePolicies(req.body?.policies))
  } catch (error) {
    fail(400, error.message, 'invalid_rules')
  }
  const db = await getDb()
  const rows = await db
    .select({ id: applications.id, reference: applications.reference, applicantName: applications.applicantName, loanType: applications.loanType, facts: prescreens.facts, outcome: prescreens.outcome })
    .from(prescreens)
    .innerJoin(applications, eq(applications.id, prescreens.applicationId))
    .orderBy(desc(applications.submittedAt))
    .limit(SIMULATION_SAMPLE)

  const tally = () => ({ pass: 0, refer: 0, decline: 0 })
  const current = tally()
  const proposed = tally()
  const changed = []
  const firing = {}
  rows.forEach((row) => {
    const next = evaluateRules(rules, row.facts, row.loanType)
    current[row.outcome] += 1
    proposed[next.outcome] += 1
    next.results.filter((result) => result.state === 'fired').forEach((result) => {
      firing[result.id] = (firing[result.id] || 0) + 1
    })
    if (next.outcome !== row.outcome) changed.push({ id: row.id, reference: row.reference, applicantName: row.applicantName, from: row.outcome, to: next.outcome })
  })
  return { sample: rows.length, current, proposed, changed: changed.slice(0, 50), changedCount: changed.length, firing }
}

const publish = async (req) => {
  const actor = await requireUser(req, { permission: 'rules.manage' })
  const published = await publishDraftRuleset(actor, text(req.body?.note, 300) || null)
  if (!published) fail(400, 'There is no draft to publish.', 'no_draft')
  await recordAudit({ req, actor, action: 'rules.published', entityType: 'ruleset', entityId: published.id, detail: { version: published.version } })
  return { published }
}

/** Facts for an application, recomputed now — for the "why" panel when no prescreen exists yet. */
const previewFacts = async (req, res, { params }) => {
  const viewer = await requireUser(req, { permission: 'cases.work' })
  const application = await findVisibleApplication(viewer, params.id)
  const { documents, points, crb } = await loadFactInputs(application.id)
  return { facts: computeFacts(application, documents, { locations: points, crbScore: crb?.score ?? null }) }
}

export const workflowRoutes = [
  ['POST', '/applications/:id/offer/accept-signed', acceptFromSignedOffer],
  ['POST', '/applications/:id/actions', act],
  ['POST', '/applications/:id/documents', addStaffDocument],
  ['POST', '/applications/:id/verifications', verify],
  ['POST', '/applications/:id/verifications/comments', commentOnVerification],
  ['PUT', '/applications/:id/valuations/:index', saveValuation],
  ['POST', '/applications/:id/conditions/:conditionId', setCondition],
  ['POST', '/applications/:id/valuations/:index/report', uploadValuationReport],
  ['PUT', '/applications/:id/legal/:index', saveLegal],
  ['POST', '/applications/:id/legal/:index/documents/:slot', uploadLegalDocument],
  ['POST', '/applications/:id/prescreen', rerunPrescreen],
  ['POST', '/applications/:id/figures', setFigures],
  ['GET', '/applications/:id/facts', previewFacts],
  ['POST', '/applications/:id/visits', logVisit],
  ['POST', '/applications/:id/crb', runCreditCheck],
  ['GET', '/officers', listOfficers],
  ['GET', '/applications/:id/assignees', listAssignees],
  ['POST', '/me/applications/:id/documents', addCustomerDocument],
  ['POST', '/me/applications/:id/respond', respondToRequest],
  ['POST', '/me/applications/:id/accept', acceptOffer],
  ['POST', '/me/applications/:id/withdraw', withdrawApplication],
  ['GET', '/rules', getRules],
  ['GET', '/rules/versions', listVersions],
  ['POST', '/rules/restore', restoreVersion],
  ['PUT', '/rules/draft', saveDraft],
  ['DELETE', '/rules/draft', discardDraft],
  ['POST', '/rules/simulate', simulate],
  ['POST', '/rules/publish', publish],
]

