import crypto from 'node:crypto'
import { and, asc, desc, eq, ilike, inArray, isNull, or, sql } from 'drizzle-orm'
import { alias } from 'drizzle-orm/pg-core'
import kv from '../_lib/kv.js'
import { getDb, schema } from '../_lib/db/client.js'
import { fail, text, email as parseEmail } from '../_lib/http.js'
import { can, requireUser, staffWith } from '../_lib/rbac.js'
import { activeUser, attributionFor, resolveReferral } from '../_lib/attribution.js'
import { unindexDraft } from '../_lib/drafts.js'
import { ensureOfferDocuments } from '../_lib/offerDocuments.js'
import { earlyOfferCheck } from '../_lib/earlyOffer.js'
import { signaturesOf } from '../_lib/signing.js'
import { customerMaySee, findStageDocument, issueStageDocuments, stageDocumentsOf, updateDocumentMeta } from '../_lib/stageDocuments.js'
import { isOfferDocument, stateDocuments } from '../../src/config/workflow.js'
import { TEMPLATE_KIND_KEYS } from '../../src/config/templates.js'
import { recordAudit } from '../_lib/audit.js'
import { copyBlob, deleteBlobsForDraft, readBlob } from '../_lib/blob.js'
import { afterResponse } from '../_lib/after.js'
import { addEvent, applicantFromData, findVisibleApplication, nextReference, scopeFor } from '../_lib/applications.js'
import { getLms } from '../_lib/lms/index.js'
import { aiInsightsEnabled } from '../_lib/ai/index.js'
import { refuseStaffEmail } from '../_lib/staffEmail.js'
import { queueLmsSync, syncApplicationToLms } from '../_lib/lms/sync.js'
import { getPublishedWorkflow } from '../_lib/workflowVersions.js'
import { caseWorkflow, queueCondition, seesBranch, workflowView } from '../_lib/workflow.js'
import { resolveState } from '../../src/config/workflow.js'
import { runPrescreen } from '../_lib/prescreen/run.js'
import { autoPullCreditReport } from '../_lib/crb/pull.js'
import { enterPreApproval, initialPreApproval, listPartners } from '../_lib/preApproval.js'
import { listBranches } from '../_lib/branches.js'
import { branchLabel } from '../../src/config/branches.js'
import { contactOf, smsAvailable, stillVerified, verificationRequired } from '../_lib/verification.js'
import { describeFlags, identityFlags } from '../_lib/identityFlags.js'
import { applicationKyc, draftLookup, forgetDraftLookup, kycAvailability } from '../_lib/kyc/lookups.js'
import { readPath } from '../../src/config/kyc.js'
import { verifyApplicationWithZra } from '../_lib/zra/verifyApplication.js'
import { BUILT_IN_PRODUCT_IDS, buildLoanTypes, priceLoan, productFor } from '../../src/config/loanProducts.js'
import { getApplicationProduct, getCollateralCatalog, getProductConfig, getProducts } from '../_lib/products.js'
import { APPLICATION_STATUSES, APPROVED_STATUSES, OPEN_STATUSES, WITHDRAWABLE_STATUSES, describeSlot, isCollateralProofSlot, requestableSlots, requiredSlots, slotFromDraftPath, supersededDocuments } from '../../src/config/applications.js'
import { activeCatalog, collateralErrors, collateralRequirement, stampCollateral } from '../../src/config/collateral.js'
import { affordabilityError, eligibilityFor, readFigures } from '../../src/config/eligibility.js'
import { checkSubmission, matchDraft } from '../_lib/matching.js'
import { openConditions } from '../../src/config/conditions.js'
import { asksForGuarantors, cleanGuarantors, guarantorErrors } from '../../src/config/guarantors.js'
import { isMatchingId } from '../../src/config/loanProducts.js'
import { crbApplies } from '../../src/config/applicantRules.js'
import { isStaffRole } from '../../src/config/roles.js'
import { CONSENT_NOTICES } from '../../src/config/consent.js'
import { checkOtp, consumeOtp } from '../_lib/otp.js'
import { clientIp } from '../_lib/http.js'
import { getCrb, refreshCrb } from '../_lib/crb/index.js'
import { currentConsentVersion } from '../_lib/legal.js'
import { getSetting } from '../_lib/settings.js'
import { summarizeTerms } from '../../src/config/loanTerms.js'
import { creditStaffIds, notifyUsers } from '../_lib/notify.js'
import { appOrigin } from '../_lib/http.js'
import { mapApplicationToFormState, selectLatestApplication } from '../../src/utils/applicationPrefillMapper.js'

const { applications, applicationDocuments, applicationEvents, users, prescreens, appraisals, consents, locations, crbReports } = schema
const sourcer = alias(users, 'sourcer')
const officer = alias(users, 'officer')
const rmUser = alias(users, 'rm_user')

const DRAFT_MARKER = '__draftFile__'

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

const bearer = (req) => {
  const header = req.headers.authorization || ''
  return header.startsWith('Bearer ') ? header.slice(7).trim() : null
}

/** The email a draft token belongs to, or null. */
const draftEmailFor = async (token) => (token ? kv.get(`draftToken:${token}`) : null)

/** Draft paths of the files still attached in the submitted data (a removed file can linger in the draft record). */
const attachedDraftPaths = (value, found = new Set()) => {
  if (Array.isArray(value)) value.forEach((item) => attachedDraftPaths(item, found))
  else if (value && typeof value === 'object') {
    if (typeof value[DRAFT_MARKER] === 'string') found.add(value[DRAFT_MARKER])
    else Object.values(value).forEach((child) => attachedDraftPaths(child, found))
  }
  return found
}

/** Replaces attachment markers with null — for prefill, where files must be attached afresh. */
const stripAttachments = (value) => {
  if (Array.isArray(value)) return value.map(stripAttachments)
  if (value && typeof value === 'object') {
    if (DRAFT_MARKER in value) return null
    return Object.fromEntries(Object.entries(value).map(([key, child]) => [key, stripAttachments(child)]))
  }
  return value
}

const deleteDraft = async (email, draft, token) => {
  const aliases = [...new Set([...(draft?.aliases || []), email])]
  await Promise.all(aliases.map((key) => kv.del(`draft:${key}`)))
  if (token) await kv.del(`draftToken:${token}`)
  await unindexDraft(draft?.id)
  if (draft) await deleteBlobsForDraft(draft).catch((error) => console.warn(`[submit] draft files not removed: ${error?.message}`))
}

// ---------------------------------------------------------------------------
// Submit
// ---------------------------------------------------------------------------

/**
 * POST /applications — files a completed application.
 *
 * Authorised by the draft token of the draft holding the files. The body is the wizard's
 * state with attachments as draft markers:
 *   { submissionKey, loanType, data, loanData: { amount, tenure, productId }, referralCode?,
 *     consents: { dataProcessing, location, crb }, location?: { latitude, longitude, accuracy },
 *     assisted?, consentCode? (or consents.agentConfirmed, with the customer code switched off) }
 *
 * Assisted (a DSA or RM filling it in with the customer): the staff session is sent
 * alongside, the application is credited to them, and the customer's agreement is shown
 * by the code emailed to them (POST /api/otp/request, purpose "consent"), which they read
 * back to the agent.
 *
 * `submissionKey` makes this idempotent: the same key returns the application already
 * filed, so a retry after a dropped connection can never file the loan twice.
 */
