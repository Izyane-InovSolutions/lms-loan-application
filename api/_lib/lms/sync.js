import { and, eq, inArray, lt } from 'drizzle-orm'
import { getDb, schema } from '../db/client.js'
import { readBlob } from '../blob.js'
import { addEvent } from '../applications.js'
import { systemTransition } from '../workflow.js'
import { getSetting } from '../settings.js'
import { getLms, getLmsConfig, LmsError } from './index.js'
import { creditStaffIds, notifyUsers } from '../notify.js'
import { buildPersonalPayload, buildBusinessPayload } from '../../../src/utils/loanPayloadMapper.js'
import { currentDocuments } from '../../../src/config/applications.js'
import { appraisedItems, describeCollateral, itemLabel, lendingValue, pledgeTerms, typeLabel } from '../../../src/config/collateral.js'
import { guarantorsOf } from '../../../src/config/guarantors.js'
import { chargeAmount, lusakaDate, scheduleFor, summarizeTerms } from '../../../src/config/loanTerms.js'
import { getCollateralCatalog } from '../products.js'

const { applications, applicationDocuments, prescreens } = schema

// Cron retries clear failures this many times; after that a person has to look.
export const MAX_AUTOMATIC_ATTEMPTS = 3

const DIRECTOR_SLOT = /^director\.(\d+)\.(nrc|passportPhoto)$/

/**
 * The structured loan terms for the LMS (nothing for a case without them). The schedule runs
 * from the payout once paid out, else from the effective date: scheduleBasis says which.
 */
const termsDetails = (application) => {
  const terms = application.terms
  if (!terms) return {}
  const summary = summarizeTerms(terms)
  return {
    approvedAmount: terms.amount,
    interestRatePercentPerYear: terms.annualRate,
    interestType: terms.interestType,
    calculationMethod: terms.calculation,
    repaymentFrequency: terms.frequency,
    effectiveDate: terms.effectiveDate,
    charges: (terms.charges || []).map((charge) => ({ name: charge.name, amount: chargeAmount(charge, terms.amount) })),
    netDisbursed: summary.netDisbursed,
    scheduleBasis: terms.paidOutOn ? 'payout_date' : 'effective_date',
    schedule: scheduleFor(terms, terms.paidOutOn || terms.effectiveDate).map((row) => ({ number: row.number, dueDate: row.due, instalment: row.instalment, principal: row.principal, interest: row.interest, balance: row.balance })),
  }
}

/** The Frappe payload for an application whose files are already uploaded (slot → file_url). */
export const buildPayload = (application, fileUrls) => {
  // The approved figures once there are any (the appraised terms set them); else what was asked for.
  const loanDetails = { amount: application.approvedAmount ?? application.amount, tenure: application.approvedTenure ?? application.tenure, totalAmount: application.totalRepayable }
  if (application.loanType === 'personal') {
    return { ...buildPersonalPayload(application.data, fileUrls, loanDetails), ...termsDetails(application) }
  }
  const uploaded = {}
  const directorUploaded = []
  Object.entries(fileUrls).forEach(([slot, url]) => {
    const director = DIRECTOR_SLOT.exec(slot)
    if (director) {
      const index = Number(director[1])
      directorUploaded[index] = { ...(directorUploaded[index] || {}), [director[2]]: url }
    } else {
      uploaded[slot] = url
    }
  })
  return { ...buildBusinessPayload(application.data, uploaded, directorUploaded, loanDetails), ...termsDetails(application) }
}

// Uploads the fixed mapping doesn't name: a product's own documents and collateral proofs.
const EXTRA_SLOT = /^(custom|collateral)\./

/**
 * What products added on top of the form: their own documents and collateral proofs go
 * in the form's document list under their own names, and itemised collateral fills
 * collateral_pledged (the business form's free text, on applications from before).
 */
const addProductExtras = (payload, application, documents, fileUrls, collateralCatalog, { sendSecurity = false } = {}) => {
  const list = application.loanType === 'personal' ? payload.documents : payload.business_documents
  for (const document of documents) {
    if (EXTRA_SLOT.test(document.slot) && fileUrls[document.slot]) list.push({ document_for: application.loanType === 'personal' ? 'Personal' : 'Applicant', document_name: document.label, file: fileUrls[document.slot] })
  }
  const collateral = describeCollateral(application.data, collateralCatalog)
  if (collateral) payload.collateral_pledged = collateral
  if (sendSecurity) Object.assign(payload, securityLists(application, collateralCatalog))
  return payload
}

/**
 * The loan's security as lists, for an LMS method made to accept them (Settings → LMS
 * connection, sendSecurity): each collateral item with its valuation, lending terms and
 * value, and each guarantor. Amounts in kwacha; dates as YYYY-MM-DD.
 */
