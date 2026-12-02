import { and, desc, eq } from 'drizzle-orm'
import { getDb, schema } from './db/client.js'
import { putBlob, readBlob } from './blob.js'
import { getApplicationProduct, getCollateralCatalog } from './products.js'
import { describeCollateral } from '../../src/config/collateral.js'
import { describeGuarantors } from '../../src/config/guarantors.js'
import { getPublishedTemplate } from './templates.js'
import { fillUploadedPdf, renderTextTemplate, sha256 } from './pdf.js'
import { addEvent } from './applications.js'
import { brandName, getLetterhead } from './branding.js'
import { LOAN_TYPE_LABELS, APPROVED_STATUSES } from '../../src/config/applications.js'
import { OFFER_DOCUMENT_KINDS, TEMPLATE_KINDS } from '../../src/config/templates.js'
import { CALCULATIONS, FREQUENCIES, INTEREST_TYPES, chargeAmount, scheduleFor, summarizeTerms } from '../../src/config/loanTerms.js'
import { describeInterest, priceLoan, repaymentSchedule } from '../../src/config/loanProducts.js'

const { applications, applicationDocuments, appraisals } = schema

/*
 * The offer letter for an approved loan (the facility letter follows acceptance, as a stage
 * document: stageDocuments.js), made from the published
 * templates (templates.js) and stored with the case as documents of source "system". Made
 * once per approval: right after the decision, or on first need (the customer opening the
 * offer, an older approval) if that did not happen. What the customer signs is exactly the
 * stored file, fingerprinted with SHA-256.
 */

/** The lender named in offer documents: LENDER_NAME when the legal name differs from the brand, else the brand name. */
export const lenderName = async () => (process.env.LENDER_NAME || '').trim() || brandName()

const kwacha = (value) =>
  `K${Number(value || 0).toLocaleString('en-ZM', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`

const longDate = (value) =>
  value ? new Date(value).toLocaleDateString('en-GB', { day: 'numeric', month: 'long', year: 'numeric', timeZone: 'Africa/Lusaka' }) : ''

const phoneLabel = (value) => (value ? `+260 ${value}` : '')

/** The approval behind the offer: who decided it, and its conditions. */
const approvalOf = async (db, applicationId) => {
  const [row] = await db
    .select()
    .from(appraisals)
    .where(and(eq(appraisals.applicationId, applicationId), eq(appraisals.verdict, 'approve')))
    .orderBy(desc(appraisals.createdAt))
    .limit(1)
  return row || null
}

// The repayment schedule table's columns (pdf.js table): number, due date, then the money.
const SCHEDULE_COLUMNS = [
  { label: 'No.', align: 'left', share: 0.5 },
  { label: 'Due date', align: 'left', share: 1.6 },
  { label: 'Instalment', align: 'right', share: 1.2 },
  { label: 'Principal', align: 'right', share: 1.2 },
  { label: 'Interest', align: 'right', share: 1.2 },
  { label: 'Balance', align: 'right', share: 1.3 },
]