const submitApplication = async (req) => {
  const body = req.body || {}
  const token = bearer(req)
  const tokenEmail = await draftEmailFor(token)
  if (!tokenEmail) fail(401, 'Your session has expired. Save your application again and resubmit.', 'invalid_token')
  const session = body.assisted ? await staffWith(req, 'applications.assist') : null
  if (body.assisted && !session) {
    fail(403, 'Your role can’t submit applications for customers. Sign in as an agent or relationship manager (with two-step sign-in set up, if your role needs it).', 'forbidden')
  }
  // Only set for assisted submissions; everything else is the applicant acting for themselves.
  const staff = session

  const submissionKey = text(body.submissionKey, 100)
  const loanType = body.loanType
  const data = body.data
  const amount = Number(body.loanData?.amount)
  const tenure = Number(body.loanData?.tenure)
  if (submissionKey.length < 8) fail(400, 'Missing submission key.', 'invalid_input')
  if (!['personal', 'business'].includes(loanType) || !data || typeof data !== 'object') fail(400, 'Choose a loan product.', 'invalid_input')

  const db = await getDb()
  const [existing] = await db.select().from(applications).where(eq(applications.submissionKey, submissionKey)).limit(1)
  if (existing) return { id: existing.id, reference: existing.reference, duplicate: true }

  // The product applied for; older clients send only the form, meaning its built-in product.
  if (isMatchingId(body.loanData?.productId)) fail(400, 'Choose one of the loans you qualify for before submitting.', 'product_unavailable')
  const product = await getProductConfig(text(body.loanData?.productId, 40) || loanType)
  if (!product?.enabled || product.form !== loanType) fail(400, 'This loan product isn’t available at the moment.', 'product_unavailable')
  if (!Number.isFinite(amount) || amount < product.minAmount || amount > product.maxAmount) {
    fail(400, `Choose an amount between K${product.minAmount.toLocaleString()} and K${product.maxAmount.toLocaleString()}.`, 'invalid_amount')
  }
  if (!Number.isInteger(tenure) || tenure < product.minTenure || tenure > product.maxTenure) {
    fail(400, `Choose a tenure between ${product.minTenure} and ${product.maxTenure} months.`, 'invalid_tenure')
  }
  const price = priceLoan(amount, tenure, product)
  // How they came to this product: the website finder, on what they said they earn, or
  // "we'll match you", on what their documents show (checked once the documents are known, below).
  const route = body.loanData?.matchType ? 'match' : 'finder'
  const stated = { income: body.loanData?.income, commitments: Number(String(body.loanData?.commitments ?? '').replace(/[^0-9.]/g, '')) || 0 }
  // The finder: what they earn decides what they qualify for (src/config/eligibility.js), and an instalment within their budget.
  if (route === 'finder') {
    const unaffordable = affordabilityError(product, readFigures(stated), amount, tenure)
    if (unaffordable) fail(400, unaffordable, 'not_eligible')
  }

  const applicant = applicantFromData(loanType, data)
  if (applicant.name.length < 2 || !parseEmail(applicant.email)) fail(400, 'The applicant’s name and email are required.', 'invalid_input')
  await refuseStaffEmail(applicant.email)

  // The files are in the draft kept under the applicant's email — built by the applicant,
  // or by the agent on their behalf.
  const draftEmail = tokenEmail
  if (tokenEmail !== applicant.email) {
    fail(409, 'The email on your application changed since it was last saved. Wait a moment and submit again.', 'email_changed')
  }
  const draft = await kv.get(`draft:${draftEmail}`)
  // Started in their own name: the email or phone they verified with a code is still the
  // one on the form (api/_lib/verification.js). An agent's customer confirms with their own code.
  const contactVerification = draft?.verified && stillVerified(draft.verified, contactOf(loanType, data)) ? draft.verified : null
  if (!staff && !contactVerification && (await verificationRequired())) {
    fail(
      409,
      draft?.verified
        ? `You changed your ${draft.verified.channel === 'phone' ? 'phone number' : 'email address'} after confirming it. Confirm the new one with a code before you submit.`
        : 'Confirm your email address or phone number with a code before you submit.',
      'verification_required'
    )
  }
  const attached = attachedDraftPaths(data)
  const slotRefs = {}
  Object.entries(draft?.documents || {}).forEach(([path, ref]) => {
    const slot = slotFromDraftPath(path)
    if (slot && attached.has(path)) slotRefs[slot] = ref
  })
  const missing = requiredSlots(product, data).filter((slot) => !slotRefs[slot])
  if (missing.length) {
    fail(
      400,
      `These documents haven’t finished uploading: ${missing.map((slot) => describeSlot(product, slot).label).join(', ')}. Wait a moment and submit again.`,
      'missing_documents'
    )
  }
  // Collateral the product asks for at this amount: enough of it, of the kinds it accepts
  // (src/config/collateral.js), filed with today's haircut and loan-to-value. Not asked: none kept.
  const collateralCatalog = await getCollateralCatalog()
  const collateralProblems = Object.values(collateralErrors(product, data, amount, collateralCatalog))
  if (collateralProblems.length) fail(400, collateralProblems[0], 'invalid_collateral')
  if (collateralRequirement(product, amount) === 'none') delete data.collateral
  else data.collateral = { items: stampCollateral(data, collateralCatalog) }
  // Guarantors the product asks for (src/config/guarantors.js): checked, and filed clean; none kept when it doesn't ask.
  const guarantorProblems = Object.values(guarantorErrors(product, data))
  if (guarantorProblems.length) fail(400, guarantorProblems[0], 'invalid_guarantors')
  if (asksForGuarantors(product)) data.guarantors = cleanGuarantors(data)
  else delete data.guarantors
  // Only the documents this product asks for (and its directors' and collateral proofs) are filed.
  const asked = new Set(requestableSlots(product, data).map((entry) => entry.slot))
  const pledged = Array.isArray(data.collateral?.items) ? data.collateral.items.length : 0
  Object.keys(slotRefs).forEach((slot) => {
    // Each pledged item may have any number of proof files (collateral.0.0, collateral.0.1, …).
    if (!asked.has(slot) && !isCollateralProofSlot(slot, pledged)) delete slotRefs[slot]
  })
  // The product eligibility rules (Policy rules → Product eligibility), on the server's own
  // analyses of exactly these files: they decide a matched application, and are kept for
  // the officer on one from the finder (src/config/productEligibility.js, _lib/matching.js).
  const analysed = await Promise.all(
    Object.entries(slotRefs).map(async ([slot, ref]) => {
      const kept = await kv.get(`aiAnalysis:${draftEmail}:${slot}`)
      return { slot, docType: describeSlot(product, slot).docType, aiAnalysis: kept && kept.filename === ref.filename && kept.size === ref.size ? kept.analysis : null }
    })
  )
  const qualification = await checkSubmission(product, { route, data, documents: analysed, stated, amount, tenure, acceptDocumentIssues: body.loanData?.acceptDocumentIssues === true })
  if (qualification.error) fail(400, qualification.error, 'not_eligible')
  // The figures it qualified on: the credit rules compare a stated income with the payslips and statements.
  const figures = readFigures({ income: qualification.income, commitments: stated.commitments })
  const qualified = eligibilityFor(product, figures)
  const { error: _ignored, income: _income, ...outcome } = qualification
  data.eligibility = { ...figures, budget: qualified.budget, maxAmount: qualified.maxAmount, repaymentShare: product.eligibility.repaymentShare, ...outcome }

  const wanted = body.consents || {}
  if (!wanted.dataProcessing) fail(400, 'Please accept the terms before submitting.', 'consent_required')
  // Settings → Applicant experience: off, the agent confirms the customer agrees (recorded as such).
  const codeRequired = staff ? (await getSetting('customerOptions')).assistedConsentCode !== false : false
  if (staff && !codeRequired && !wanted.agentConfirmed) fail(400, 'Confirm the customer agrees to this application and the terms.', 'agent_confirmation_required')
  if (codeRequired) {
    const code = text(body.consentCode, 12)
    if (!code) fail(400, 'Enter the code we emailed to the customer to confirm they agree.', 'consent_code_required')
    const otpError = await checkOtp({ email: applicant.email, code, purpose: 'consent', req })
    if (otpError) fail(otpError.status, otpError.message.replace('The code entered', 'The customer’s code'), 'invalid_consent_code')
  }
  // Every submission records where it was made (the notice says so; the browser asks).
  const point = body.location
  const pointValid =
    point && Number.isFinite(Number(point.latitude)) && Math.abs(Number(point.latitude)) <= 90 && Number.isFinite(Number(point.longitude)) && Math.abs(Number(point.longitude)) <= 180
  if (!pointValid) fail(400, 'We need your location to submit. Allow location for this site, then submit again.', 'location_required')

  // Attribution: staff entering it themselves, else a referral code from the link they followed.
  // A draft an agent started stays theirs when the customer finishes it on their own.
  let attribution = await attributionFor(null)
  let attributedTo = null
  const draftStarter = draft?.attribution?.startedByStaff ? await activeUser(draft.attribution.sourcedBy) : null
  if (staff) attributedTo = staff
  else if (draftStarter) attributedTo = draftStarter
  else if (body.referralCode) attributedTo = await resolveReferral(body.referralCode)
  if (attributedTo) attribution = await attributionFor(attributedTo, attributedTo.referralCode)
  // The branch: the person it is credited to's, else the one the customer picked on the
  // form (an active branch, checked whether or not it is used), else none yet.
  const pickedBranch = String(body.branchId ?? '').trim()
  if (pickedBranch && !(await listBranches({ activeOnly: true })).some((branch) => branch.id === pickedBranch)) {
    fail(400, 'Choose one of our branches, or leave it blank.', 'invalid_branch')
  }
  const branchId = attributedTo?.branchId || pickedBranch || null

  const id = crypto.randomUUID()
  const documentRows = []
  for (const [slot, ref] of Object.entries(slotRefs)) {
    const described = describeSlot(product, slot)
    const copied = await copyBlob(ref, `applications/${id}/${slot}-${ref.filename}`)
    const kept = await kv.get(`aiAnalysis:${draftEmail}:${slot}`)
    documentRows.push({
      applicationId: id,
      slot,
      docType: described.docType,
      label: described.label,
      pathname: copied.pathname,
      url: copied.url,
      filename: ref.filename,
      contentType: ref.contentType || null,
      size: ref.size || null,
      source: staff ? 'staff' : 'applicant',
      uploadedBy: staff?.id ?? null,
      // Only the server's own analysis of this exact file (same name and size) is kept.
      aiAnalysis: kept && kept.filename === ref.filename && kept.size === ref.size ? kept.analysis : null,
    })
  }

  const [customer] = await db
    .select({ id: users.id })
    .from(users)
    .where(and(eq(users.email, applicant.email), eq(users.role, 'customer')))
    .limit(1)

  const lmsConfigured = Boolean(await getLms())
  // New applications follow the published workflow, from its start (a start state for
  // other products is passed through).
  const flow = await getPublishedWorkflow()
  const startState = resolveState(flow.definition, flow.definition.start, loanType)
  // The terms and privacy notice versions in force right now are what the applicant saw.
  const dataProcessingVersion = await currentConsentVersion()
  const crbConsent = await getSetting('crb')
  const preApproval = await initialPreApproval(product)
  // This ID with other contact details before, or these contact details with another ID (identityFlags.js).
  const flags = await identityFlags(db, { loanType, data, email: applicant.email, phone: applicant.phone })
  // The customer's record from the institution's platform, if they were looked up (kyc/lookups.js).
  const kycEntry = await draftLookup(draft?.id)
  const kyc = applicationKyc(kycEntry, readPath(data, kycEntry?.idField))
  const application = await db.transaction(async (tx) => {
    const reference = await nextReference(tx)
    const [row] = await tx
      .insert(applications)
      .values({
        id,
        reference,
        submissionKey,
        loanType,
        productId: product.id,
        customerId: customer?.id ?? null,
        applicantEmail: applicant.email,
        applicantName: applicant.name,
        applicantPhone: applicant.phone,
        companyName: applicant.companyName,
        amount,
        tenure,
        totalRepayable: price.total,
        monthlyInstalment: price.monthly,
        data,
        ...attribution,
        branchId,
        status: flow.analysis.categories[startState.id],
        state: startState.id,
        workflowVersion: flow.version,
        stateEnteredAt: new Date(),
        lmsSyncStatus: lmsConfigured ? 'waiting' : 'not_configured',
        // A pre-approved product's case is held for its partner from the start (src/config/partners.js).
        ...(preApproval ? { preApproval } : {}),
        contactVerification,
        identityFlags: flags,
        kyc,
      })
      .returning()
    if (documentRows.length) await tx.insert(applicationDocuments).values(documentRows)
    const method = !staff ? 'applicant_checkbox' : codeRequired ? 'customer_code' : 'agent_confirmed'
    const consentRows = [
      { type: 'data_processing', granted: true },
      // Agreed on the first step: staff could see the draft and contact them about it.
      ...(draft?.contactConsent ? [{ type: 'draft_contact', granted: true }] : []),
      { type: 'location', granted: true },
      // With a bureau connected: the applicant's choice, or (Settings → Credit bureau, consent
      // not asked) the notice they were shown that the check is part of the application.
      // Never for a passport holder: the bureau only checks NRC holders.
      // A pre-approved product: told their details and documents go to the partner to confirm employment.
      ...(preApproval ? [{ type: 'partner_notice', granted: true }] : []),
      ...(getCrb() && crbApplies(loanType, data) ? [crbConsent.askConsent ? { type: 'crb', granted: Boolean(wanted.crb) } : { type: 'crb_notice', granted: true }] : []),
    ].map((consent) => ({
      ...consent,
      applicationId: id,
      noticeVersion: consent.type === 'data_processing' ? dataProcessingVersion : consent.type === 'draft_contact' ? draft.contactConsent.version : CONSENT_NOTICES[consent.type].version,
      method,
      capturedBy: staff?.id ?? null,
      ip: clientIp(req),
    }))
    await tx.insert(consents).values(consentRows)
    if (pointValid) {
      await tx.insert(locations).values({
        applicationId: id,
        // With an agent, the device is theirs: it records where the agent met the customer.
        source: staff ? 'field_visit' : 'applicant',
        latitude: Number(Number(point.latitude).toFixed(6)),
        longitude: Number(Number(point.longitude).toFixed(6)),
        accuracyMeters: Number.isFinite(Number(point.accuracy)) ? Math.round(Number(point.accuracy)) : null,
        note: staff ? 'Captured by the agent when submitting' : null,
        capturedBy: staff?.id ?? null,
        capturedByName: staff?.name ?? null,
      })
      // The coordinates on the case timeline too, for staff (with how precise the device said they were).
      const accuracy = Number.isFinite(Number(point.accuracy)) ? `, accurate to about ${Math.round(Number(point.accuracy))} m` : ''
      await addEvent(tx, {
        applicationId: id,
        actor: staff,
        type: 'location',
        message: `GPS location recorded at submission${staff ? ' by the agent’s device' : ''}: ${Number(point.latitude).toFixed(6)}, ${Number(point.longitude).toFixed(6)}${accuracy}`,
        detail: { latitude: Number(point.latitude), longitude: Number(point.longitude), accuracy: Number(point.accuracy) || null },
      })
    }
    if (flags.length) {
      await addEvent(tx, { applicationId: id, actor: null, type: 'note', message: `ID and contact check: ${describeFlags(flags)}. Make sure the applicant is who they say they are.` })
    }
    await addEvent(tx, {
      applicationId: id,
      actor: staff,
      type: 'status',
      toStatus: 'submitted',
      message: staff ? `Submitted by ${staff.name} on the customer’s behalf` : 'Application submitted',
      visibleToCustomer: true,
    })
    return row
  })

  if (staff) await consumeOtp('consent', applicant.email)
  await forgetDraftLookup(draft?.id)
  await deleteDraft(draftEmail, draft, token)
  await recordAudit({ req, actor: staff, action: 'application.submitted', entityType: 'application', entityId: application.id, detail: { reference: application.reference, channel: attribution.channel } })

  const origin = appOrigin(req)
  // The applicant never sees the ZRA check: it runs here, after they are done.
  afterResponse('ZRA taxpayer check', () => verifyApplicationWithZra(application.id))
  afterResponse('prescreen and LMS hand-off', async () => {
    await runPrescreen(application.id)
    // Pre-screening's credit check, when it is allowed (Settings → Credit bureau).
    await autoPullCreditReport(application)
    // A pre-approved product's case goes to the partner to confirm employment (src/config/partners.js).
    await enterPreApproval(application.id, { origin })
    const who = application.companyName || application.applicantName
    await notifyUsers(await creditStaffIds({ branchId: application.branchId }), { type: 'new_application', title: `New application ${application.reference}`, body: `${who}, K${application.amount.toLocaleString()}`, applicationId: application.id }, { origin })
    if (application.assignedRm && application.assignedRm !== application.sourcedBy) {
      await notifyUsers([application.assignedRm], { type: 'team_application', title: `${staff?.name || 'Your agent'} brought in ${application.reference}`, body: who, applicationId: application.id }, { origin })
    }
    if (startState.handToLms && (await queueLmsSync(application))) await syncApplicationToLms(application.id)
  })
  if (stateDocuments(startState, flow.definition).length) afterResponse('stage documents', () => issueStageDocuments(application.id, { origin, actor: staff, req }))

  return { id: application.id, reference: application.reference }
}