export const securityLists = (application, collateralCatalog) => ({
  collateral_items: appraisedItems(application.data, application.valuations).map((item, index) => {
    const valuation = application.valuations?.[index] || {}
    const { haircut, ltv } = pledgeTerms(item, collateralCatalog)
    return {
      collateral_code: item.code || '',
      collateral_type: typeLabel(item.type, collateralCatalog),
      collateral_name: itemLabel(item, collateralCatalog),
      description: String(item.description || '').trim(),
      stated_value: Number(item.statedValue) || 0,
      market_value: Number(valuation.marketValue) || null,
      forced_sale_value: Number(valuation.forcedSaleValue) || null,
      valuer: valuation.valuer || '',
      valued_on: valuation.valuedOn || null,
      inspected_on: valuation.inspectedOn || null,
      haircut_percent: Math.round(haircut * 10000) / 100,
      loan_to_value_percent: Math.round(ltv * 10000) / 100,
      lending_value: lendingValue(item, collateralCatalog),
    }
  }),
  guarantors: guarantorsOf(application.data).map((person) => ({
    full_name: person.name,
    nrc: person.nrc,
    phone: person.phone,
    email: person.email || '',
    relationship: person.relationship,
    address: person.address,
  })),
})

/**
 * Hands one application to the LMS. Safe to call repeatedly:
 *   - documents already uploaded keep their Frappe URL and are not sent again;
 *   - an application already synced, or in flight, is left alone;
 *   - when the create call gets no reply the outcome is unknown, so the case is marked
 *     `uncertain` and never retried automatically — someone checks the LMS first,
 *     because repeating it could file the loan twice.
 *
 * Returns the new sync status. Never throws for LMS problems; they are recorded.
 */
export const syncApplicationToLms = async (applicationId, { actor = null } = {}) => {
  const lms = await getLms()
  const db = await getDb()
  if (!lms) {
    await db.update(applications).set({ lmsSyncStatus: 'not_configured' }).where(eq(applications.id, applicationId))
    return 'not_configured'
  }

  // Claim the case: only one sync runs at a time, and only from a state that allows it.
  const [claimed] = await db
    .update(applications)
    .set({ lmsSyncStatus: 'sending', lmsError: null, updatedAt: new Date() })
    .where(and(eq(applications.id, applicationId), inArray(applications.lmsSyncStatus, ['pending', 'failed', 'not_configured'])))
    .returning()
  if (!claimed) return null

  try {
    // Duplicate guard: on any resend, ask the LMS whether it already has this application
    // (it carries our reference). If it does, record that instead of filing it again.
    if (claimed.lmsAttempts > 0) {
      const existing = await lms.findByReference(claimed.applicantEmail, claimed.reference).catch(() => null)
      if (existing) {
        await db
          .update(applications)
          .set({ lmsSyncStatus: 'synced', lmsReference: existing.name || null, lmsSyncedAt: new Date(), lmsError: null, updatedAt: new Date() })
          .where(eq(applications.id, applicationId))
        await addEvent(db, { applicationId, actor, type: 'lms', message: `Already in the LMS as ${existing.name || 'an existing record'}; not sent again` })
        return 'synced'
      }
    }

    // The newest copy of each document: one sent after a request replaces the original.
    const documents = currentDocuments(await db.select().from(applicationDocuments).where(eq(applicationDocuments.applicationId, applicationId)))
    const fileUrls = {}
    for (const document of documents) {
      if (!document.lmsFileUrl) {
        const stored = await readBlob(document)
        if (!stored) throw new LmsError(`The stored copy of "${document.label}" is missing.`)
        const lmsFileUrl = await lms.uploadFile({ data: stored.data, filename: document.filename, contentType: document.contentType })
        await db.update(applicationDocuments).set({ lmsFileUrl }).where(eq(applicationDocuments.id, document.id))
        document.lmsFileUrl = lmsFileUrl
      }
      fileUrls[document.slot] = document.lmsFileUrl
    }

    const payload = addProductExtras(buildPayload(claimed, fileUrls), claimed, documents, fileUrls, await getCollateralCatalog(), { sendSecurity: Boolean((await getLmsConfig())?.sendSecurity) })
    if (lms.referenceField) payload[lms.referenceField] = claimed.reference
    const { sendPrescreen } = await getSetting('lms')
    if (sendPrescreen) {
      const [prescreen] = await db.select().from(prescreens).where(eq(prescreens.applicationId, applicationId)).limit(1)
      if (prescreen) payload.ai_prescreening = JSON.stringify({ outcome: prescreen.outcome, rules: prescreen.ruleResults, review: prescreen.aiReview })
    }

    const { reference } = await lms.createApplication(payload)
    await db
      .update(applications)
      .set({ lmsSyncStatus: 'synced', lmsReference: reference, lmsSyncedAt: new Date(), lmsAttempts: claimed.lmsAttempts + 1, updatedAt: new Date() })
      .where(eq(applications.id, applicationId))
    await addEvent(db, { applicationId, actor, type: 'lms', message: reference ? `Sent to the LMS as ${reference}` : 'Sent to the LMS' })
    return 'synced'
  } catch (error) {
    const uncertain = error instanceof LmsError && error.uncertain
    const status = uncertain ? 'uncertain' : 'failed'
    const message = String(error?.message || error).slice(0, 500)
    console.warn(`[lms] sync ${status} for ${applicationId}: ${message}`)
    await db
      .update(applications)
      .set({ lmsSyncStatus: status, lmsError: message, lmsAttempts: claimed.lmsAttempts + 1, updatedAt: new Date() })
      .where(eq(applications.id, applicationId))
    await notifyUsers(await creditStaffIds({ branchId: claimed.branchId }), {
      type: 'lms_problem',
      title: uncertain ? `${claimed.reference}: LMS receipt unconfirmed` : `${claimed.reference}: LMS hand-off failed`,
      body: uncertain ? 'Check the LMS before sending again.' : message,
      applicationId,
    }, { origin: process.env.APP_URL })
    await addEvent(db, {
      applicationId,
      actor,
      type: 'lms',
      message: uncertain
        ? 'The LMS did not confirm receipt. Check the LMS before sending again.'
        : `Sending to the LMS failed: ${message}`,
      detail: { status },
    })
    return status
  }
}