/** The schedule's merge fields: when the first instalment falls due, and every instalment (one per line, and as a table). */
const scheduleValues = (amount, tenure, product, application) => {
  const terms = application.terms
  if (terms) {
    // From the payout once it is made; until then, from the effective date.
    const rows = scheduleFor(terms, terms.paidOutOn || terms.effectiveDate)
    const lines = rows.map((row) => `${row.number}. ${longDate(row.due)}: ${kwacha(row.instalment)} (${kwacha(row.balance)} left after it)`)
    const header = terms.paidOutOn ? `Paid out on ${longDate(terms.paidOutOn)}:` : `If paid out on ${longDate(terms.effectiveDate)} (each date moves with the actual payout date):`
    const sum = (key) => rows.reduce((total, row) => total + row[key], 0)
    return {
      first_repayment_date: longDate(rows[0]?.due),
      repayment_schedule: [header, ...lines].join('\n'),
      // The same schedule in full, as a table, for a template line holding only {{repayment_schedule}} (pdf.js).
      repayment_schedule_table: {
        note: header.replace(/:$/, '.'),
        columns: SCHEDULE_COLUMNS,
        rows: rows.map((row) => [row.number, longDate(row.due), kwacha(row.instalment), kwacha(row.principal), kwacha(row.interest), kwacha(row.balance)]),
        totals: ['', 'Total', kwacha(sum('instalment')), kwacha(sum('principal')), kwacha(sum('interest')), ''],
      },
    }
  }
  if (!product) return { repayment_schedule: '', first_repayment_date: '' }
  const paidOut = application.status === 'disbursed' && application.updatedAt
  const payout = paidOut ? new Date(application.updatedAt) : new Date()
  const rows = repaymentSchedule(amount, tenure, product, payout)
  const lines = rows.map((row) => `${row.number}. ${longDate(row.due)}: ${kwacha(row.amount)} (${kwacha(row.balance)} left after it)`)
  const header = paidOut ? `Paid out on ${longDate(payout)}:` : `If paid out on ${longDate(payout)} (each date moves with the actual payout date):`
  // Without structured terms, each instalment repays an equal share of the amount; the rest is interest and the facility fee.
  const share = Math.round((amount / rows.length) * 100) / 100
  const principal = rows.map((row, index) => (index === rows.length - 1 ? Math.round((amount - share * (rows.length - 1)) * 100) / 100 : share))
  const paid = rows.reduce((total, row) => total + row.amount, 0)
  return {
    first_repayment_date: longDate(rows[0].due),
    repayment_schedule: [header, ...lines].join('\n'),
    repayment_schedule_table: {
      note: header.replace(/:$/, '.'),
      columns: [...SCHEDULE_COLUMNS.slice(0, 4), { label: 'Interest & fee', align: 'right', share: 1.3 }, SCHEDULE_COLUMNS[5]],
      rows: rows.map((row, index) => [row.number, longDate(row.due), kwacha(row.amount), kwacha(principal[index]), kwacha(row.amount - principal[index]), kwacha(row.balance)]),
      totals: ['', 'Total', kwacha(paid), kwacha(amount), kwacha(paid - amount), ''],
    },
  }
}

/**
 * The structured loan terms' merge fields. A case without terms leaves the terms-only ones
 * empty, and fills those the default letters use in a sentence from today's monthly pricing.
 */
const termsValues = (terms, { tenure }) => {
  if (!terms)
    return {
      interest_rate: '',
      interest_type: '',
      calculation_method: '',
      repayment_frequency: '',
      effective_date: '',
      number_of_instalments: String(tenure),
      repayment_frequency_lower: 'monthly',
      charges: '',
      total_charges: '',
    }
  const summary = summarizeTerms(terms)
  const frequency = FREQUENCIES[terms.frequency]?.label || ''
  return {
    interest: `${terms.annualRate}% a year, ${(CALCULATIONS[terms.calculation] || '').toLowerCase()}`,
    interest_amount: kwacha(summary.totalInterest),
    facility_fee: kwacha(summary.totalCharges),
    interest_rate: `${terms.annualRate}% a year`,
    interest_type: INTEREST_TYPES[terms.interestType] || '',
    calculation_method: CALCULATIONS[terms.calculation] || '',
    repayment_frequency: frequency,
    repayment_frequency_lower: frequency.toLowerCase(),
    effective_date: longDate(terms.effectiveDate),
    instalment: kwacha(summary.instalment),
    monthly_instalment: kwacha(summary.instalment),
    total_repayable: kwacha(summary.totalRepayable),
    number_of_instalments: String(summary.periods),
    charges: (terms.charges || []).map((charge) => `${charge.name}: ${kwacha(chargeAmount(charge, terms.amount))}`).join('\n'),
    total_charges: kwacha(summary.totalCharges),
    net_disbursed: kwacha(summary.netDisbursed),
  }
}

/**
 * The terms a document made now shows: the approved amount and tenure (the requested ones
 * before approval) and the total repayable. Kept with each stage document, so a signed one
 * can be held up against the approval (earlyOffer.js).
 */
export const offerTermsOf = (application) => ({
  amount: Number(application.approvedAmount ?? application.amount),
  tenure: Number(application.approvedTenure ?? application.tenure),
  total: Math.round(Number(application.totalRepayable || 0) * 100) / 100,
})