// ---------------------------------------------------------------------------
// Staff views
// ---------------------------------------------------------------------------

const PAGE_SIZE = 25
const SORTS = {
  newest: desc(applications.submittedAt),
  oldest: asc(applications.submittedAt),
  amount: desc(applications.amount),
  updated: desc(applications.updatedAt),
}

/** The list's where-clauses: `scope` is scopeFor(viewer), worked out once per request. */
const listFilters = async (viewer, query, scope) => {
  const filters = [scope]
  const status = query.get('status')
  if (status === 'open') filters.push(inArray(applications.status, OPEN_STATUSES))
  else if (status && APPLICATION_STATUSES[status]) filters.push(eq(applications.status, status))
  const loanType = query.get('loanType')
  if (loanType === 'personal' || loanType === 'business') filters.push(eq(applications.loanType, loanType))
  // One product; a built-in one also matches applications from before products (no product id, its form).
  const product = text(query.get('product'), 40)
  if (product) filters.push(BUILT_IN_PRODUCT_IDS.includes(product) ? or(eq(applications.productId, product), and(isNull(applications.productId), eq(applications.loanType, product))) : eq(applications.productId, product))
  const channel = query.get('channel')
  // "self", or the role of whoever brought it in.
  if (channel && /^[a-z0-9_]{2,40}$/.test(channel)) filters.push(eq(applications.channel, channel))
  const assigned = query.get('assigned')
  if (assigned === 'me') filters.push(eq(applications.assignedOfficer, viewer.id))
  else if (assigned === 'unassigned') filters.push(isNull(applications.assignedOfficer))
  // The viewer's role queue: open cases in the workflow states they work on (workflow.js).
  else if (assigned === 'queue') filters.push(await queueCondition(viewer))
  const state = query.get('state')
  if (state && /^[a-z0-9_]{1,60}$/.test(state)) filters.push(eq(applications.state, state))
  const lms = query.get('lms')
  if (lms) filters.push(eq(applications.lmsSyncStatus, lms))
  const sourcedBy = query.get('sourcedBy')
  if (sourcedBy && /^[0-9a-f-]{36}$/i.test(sourcedBy)) filters.push(eq(applications.sourcedBy, sourcedBy))
  // One branch ("none": not yet picked up), for those who see every branch. Staff with a
  // branch keep their own (scopeFor), so for them it is ignored.
  const branch = query.get('branch')
  if (branch && (viewer.role === 'admin' || !viewer.branchId)) filters.push(branch === 'none' ? isNull(applications.branchId) : eq(applications.branchId, branch))
  const search = text(query.get('q'), 100)
  if (search) {
    const pattern = `%${search.replace(/[%_\\]/g, '\\$&')}%`
    filters.push(
      or(
        ilike(applications.reference, pattern),
        ilike(applications.applicantName, pattern),
        ilike(applications.applicantEmail, pattern),
        ilike(applications.companyName, pattern)
      )
    )
  }
  return filters.filter(Boolean)
}

