import { eq } from 'drizzle-orm'
import { getDb, schema } from './db/client.js'
import { addEvent } from './applications.js'
import { caseWorkflow, systemTransition } from './workflow.js'
import { stageDocumentsOf, updateDocumentMeta } from './stageDocuments.js'
import { listDocumentKinds } from './templates.js'
import { offerTermsOf } from './offerDocuments.js'
import { isOfferDocument } from '../../src/config/workflow.js'

const { applications, applicationDocuments, consents } = schema

/*
 * The lender's own offer document. A document marked "This is our offer letter" (Settings
 * → Documents) can go out before approval, at Pre-screening say. Once it is done (signed
 * online, or a signed copy marked received) and the case waits at the offer state on the
 * terms that document showed, the Offer letter isn't sent (stageDocuments.js) and whoever
 * holds the case approves it from that document (POST /applications/:id/offer/accept-signed):
 * always by hand, never on its own. When the terms changed, the offer goes ahead as usual.
 */

const kwacha = (value) => `K${Number(value).toLocaleString('en-US', { maximumFractionDigits: 2 })}`
const months = (value) => `${value} ${Number(value) === 1 ? 'month' : 'months'}`
const describeTerms = (terms) => `${kwacha(terms.amount)} over ${months(terms.tenure)} (${kwacha(terms.total)} to repay)`
// The amount and tenure the customer signed for (the total follows the loan terms, which may price it again at approval).
const sameTerms = (a, b) => a && b && a.amount === b.amount && a.tenure === b.tenure

/**
 * Where the offer on `applicationId` stands against its early offer document, changing
 * nothing: null when it doesn't apply (no such document type, not waiting at the offer,
 * expired, or the document isn't signed), else
 * `{ application, state, document, row, signedOn, approved, matches }`.
 */
export const earlyOfferCheck = async (applicationId, db = null) => {
  // Their own offer document, or the offer letter itself sent and signed at an earlier stage.
  const kind = (await listDocumentKinds()).find((entry) => entry.acceptsOffer)
  db = db || (await getDb())
  const [application] = await db.select().from(applications).where(eq(applications.id, applicationId)).limit(1)
  if (!application || application.status !== 'approved') return null
  if (application.offerExpiresAt && new Date(application.offerExpiresAt) < new Date()) return null
  const { state } = await caseWorkflow(application)
  if (state?.type !== 'offer' || !state.offer?.onAccept) return null

  const stands = (entry) => (kind && entry.kind === kind.key) || (isOfferDocument(entry.kind) && !entry.offer)
  const document = (await stageDocumentsOf(applicationId, db)).filter((entry) => stands(entry) && entry.done).at(-1)
  if (!document) return null
  const [row] = await db.select().from(applicationDocuments).where(eq(applicationDocuments.id, document.id)).limit(1)
  const approved = offerTermsOf(application)
  // Made before terms were kept with documents: it showed the requested amount and tenure,
  // so it matches when the approval kept those.
  const signedOn = row?.meta?.terms || { amount: Number(application.amount), tenure: Number(application.tenure), total: approved.total, older: true }
  const matches = Boolean(sameTerms(signedOn, approved))
  const reason = matches ? null : `The signed ${document.label.toLowerCase()} was for ${kwacha(signedOn.amount)} over ${months(signedOn.tenure)}; the approval is ${kwacha(approved.amount)} over ${months(approved.tenure)}, so the customer accepts the offer letter instead.`
  return { application, state, document, row, signedOn, approved, matches, reason }
}

/**
 * Accepts the offer on `applicationId` through its signed early offer document, if every
 * condition holds. Returns `{ application, target, document }` after the move, or null.
 */
export const acceptThroughEarlyOffer = async (applicationId) => {
  const db = await getDb()
  const check = await earlyOfferCheck(applicationId, db)
  if (!check) return null
  const { application, state, document, row, signedOn, approved } = check
  if (!check.matches) {
    // Said once per approval, not on every look.
    const checked = describeTerms(approved)
    if (row && row.meta?.offerCheck !== checked) {
      await updateDocumentMeta(row, { offerCheck: checked }, db)
      await addEvent(db, {
        applicationId,
        actor: null,
        type: 'document',
        message: signedOn.older
          ? `The signed ${document.label} was for ${kwacha(signedOn.amount)} over ${months(signedOn.tenure)}; the approval is ${checked}, so the offer goes out to accept as usual`
          : `The signed ${document.label} was for ${describeTerms(signedOn)}; the approval is ${checked}, so the offer goes out to accept as usual`,
      })
    }
    return null
  }

  const moved = await db.transaction(async (tx) => {
    const result = await systemTransition(tx, application, state.offer.onAccept, {
      expectState: state.id,
      actor: null,
      changes: { acceptedAt: new Date() },
      event: { type: 'status', message: `Offer accepted: the customer signed the ${document.label} on these terms`, visibleToCustomer: true },
    })
    if (!result) return null
    await tx.insert(consents).values({
      applicationId,
      type: 'offer',
      granted: true,
      // The signed copy (or the issued one, marked received) as the record of what was agreed.
      noticeVersion: `offer:K${approved.amount}x${approved.tenure}m:total K${approved.total}:document ${document.signedDocumentId || document.id}`,
      method: 'early_offer_signed',
      capturedBy: null,
      ip: null,
    })
    return result
  })
  return moved ? { ...moved, document } : null
}
