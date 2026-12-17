import axios from 'axios'

/*
 * Loans that settle other loans, as the application form uses them (backend/docs/loan-buyouts.md).
 * Every amount shown to the applicant comes from here; the page never works one out.
 */
const client = axios.create({ baseURL: '/api/v1' })
const withDraft = (token) => (token ? { headers: { Authorization: `Bearer ${token}` } } : {})

/** The purposes on offer. A server without the feature answers 404, which is the same as switched off. */
export const fetchLoanPurposes = () => client.get('/loan-purposes').then((r) => r.data)

/** The applicant's own loans with us, found from the contact they confirmed and the ID on their draft. */
export const fetchOwnLoans = (draftToken) => client.get('/own-loans', { ...withDraft(draftToken), timeout: 30000 }).then((r) => r.data.loans)

/** What the loan would settle, what would be left, and whether it is affordable: a first look, checked again on submission. */
export const estimateLoan = (draftToken, body) => client.post('/loan-purposes/estimate', body, { ...withDraft(draftToken), timeout: 30000 }).then((r) => r.data)