const listApplications = async (req, res, { query }) => {
  const viewer = await requireUser(req, { staff: true })
  const db = await getDb()
  const page = Math.max(1, Number(query.get('page')) || 1)
  const pageSize = Math.min(200, Math.max(1, Number(query.get('pageSize')) || PAGE_SIZE))
  const scope = await scopeFor(viewer)
  const filters = await listFilters(viewer, query, scope)
  const where = filters.length ? and(...filters) : undefined

  // Tab counts ignore the status and stage filters so every tab shows its own total.
  const countQuery = new URLSearchParams(query)
  countQuery.delete('status')
  countQuery.delete('state')
  const countFilters = await listFilters(viewer, countQuery, scope)

  const countWhere = countFilters.length ? and(...countFilters) : undefined
  const [rows, [{ total }], statusCounts, stateCounts, { slaDays }] = await Promise.all([
    db
      .select({
        application: applications,
        sourcedByName: sourcer.name,
        assignedOfficerName: officer.name,
        outcome: prescreens.outcome,
      })
      .from(applications)
      .leftJoin(sourcer, eq(sourcer.id, applications.sourcedBy))
      .leftJoin(officer, eq(officer.id, applications.assignedOfficer))
      .leftJoin(prescreens, eq(prescreens.applicationId, applications.id))
      .where(where)
      .orderBy(SORTS[query.get('sort')] || SORTS.newest)
      .limit(pageSize)
      .offset((page - 1) * pageSize),
    db.select({ total: sql`count(*)::int` }).from(applications).where(where),
    db.select({ status: applications.status, count: sql`count(*)::int` }).from(applications).where(countWhere).groupBy(applications.status),
    db.select({ state: applications.state, count: sql`count(*)::int` }).from(applications).where(countWhere).groupBy(applications.state),
    getSetting('workflow'),
  ])

  const products = await getProducts()
  const branches = await listBranches()
  return {
    applications: rows.map(({ application, sourcedByName, assignedOfficerName, outcome }) => {
      const { data, submissionKey, ...rest } = application
      return { ...rest, productName: productFor(application, products).name, branchName: branchLabel(branches, application.branchId), sourcedByName, assignedOfficerName, prescreenOutcome: outcome ?? null }
    }),
    // Every product, switched off ones included, for the product filter.
    products: products.map(({ id, name, enabled, deleted }) => ({ id, name, enabled, deleted })),
    total,
    page,
    pageSize,
    statusCounts: Object.fromEntries(statusCounts.map((row) => [row.status, row.count])),
    // By workflow state, for the stage tabs.
    stateCounts: Object.fromEntries(stateCounts.filter((row) => row.state).map((row) => [row.state, row.count])),
    // Settings → Workflow's target days to a decision, for ageing badges.
    slaDays,
  }
}

