import { findFormMismatches } from '@/domain/documentChecks'

/** What each document should agree with on the form (api/_lib/prescreen/facts.js expectedFor). */
export const expectedForSlot = (application, slot) => {
  const data = application.data
  if (application.loanType === 'personal') {
    const info = data?.personalInfo || {}
    const name = [info.firstName, info.middleName, info.surname].filter(Boolean).join(' ')
    if (slot === 'payslips' || slot === 'nrcCopy') return { name, nrc: info.nrc }
    if (slot === 'passportCopy') return { name, passport: info.passportNumber }
    if (slot === 'bankStatements' || slot === 'tpin') return { name }
    return {}
  }
  const director = /^director\.(\d+)\.nrc$/.exec(slot)
  if (director) {
    const person = data?.directorInfo?.directors?.[Number(director[1])] || {}
    return { name: person.name, nrc: person.nrc }
  }
  if (['orderOrInvoice', 'passportPhoto'].includes(slot) || slot.startsWith('director.') || slot.startsWith('extra.') || slot.startsWith('response.')) return {}
  const company = {
    companyName: data?.businessInfo?.companyName,
    holderIsCompany: true,
  }
  // ZRA documents also print the company's TPIN.
  return ['taxClearance', 'latestTaxComplianceReturn'].includes(slot) ? { ...company, tpin: data?.businessInfo?.tpin } : company
}

/** One document's automatic check, as problems an officer can read. */
export const documentProblems = (application, document) => {
  const analysis = document.aiAnalysis
  if (!analysis) return { problems: [], tampering: [] }
  return {
    problems: [
      ...(analysis.matchesExpectedType === false ? [`Looks like a ${analysis.detectedType || 'different document'}, not the one asked for.`] : []),
      ...(analysis.issues || []).map((issue) => issue.message),
      ...findFormMismatches(analysis, expectedForSlot(application, document.slot)),
    ],
    tampering: analysis.authenticityConcerns || [],
  }
}

// The same tests the server counts for the document rules (api/_lib/prescreen/facts.js).
export const CHECKABLE = (document) => !['passportPhoto', 'directorPassportPhoto'].includes(document.docType)

export const DOCUMENT_TESTS = {
  documents_wrong_type: (document) => document.aiAnalysis?.matchesExpectedType === false,
  documents_illegible: (document) => ['illegible', 'partly_legible'].includes(document.aiAnalysis?.legibility),
  documents_outdated: (document) => (document.aiAnalysis?.issues || []).some((issue) => issue.code === 'expired' || issue.code === 'outdated'),
  documents_unchecked: (document) => CHECKABLE(document) && !document.aiAnalysis,
  identity_mismatches: (document, application) => Boolean(document.aiAnalysis) && findFormMismatches(document.aiAnalysis, expectedForSlot(application, document.slot)).length > 0,
  authenticity_concerns: (document) => Boolean(document.aiAnalysis?.authenticityConcerns?.length),
}

// Figures read from one kind of document, and the ratios worked out from them (api/_lib/prescreen/reasons.js).
export const FROM_DOCUMENT = {
  net_monthly_pay: 'payslips',
  average_monthly_credits: 'bankStatements',
  annual_turnover: 'latestTaxComplianceReturn',
  order_value: 'orderOrInvoice',
}

const RATIO_OF = {
  debt_to_income: 'net_monthly_pay',
  instalment_to_credits: 'average_monthly_credits',
  loan_to_turnover: 'annual_turnover',
  loan_to_order: 'order_value',
}

const FROM_FORM = ['amount', 'tenure', 'monthly_instalment', 'applicant_age', 'age_at_maturity', 'business_age_months', 'directors_count', 'collateral_value', 'collateral_cover', 'collateral_lending_value', 'collateral_lending_cover']

const FROM_LOCATION = ['location_provided', 'location_distance_km', 'address_found']

/** What a rule's figure rests on: the documents it came from, or the form, location or bureau. */
export const evidenceForFact = (fact, { application, documents, source }) => {
  const base = FROM_DOCUMENT[fact] ? fact : RATIO_OF[fact]
  if (base) {
    const uploads = documents.filter((document) => document.docType === FROM_DOCUMENT[base])
    return [
      ...(source?.startsWith('Entered by') ? [{ kind: 'entered', label: source }] : []),
      ...uploads.map((document) => ({ kind: 'document', document })),
      ...(RATIO_OF[fact] || ['amount', 'monthly_instalment'].includes(fact) ? [{ kind: 'form', label: 'Loan terms' }] : []),
    ]
  }
  if (DOCUMENT_TESTS[fact]) return documents.filter((document) => DOCUMENT_TESTS[fact](document, application)).map((document) => ({ kind: 'document', document }))
  if (FROM_FORM.includes(fact)) return [{ kind: 'form', label: 'Application form' }]
  if (FROM_LOCATION.includes(fact)) return [{ kind: 'location', label: 'Location and home address' }]
  if (fact === 'crb_score') return [{ kind: 'crb', label: 'Credit bureau report' }]
  return []
}