/**
 * Queues a case for the LMS. Called when a case enters a workflow state marked "hand to
 * the LMS" (src/config/workflow.js) — which state that is replaces the old submit /
 * approval setting. False when no LMS is connected.
 */
export const queueLmsSync = async (application) => {
  if (!(await getLms())) return false
  const db = await getDb()
  await db.update(applications).set({ lmsSyncStatus: 'pending' }).where(eq(applications.id, application.id))
  return true
}

/** Cron: pending cases, and clear failures under the attempt cap. */
export const retryDueSyncs = async () => {
  if (!(await getLms())) return { attempted: 0 }
  const db = await getDb()
  const due = await db
    .select({ id: applications.id })
    .from(applications)
    .where(
      inArray(applications.lmsSyncStatus, ['pending', 'failed'])
    )
    .limit(25)
  let attempted = 0
  for (const { id } of due) {
    const [row] = await db
      .select({ status: applications.lmsSyncStatus, attempts: applications.lmsAttempts })
      .from(applications)
      .where(eq(applications.id, id))
    if (row.status === 'failed' && row.attempts >= MAX_AUTOMATIC_ATTEMPTS) continue
    attempted += 1
    await syncApplicationToLms(id)
  }
  return { attempted }
}

/**
 * Cron: marks synced loans the LMS reports as paid out (status field and values set in
 * Settings → LMS connection) as disbursed here, so both systems agree.
 */
export const pullDisbursements = async () => {
  const lms = await getLms()
  if (!lms) return { checked: 0, disbursed: 0 }
  const db = await getDb()
  const candidates = await db
    .select()
    .from(applications)
    .where(and(eq(applications.lmsSyncStatus, 'synced'), inArray(applications.status, ['approved', 'accepted'])))
    .limit(50)
  let disbursed = 0
  for (const application of candidates) {
    const status = await lms.statusOf(application.applicantEmail, application.lmsReference, application.reference).catch(() => null)
    if (!status?.disbursed) continue
    // Straight to the paid-out end, whatever steps were left: the money has gone.
    // As a payout made here: the schedule runs from the payout day once the money is out.
    const changes = application.terms ? { terms: { ...application.terms, paidOutOn: lusakaDate() } } : {}
    const moved = await systemTransition(db, application, 'paid_out', { changes, event: { type: 'status', message: `Paid out, as reported by the LMS (${status.status})`, visibleToCustomer: true } })
    if (moved) disbursed += 1
  }
  return { checked: candidates.length, disbursed }
}

// Kept for the reconcile handler: a stuck 'sending' (the instance died mid-sync) becomes uncertain.
export const releaseStaleSends = async () => {
  const db = await getDb()
  await db
    .update(applications)
    .set({ lmsSyncStatus: 'uncertain', lmsError: 'The sync was interrupted. Check the LMS before sending again.' })
    .where(and(eq(applications.lmsSyncStatus, 'sending'), lt(applications.updatedAt, new Date(Date.now() - 15 * 60 * 1000))))
}