/** Staff reads of personal data go in the audit log, at most once per person, case and half hour. */
const auditView = async (req, viewer, application) => {
  const key = `los:viewed:${viewer.id}:${application.id}`
  if (await kv.get(key)) return
  await kv.set(key, 1, { ex: 30 * 60 })
  await recordAudit({ req, actor: viewer, action: 'application.viewed', entityType: 'application', entityId: application.id, detail: { reference: application.reference } })
}

const publicDocument = ({ url, pathname, lmsFileUrl, ...document }) => ({ ...document, inLms: Boolean(lmsFileUrl) })

/**
 * A bureau report's accounts, addresses and profile are for credit staff. Agents and
 * RMs following the case see the headline only. Without a viewer, the headline too.
 * Earlier pulls keep their figures but not the full report, which can be large.
 */
const crbReportFor = (viewer) => (row, index) => {
  if (can(viewer, 'cases.work')) {
    if (index === 0 || !row.report?.reportData) return row
    const { reportData, ...headline } = row.report
    return { ...row, report: headline }
  }
  const { band, summary, sample, found, grade, testIdentity } = row.report || {}
  return { ...row, report: { band, summary, sample, found, grade, testIdentity: testIdentity ? { nrc: testIdentity.nrc } : undefined, restricted: true } }
}

/** Everything the case page shows. Exported for the workflow handlers, which return it after each change. */
export const loadCase = async (applicationId, viewer) => {
  const db = await getDb()
  const [[row], documents, events, [prescreen], appraisalRows, consentRows, points, crbRows] = await Promise.all([
    db
      .select({ application: applications, sourcedByName: sourcer.name, sourcedByRole: sourcer.role, assignedOfficerName: officer.name, assignedRmName: rmUser.name })
      .from(applications)
      .leftJoin(sourcer, eq(sourcer.id, applications.sourcedBy))
      .leftJoin(officer, eq(officer.id, applications.assignedOfficer))
      .leftJoin(rmUser, eq(rmUser.id, applications.assignedRm))
      .where(eq(applications.id, applicationId)),
    db.select().from(applicationDocuments).where(eq(applicationDocuments.applicationId, applicationId)).orderBy(asc(applicationDocuments.createdAt)),
    db.select().from(applicationEvents).where(eq(applicationEvents.applicationId, applicationId)).orderBy(desc(applicationEvents.id)),
    db.select().from(prescreens).where(eq(prescreens.applicationId, applicationId)).limit(1),
    db.select().from(appraisals).where(eq(appraisals.applicationId, applicationId)).orderBy(desc(appraisals.createdAt)),
    db.select().from(consents).where(eq(consents.applicationId, applicationId)),
    db.select().from(locations).where(eq(locations.applicationId, applicationId)).orderBy(asc(locations.capturedAt)),
    db.select().from(crbReports).where(eq(crbReports.applicationId, applicationId)).orderBy(desc(crbReports.createdAt)),
  ])
  const { submissionKey, ...application } = row.application
  // A document replaced by a newer copy stays on the case, marked with the one that replaced it.
  const replaced = supersededDocuments(documents)
  return {
    application: {
      ...application,
      sourcedByName: row.sourcedByName,
      sourcedByRole: row.sourcedByRole,
      assignedOfficerName: row.assignedOfficerName,
      assignedRmName: row.assignedRmName,
      // Retired branches keep their name (Settings → Branches).
      branchName: branchLabel(await listBranches(), application.branchId),
    },
    documents: documents.map((document) => ({ ...publicDocument(document), supersededBy: replaced[document.id] || null })),
    events,
    prescreen: prescreen || null,
    appraisals: appraisalRows,
    consents: consentRows,
    locations: points,
    crbReports: crbRows.map(crbReportFor(viewer)),
    lmsConfigured: Boolean(await getLms()),
    // Settings → AI: off, the case page shows no AI review, not even one made before.
    aiInsights: await aiInsightsEnabled(),
    offersRequireAcceptance: (await getSetting('offers')).requireAcceptance,
    stages: await getSetting('stages'),
    offersRequireSignature: (await getSetting('offers')).requireSignature,
    signatures: await signaturesOf(applicationId),
    // Documents sent to the applicant at workflow stages, with where each stands (stageDocuments.js).
    stageDocuments: await stageDocumentsOf(applicationId),
    // At the offer with the document that accepts it signed on these terms: staff can accept from it (earlyOffer.js).
    // With why not, when the signed one was for other terms (shown on the held Approve).
    earlyOffer: await earlyOfferCheck(applicationId).then((check) => (check ? { label: check.document.label, matches: check.matches, reason: check.reason } : null)),
    // Where the case is in its workflow and what this viewer can do next (workflow.js).
    workflow: viewer ? await workflowView(viewer, row.application, { recommendation: appraisalRows.find((appraisal) => appraisal.kind === 'recommendation') || null }) : null,
    crbProvider: getCrb()?.name || null,
    // The product it was made under, for its document list and collateral rules; and the collateral catalog, to name its pledges.
    product: await getApplicationProduct(row.application),
    collateralCatalog: await getCollateralCatalog(),
  }
}

