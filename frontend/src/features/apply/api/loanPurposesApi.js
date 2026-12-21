import { api } from '@/shared/api/client'

/*
 * Loans that settle other loans, as the application form uses them (backend/docs/loan-buyouts.md).
 * Every amount shown to the applicant comes from here; the page never works one out. The draft's
 * token, where there is one, says whose application it is.
 */

/** The purposes on offer. A server without the feature answers 404, which is the same as switched off. */
export const fetchLoanPurposes = ({ signal } = {}) => api('/loan-purposes', { signal })

/** The applicant's own loans with us, found from the contact they confirmed and the ID on their draft. */
export const fetchOwnLoans = (draftToken, { signal } = {}) =>
  api('/own-loans', { token: draftToken || undefined, timeout: 30000, signal }).then((data) => data.loans)

/** What the loan would settle, what would be left, and whether it is affordable: a first look, checked again on submission. */
export const estimateLoan = (draftToken, body, { signal } = {}) =>
  api('/loan-purposes/estimate', { method: 'POST', body, token: draftToken || undefined, timeout: 30000, signal })