/**
 * Whether a document made with `meta` showed the terms that hold now. One made before terms
 * were kept showed the requested amount and tenure, so it matches when those still hold.
 */
export const termsMatch = (meta, application) => {
  const now = offerTermsOf(application)
  const then = meta?.terms || { amount: Number(application.amount), tenure: Number(application.tenure), total: now.total }
  // Amount and tenure: the total follows the loan terms, which may price it again at approval.
  return then.amount === now.amount && then.tenure === now.tenure
}

/** Every merge field (src/config/templates.js) for one application. */
export const mergeValuesFor = async (application) => {
  const db = await getDb()
  const approval = await approvalOf(db, application.id)
  const product = await getApplicationProduct(application)
  const amount = application.approvedAmount ?? application.amount
  const tenure = application.approvedTenure ?? application.tenure
  const price = product ? priceLoan(amount, tenure, product) : { interest: 0, fee: 0, total: application.totalRepayable, monthly: application.monthlyInstalment }
  const data = application.data || {}
  const personal = application.loanType === 'personal'
  const info = personal ? data.personalInfo || {} : data.directorInfo || {}
  return {
    customer_name: application.applicantName,
    // A passport number for applicants who aren't Zambian.
    customer_nrc: (personal ? info.nrc || info.passportNumber : info.applicantNrc || info.applicantPassportNumber) || '',
    customer_email: application.applicantEmail,
    customer_phone: phoneLabel(application.applicantPhone),
    customer_address: (personal ? data.employmentInfo?.residentialAddress : info.applicantAddress || data.businessInfo?.registeredOffice) || '',
    company_name: application.companyName || '',
    reference: application.reference,
    product: product?.name || LOAN_TYPE_LABELS[application.loanType] || 'Loan',
    collateral: describeCollateral(data, await getCollateralCatalog()) || 'None',
    guarantors: describeGuarantors(data) || 'None',
    amount: kwacha(amount),
    tenure: `${tenure} ${tenure === 1 ? 'month' : 'months'}`,
    interest: product ? describeInterest(product) : '',
    interest_amount: kwacha(price.interest),
    facility_fee: kwacha(price.fee),
    total_repayable: kwacha(application.totalRepayable ?? price.total),
    monthly_instalment: kwacha(application.monthlyInstalment ?? price.monthly),
    instalment: kwacha(application.monthlyInstalment ?? price.monthly),
    // Today's pricing pays the fee on top of the loan: the whole amount is paid out.
    net_disbursed: kwacha(amount),
    // With terms, the interest, charges, instalment and payout come from them instead.
    ...termsValues(application.terms, { tenure }),
    // Dated from the payout once it is made; until then, as if paid out today.
    ...scheduleValues(amount, tenure, product, application),
    conditions: approval?.conditions || 'None.',
    offer_expiry_date: application.offerExpiresAt ? longDate(application.offerExpiresAt) : 'the date we tell you',
    decision_date: longDate(application.decidedAt),
    approved_by: approval?.officerName || '',
    lender_name: await lenderName(),
    today: longDate(new Date()),
  }
}

/**
 * Renders a template (any version) with the given values. Returns the PDF and where a
 * signature goes. `label` names the kind (the lender's own kinds aren't in TEMPLATE_KINDS);
 * `signature: false` leaves out the signature block of a document nobody signs.
 */
export const renderTemplate = async (template, values, { label = TEMPLATE_KINDS[template.kind]?.label || template.title, signature = true } = {}) => {
  const footer = `${values.lender_name}   ·   ${values.reference}`
  if (template.source === 'pdf') {
    const stored = await readBlob({ pathname: template.pdfPathname, url: template.pdfUrl })
    if (!stored) throw new Error(`The uploaded ${label.toLowerCase()} is no longer in storage. Upload it again.`)
    return fillUploadedPdf(stored.data, {
      values,
      footer,
      summary: {
        title: `${label}: summary`,
        intro: `The terms of the loan offered under application ${values.reference}.`,
        rows: [
          ['Borrower', [values.customer_name, values.company_name].filter(Boolean).join(', ')],
          ['NRC', values.customer_nrc],
          ['Amount', values.amount],
          ['Tenure', values.tenure],
          ...(values.interest_rate
            ? [
                ['Interest rate', values.interest_rate],
                ['Calculation', values.calculation_method],
                ['Repayment frequency', values.repayment_frequency],
                ['Instalment', values.instalment],
                ['Number of instalments', values.number_of_instalments],
                ['Charges (total)', values.total_charges],
                ['Net amount paid out', values.net_disbursed],
                ['Total repayable', values.total_repayable],
              ]
            : [
                ['Interest', `${values.interest} (${values.interest_amount})`],
                ['Facility fee', values.facility_fee],
                ['Total repayable', values.total_repayable],
                ['Monthly instalment', values.monthly_instalment],
              ]),
          ['Conditions', values.conditions],
          ['Offer open until', values.offer_expiry_date],
        ],
      },
    })
  }
  return renderTextTemplate({ title: template.title, body: template.body, values, footer, signature, letterhead: await getLetterhead(values.lender_name), producer: `${await brandName()} workspace` })
}