const getApplication = async (req, res, { params }) => {
  const viewer = await requireUser(req, { staff: true })
  const application = await findVisibleApplication(viewer, params.id)
  await auditView(req, viewer, application)
  // Approvals from before offer documents existed, or whose generation failed, get them now.
  if (APPROVED_STATUSES.includes(application.status)) await ensureOfferDocuments(application.id)
  return loadCase(application.id, viewer)
}

/**
 * Moves a case to another branch, or takes its branch off (`branchId: null`): administrators
 * only. PUT { branchId }. Logged on the timeline and in the audit log; returns the case.
 */
const moveBranch = async (req, res, { params }) => {
  const viewer = await requireUser(req, { staff: true })
  if (viewer.role !== 'admin') fail(403, 'Only an administrator can move a case to another branch.', 'forbidden')
  const application = await findVisibleApplication(viewer, params.id)
  const raw = req.body?.branchId
  const to = raw == null || raw === '' ? null : String(raw).trim()
  const branches = await listBranches()
  if (to && !branches.some((branch) => branch.id === to && branch.active !== false)) fail(400, 'Choose one of the active branches.', 'invalid_branch')
  // The row this request read: the update below only lands on that same version, so `from` is what it replaces.
  const from = application.branchId ?? null
  const unassigned = []
  if (to !== from) {
    const db = await getDb()
    // Whoever the case is with must still be able to open it at its new branch; anyone who can't is taken off it.
    const ids = [...new Set([application.assignedOfficer, application.stateAssignee, application.assignedRm].filter(Boolean))]
    const people = ids.length ? await db.select({ id: users.id, name: users.name, role: users.role, branchId: users.branchId }).from(users).where(inArray(users.id, ids)) : []
    const blind = new Set(people.filter((person) => !seesBranch(person, to)).map((person) => person.id))
    const cleared = {}
    for (const field of ['assignedOfficer', 'stateAssignee', 'assignedRm']) if (blind.has(application[field])) cleared[field] = null
    for (const person of people) if (blind.has(person.id)) unassigned.push(person.name)
    const moved = to ? `Moved to ${branchLabel(branches, to)} by ${viewer.name}` : `Branch removed by ${viewer.name}`
    await db.transaction(async (tx) => {
      const [updated] = await tx
        .update(applications)
        .set({ branchId: to, ...cleared, version: sql`${applications.version} + 1`, updatedAt: new Date() })
        .where(and(eq(applications.id, application.id), eq(applications.version, application.version)))
        .returning({ id: applications.id })
      if (!updated) fail(409, 'Someone else has updated this case. Refresh and try again.', 'stale')
      await addEvent(tx, {
        applicationId: application.id,
        actor: viewer,
        type: 'branch',
        message: unassigned.length ? `${moved}. Unassigned ${unassigned.join(' and ')}, who can’t see that branch’s cases` : moved,
        detail: { from, to, ...(unassigned.length ? { unassigned: [...blind] } : {}) },
      })
    })
    await recordAudit({ req, actor: viewer, action: 'application.branch', entityType: 'application', entityId: application.id, detail: { from, to, ...(unassigned.length ? { unassigned: [...blind] } : {}) } })
  }
  return { ...(await loadCase(application.id, viewer)), unassigned }
}

// Only these open inline; anything else downloads, so an uploaded HTML or SVG file can
// never run script on our origin.
const INLINE_TYPES = new Set(['application/pdf', 'image/jpeg', 'image/png', 'image/webp', 'image/gif'])

export const sendFile = (res, { data, contentType, filename }) => {
  const type = (contentType || '').split(';')[0].trim().toLowerCase()
  const inline = INLINE_TYPES.has(type)
  const safeName = String(filename || 'document').replace(/["\\\r\n]/g, '')
  res.setHeader('Content-Type', inline ? type : 'application/octet-stream')
  res.setHeader('Content-Disposition', `${inline ? 'inline' : 'attachment'}; filename="${safeName}"`)
  res.setHeader('Content-Length', data.length)
  res.setHeader('Cache-Control', 'private, no-store')
  res.statusCode = 200
  res.end(data)
}

/** Streams one document to a viewer allowed the application. Staff and the customer alike. */
const getDocument = async (req, res, { params }) => {
  const viewer = await requireUser(req)
  const application = await findVisibleApplication(viewer, params.id)
  const db = await getDb()
  const [document] = await db
    .select()
    .from(applicationDocuments)
    .where(and(eq(applicationDocuments.id, params.documentId), eq(applicationDocuments.applicationId, application.id)))
    .limit(1)
  if (!document) fail(404, 'Document not found.', 'not_found')
  // Customers get what their own page lists (myApplication), not every file on the case.
  if (
    !isStaffRole(viewer.role) &&
    document.source === 'system' &&
    !(await customerOfferDocuments(application)).some((offer) => offer.id === document.id) &&
    !(await customerMaySee(application, document))
  ) {
    fail(404, 'Document not found.', 'not_found')
  }
  const stored = await readBlob(document)
  if (!stored) fail(410, 'This file is no longer in storage.', 'gone')
  if (isStaffRole(viewer.role)) {
    await recordAudit({ req, actor: viewer, action: 'application.document_viewed', entityType: 'application', entityId: application.id, detail: { document: document.label } })
  } else if (document.source === 'system' && document.meta?.stage && !document.meta.viewedAt) {
    // The first time the applicant opens a document sent to them, staff see it was viewed.
    const found = await findStageDocument(application.id, document.id)
    if (found) await updateDocumentMeta(found.row, { viewedAt: new Date().toISOString() })
  }
  sendFile(res, { data: stored.data, contentType: document.contentType || stored.contentType, filename: document.filename })
}

// ---------------------------------------------------------------------------
// LMS actions (loan officer / admin)
// ---------------------------------------------------------------------------

/** Send now: from waiting (not yet due), pending, or a clear failure. An operations task, at any stage the case is visible (no read-only check). */
const sendToLms = async (req, res, { params }) => {
  const viewer = await requireUser(req, { permission: 'cases.disburse' })
  const application = await findVisibleApplication(viewer, params.id)
  if (!(await getLms())) fail(400, 'No LMS is connected to this workspace.', 'lms_not_configured')
  const open = openConditions(application)
  if (open.length) fail(409, `Tick off the offer’s conditions first: ${open.map((condition) => condition.text).join('; ')}.`, 'conditions_open')
  if (!['waiting', 'pending', 'failed'].includes(application.lmsSyncStatus)) {
    fail(409, application.lmsSyncStatus === 'uncertain' ? 'Check the LMS and reconcile this case first.' : 'This case is already in the LMS or on its way.', 'lms_state')
  }
  const db = await getDb()
  await db.update(applications).set({ lmsSyncStatus: 'pending' }).where(eq(applications.id, application.id))
  await recordAudit({ req, actor: viewer, action: 'application.lms_send', entityType: 'application', entityId: application.id })
  await syncApplicationToLms(application.id, { actor: viewer })
  return loadCase(application.id, viewer)
}

/**
 * Settles an `uncertain` hand-off after someone has checked the LMS (on booked or paid-out cases too, so no read-only check):
 *   { found: true, reference }   it is there — record its reference
 *   { found: false }             it is not — allow sending again
 */
const reconcileLms = async (req, res, { params }) => {
  const viewer = await requireUser(req, { permission: 'cases.disburse' })
  const application = await findVisibleApplication(viewer, params.id)
  if (application.lmsSyncStatus !== 'uncertain') fail(409, 'Only an unconfirmed hand-off needs reconciling.', 'lms_state')
  const db = await getDb()
  const found = Boolean(req.body?.found)
  const reference = text(req.body?.reference, 100)
  if (found && !reference) fail(400, 'Enter the loan reference from the LMS.', 'invalid_input')
  await db
    .update(applications)
    .set(found ? { lmsSyncStatus: 'synced', lmsReference: reference, lmsSyncedAt: new Date(), lmsError: null } : { lmsSyncStatus: 'failed', lmsError: 'Confirmed not in the LMS; ready to send again.' })
    .where(eq(applications.id, application.id))
  await addEvent(db, {
    applicationId: application.id,
    actor: viewer,
    type: 'lms',
    message: found ? `Confirmed in the LMS as ${reference}` : 'Confirmed not in the LMS',
  })
  await recordAudit({ req, actor: viewer, action: 'application.lms_reconciled', entityType: 'application', entityId: application.id, detail: { found, reference: reference || null } })
  return loadCase(application.id, viewer)
}

// ---------------------------------------------------------------------------
// Customer views
// ---------------------------------------------------------------------------

const customerSummary = (application, products) => {
  const status = APPLICATION_STATUSES[application.status] || {}
  const terms = application.terms ? { frequency: application.terms.frequency, summary: summarizeTerms(application.terms) } : null
  return {
    id: application.id,
    reference: application.reference,
    loanType: application.loanType,
    productName: productFor(application, products).name,
    amount: application.amount,
    tenure: application.tenure,
    totalRepayable: application.totalRepayable,
    monthlyInstalment: application.monthlyInstalment,
    // The instalment is per the terms' period once an approval has set it from them (monthly before, and without terms).
    repaymentFrequency: (application.approvedAmount != null && terms?.frequency) || 'monthly',
    status: application.status,
    statusLabel: status.customer,
    statusDetail: application.status === 'approved' && application.offerExpiresAt ? 'Review and accept your offer to go ahead.' : status.customerDetail,
    submittedAt: application.submittedAt,
    decidedAt: application.decidedAt,
    infoRequest: application.status === 'info_requested' ? application.infoRequest : null,
    // The offer, while one is waiting for them.
    offer:
      application.status === 'approved' && application.offerExpiresAt
        ? {
            amount: application.approvedAmount ?? application.amount,
            tenure: application.approvedTenure ?? application.tenure,
            monthlyInstalment: application.monthlyInstalment,
            totalRepayable: application.totalRepayable,
            expiresAt: application.offerExpiresAt,
            // From the appraised terms: how often the instalment falls due, and what is paid out after charges.
            ...(terms ? { frequency: terms.frequency, totalCharges: terms.summary.totalCharges, netDisbursed: terms.summary.netDisbursed } : {}),
          }
        : null,
    canWithdraw: WITHDRAWABLE_STATUSES.includes(application.status),
  }
}

/** Applications the LMS holds for this email that did not come through this portal (read-only). */
const legacyLmsApplications = async (email, knownReferences) => {
  const lms = await getLms()
  if (!lms) return []
  try {
    const rows = await lms.listByEmail(email)
    return rows
      .filter((row) => !knownReferences.has(row.name))
      .map((row) => ({
        reference: row.name,
        loanType: String(row.application_type || '').toLowerCase().includes('business') ? 'business' : 'personal',
        amount: Number(row.amount) || null,
        tenure: Number(row.tenure) || null,
        status: row.loan_application_status || row.status || 'Submitted',
        submittedAt: row.application_date || row.creation || null,
      }))
  } catch (error) {
    console.warn(`[lms] could not list legacy applications: ${error?.message}`)
    return []
  }
}

const myApplications = async (req) => {
  const viewer = await requireUser(req, { roles: ['customer'] })
  const db = await getDb()
  const rows = await db.select().from(applications).where(await scopeFor(viewer)).orderBy(desc(applications.submittedAt))
  const known = new Set(rows.map((row) => row.lmsReference).filter(Boolean))
  const products = await getProducts()
  return { applications: rows.map((row) => customerSummary(row, products)), earlier: await legacyLmsApplications(viewer.email, known) }
}

/**
 * The offer letter and agreement the customer sees: offer letter first, then the
 * agreement, each the signed copy once there is one. Made now if the approval didn't
 * manage to. Other system files (earlier versions) stay staff-only.
 */
const customerOfferDocuments = async (application) => {
  const offerDocs = APPROVED_STATUSES.includes(application.status) ? await ensureOfferDocuments(application.id) : {}
  return TEMPLATE_KIND_KEYS.filter((kind) => offerDocs[kind]).map((kind) => [kind, offerDocs[kind]]).flatMap(([kind, versions]) =>
    [versions.signed, versions.unsigned].filter(Boolean).slice(0, 1).map((row) => ({ id: row.id, kind, label: row.label, signed: Boolean(row.meta.signed) }))
  )
}

const myApplication = async (req, res, { params }) => {
  const viewer = await requireUser(req, { roles: ['customer'] })
  const application = await findVisibleApplication(viewer, params.id)
  const db = await getDb()
  const [events, documents] = await Promise.all([
    db
      .select({ id: applicationEvents.id, at: applicationEvents.at, type: applicationEvents.type, toStatus: applicationEvents.toStatus, message: applicationEvents.message, detail: applicationEvents.detail })
      .from(applicationEvents)
      .where(and(eq(applicationEvents.applicationId, application.id), eq(applicationEvents.visibleToCustomer, true)))
      .orderBy(desc(applicationEvents.id))
      // Staff wording (e.g. a decline rationale) is replaced by its customer copy where one exists.
      .then((rows) => rows.map(({ detail, ...event }) => ({ ...event, message: detail?.customerMessage || event.message }))),
    db
      .select({ id: applicationDocuments.id, label: applicationDocuments.label, filename: applicationDocuments.filename, createdAt: applicationDocuments.createdAt, source: applicationDocuments.source, meta: applicationDocuments.meta })
      .from(applicationDocuments)
      .where(eq(applicationDocuments.applicationId, application.id))
      .orderBy(asc(applicationDocuments.createdAt)),
  ])
  const offerDocuments = await customerOfferDocuments(application)
  // Conditions the approver attached to the offer, shown with it.
  const [decision] = await db
    .select({ conditions: appraisals.conditions })
    .from(appraisals)
    .where(and(eq(appraisals.applicationId, application.id), eq(appraisals.verdict, 'approve')))
    .orderBy(desc(appraisals.createdAt))
    .limit(1)
  const summary = customerSummary(application, await getProducts())
  if (summary.offer) {
    summary.offer.conditions = decision?.conditions || null
    summary.offer.requireSignature = (await getSetting('offers')).requireSignature
    // An offer stage that doesn't send the offer letter is approved by staff: nothing to accept here.
    const { flow, state } = await caseWorkflow(application)
    // Likewise where their own signed offer document stands for the offer letter (earlyOffer.js).
    summary.offer.byStaff = state?.type === 'offer' && (!stateDocuments(state, flow.definition).some((entry) => isOfferDocument(entry.kind)) || Boolean((await earlyOfferCheck(application.id))?.matches))
  }
  // Documents sent to sign or keep; the offer letter and agreement are in `offerDocuments`.
  const stageDocuments = (await stageDocumentsOf(application.id))
    .filter((document) => !document.offer)
    .map(({ id, kind, label, stageLabel, required, requiresSignature, status, done, sentAt, signedDocumentId, uploadedAt, receivedAt }) => ({ id, kind, label, stageLabel, required, requiresSignature, status, done, sentAt, signedDocumentId, uploadedAt, receivedAt }))
  return { application: summary, events, documents: documents.filter((document) => document.source !== 'system').map(({ meta, ...document }) => document), offerDocuments, stageDocuments }
}

// ---------------------------------------------------------------------------
// Prefill and draft files (public / draft-token)
// ---------------------------------------------------------------------------

const EMPTY_LOAN = { amount: 4000, tenure: 6 }

/**
 * Their last loan, to fill the new form from: the most recent application of this type
 * from this portal (by the email or phone they confirmed with a code as they started), else
 * the LMS (by email). Only with the caller's own draft token, once the draft is confirmed
 * (api/_lib/verification.js), and only where the workspace offers it (Settings → Credit
 * workflow → Applicant experience). Files are never included and must be attached again.
 */
const prefill = async (req, res, { query }) => {
  const loanType = query.get('type')
  if (!['personal', 'business'].includes(loanType)) fail(400, 'Choose a loan type.', 'invalid_input')
  const email = await draftEmailFor(bearer(req))
  if (!email) fail(401, 'Confirm it’s you first.', 'invalid_token')
  if ((await getSetting('customerOptions')).prefillFromLastLoan === false) return { formState: null }
  const draft = await kv.get(`draft:${email}`)
  const verified = draft?.verified
  // Only what the code proved: their email, or their phone.
  if (!verified) return { formState: null }
  const db = await getDb()
  const sameContact =
    verified.channel === 'email'
      ? eq(applications.applicantEmail, verified.value)
      : sql`right(regexp_replace(coalesce(${applications.applicantPhone}, ''), '[^0-9]', '', 'g'), 9) = ${String(verified.value).replace(/\D/g, '').slice(-9)}`
  const [latest] = await db
    .select({ data: applications.data, reference: applications.reference, submittedAt: applications.submittedAt })
    .from(applications)
    .where(and(sameContact, eq(applications.loanType, loanType)))
    .orderBy(desc(applications.submittedAt))
    .limit(1)

  if (latest) {
    const blank = mapApplicationToFormState({}, loanType)
    const data = stripAttachments(latest.data)
    return {
      formState: {
        loanData: EMPTY_LOAN,
        personalData: loanType === 'personal' ? data : blank.personalData,
        businessData: loanType === 'business' ? data : blank.businessData,
      },
      from: { reference: latest.reference, submittedAt: latest.submittedAt },
    }
  }

  const lms = verified.channel === 'email' ? await getLms() : null
  if (!lms) return { formState: null }
  try {
    const found = selectLatestApplication(await lms.listByEmail(verified.value), loanType)
    return { formState: found ? mapApplicationToFormState(found, loanType) : null, from: found ? { reference: null, submittedAt: null } : null }
  } catch (error) {
    console.warn(`[prefill] LMS lookup failed: ${error?.message}`)
    return { formState: null }
  }
}

/** A file from the caller's own draft, for resuming on another device (works with a private store). */
const draftFile = async (req, res, { query }) => {
  const email = await draftEmailFor(bearer(req))
  if (!email) fail(401, 'Missing or invalid draft token.', 'invalid_token')
  const draft = await kv.get(`draft:${email}`)
  const ref = draft?.documents?.[query.get('path')]
  if (!ref) fail(404, 'File not found in this draft.', 'not_found')
  const stored = await readBlob(ref)
  if (!stored) fail(410, 'This file is no longer in storage.', 'gone')
  sendFile(res, { data: stored.data, contentType: ref.contentType || stored.contentType, filename: ref.filename })
}

/**
 * "We'll match you": the products of a loan type the applicant qualifies for, from their
 * draft's documents (read with its draft token) and answers. POST { loanType, data, income?,
 * commitments? }. Without a token — an applicant who gave no email — only the answers and
 * the income they type count; a token that has expired is refused.
 */
const matchProducts = async (req) => {
  const token = bearer(req)
  const email = token ? await draftEmailFor(token) : null
  if (token && !email) fail(401, 'Your session has expired. Save your application again.', 'invalid_token')
  const body = req.body || {}
  const data = body.data && typeof body.data === 'object' ? body.data : {}
  const result = await matchDraft(email, text(body.loanType, 40), data, { income: body.income, commitments: body.commitments })
  if (!result) fail(404, 'That loan type isn’t offered.', 'not_found')
  return result
}

/** A pre-approved product names its partner, for the notice applicants are shown (src/config/consent.js). */
const withPartnerNames = async (products) => {
  const partners = await listPartners()
  return products.map((product) =>
    product.preApproval?.enabled ? { ...product, preApproval: { ...product.preApproval, partnerName: partners.find((partner) => partner.id === product.preApproval.partnerId)?.name || null } } : product
  )
}

/** Public: the products applicants can choose, with current pricing. */
// Public: what applicants can apply for, grouped by loan type, and the collateral they can pledge (active types and items).
const listProducts = async () => {
  await refreshCrb()
  return {
    products: await withPartnerNames((await getProducts()).filter((product) => product.enabled)),
    loanTypes: buildLoanTypes(await getSetting('loanTypes')),
    collateralCatalog: activeCatalog(await getCollateralCatalog()),
    // Whether the apply form asks for credit bureau consent, or only says the check is made.
    creditCheck: { bureau: Boolean(getCrb()), askConsent: Boolean((await getSetting('crb')).askConsent) },
    // Whether applicants confirm their email or phone with a code as they start, and whether by text.
    applicantVerification: { required: await verificationRequired(), sms: await smsAvailable() },
    // Which customer lookups the start screen offers (Settings → Customer records); null when off.
    kyc: await kycAvailability(),
    // The branches an applicant can choose from.
    branches: (await listBranches({ activeOnly: true })).map(({ id, name, town }) => ({ id, name, town })),
    // Whether an agent's customer confirms with an emailed code (Settings → Applicant experience).
    assistedConsentCode: (await getSetting('customerOptions')).assistedConsentCode !== false,
  }
}

export const applicationRoutes = [
  ['GET', '/products', listProducts],
  ['POST', '/match', matchProducts],
  ['POST', '/applications', submitApplication],
  ['GET', '/applications', listApplications],
  ['GET', '/applications/:id', getApplication],
  ['PUT', '/applications/:id/branch', moveBranch],
  ['GET', '/applications/:id/documents/:documentId', getDocument],
  ['POST', '/applications/:id/lms/send', sendToLms],
  ['POST', '/applications/:id/lms/reconcile', reconcileLms],
  ['GET', '/me/applications', myApplications],
  ['GET', '/me/applications/:id', myApplication],
  ['GET', '/prefill', prefill],
  ['GET', '/drafts/file', draftFile],
]