const slotFor = (kind) => `offer.${kind}`

/** The generated, unsigned documents of an application, by kind. */
export const offerDocumentsOf = async (applicationId) => {
  const db = await getDb()
  const rows = await db
    .select()
    .from(applicationDocuments)
    .where(and(eq(applicationDocuments.applicationId, applicationId), eq(applicationDocuments.source, 'system')))
    .orderBy(desc(applicationDocuments.createdAt))
  const latest = {}
  // Only the offer's own copies (slot offer.*): a facility letter sent at a later stage is not part of it.
  for (const row of rows.filter((entry) => entry.slot?.startsWith('offer.'))) {
    const kind = row.meta?.kind
    if (!kind) continue
    const bucket = row.meta.signed ? 'signed' : 'unsigned'
    latest[kind] = latest[kind] || {}
    if (!latest[kind][bucket]) latest[kind][bucket] = row
  }
  return latest
}

/**
 * Makes the offer letter for an approved application if they don't exist
 * yet, and returns every kind's unsigned document. Never throws for a single failed kind:
 * the failure is logged on the case, and the next call tries again.
 */
// One generation per application at a time in this process: the approval's background
// run and a first page view arriving together must not both make the documents.
const inFlight = new Map()

export const ensureOfferDocuments = (applicationId) => {
  if (!inFlight.has(applicationId)) {
    inFlight.set(
      applicationId,
      generateMissing(applicationId).finally(() => inFlight.delete(applicationId))
    )
  }
  return inFlight.get(applicationId)
}

const generateMissing = async (applicationId) => {
  const db = await getDb()
  const [application] = await db.select().from(applications).where(eq(applications.id, applicationId)).limit(1)
  if (!application || !APPROVED_STATUSES.includes(application.status)) return {}
  const existing = await offerDocumentsOf(applicationId)
  const missing = OFFER_DOCUMENT_KINDS.filter((kind) => !existing[kind]?.unsigned)
  if (!missing.length) return existing

  const values = await mergeValuesFor(application)
  for (const kind of missing) {
    try {
      const template = await getPublishedTemplate(kind)
      const { bytes, signatureSpots } = await renderTemplate(template, values)
      const label = TEMPLATE_KINDS[kind].label
      const filename = `${label.replace(/\s+/g, '-').toLowerCase()}-${application.reference}.pdf`
      const stored = await putBlob(`applications/${application.id}/${slotFor(kind)}-${filename}`, Buffer.from(bytes), { contentType: 'application/pdf' })
      await db.insert(applicationDocuments).values({
        applicationId: application.id,
        slot: slotFor(kind),
        docType: kind,
        label,
        pathname: stored.pathname,
        url: stored.url,
        filename,
        contentType: 'application/pdf',
        size: bytes.length,
        source: 'system',
        meta: { kind, templateVersion: template.version, templateSource: template.source, sha256: sha256(bytes), signed: false, signatureSpots },
      })
    } catch (error) {
      console.warn(`[offer documents] ${kind} for ${application.reference} not made: ${error?.message || error}`)
      await addEvent(db, { applicationId: application.id, actor: null, type: 'document', message: `The ${TEMPLATE_KINDS[kind].label.toLowerCase()} could not be generated: ${error?.message || error}` }).catch(() => {})
    }
  }
  return offerDocumentsOf(applicationId)
}
