import { api } from '@/shared/api/client'

/*
 * The loan workspace API (/api/v1) as the public wizard uses it. Same-origin, so a staff
 * member's session cookie travels along when they fill in an application for a customer.
 */

/** Files the application. Safe to retry with the same `submissionKey`. */
export const submitApplication = (draftToken, body) =>
  api('/applications', { method: 'POST', body, token: draftToken, timeout: 120000 })

/** "We'll match you": the products of a loan type the applicant qualifies for, from their draft's documents. */
export const matchLoanProducts = (draftToken, body) =>
  api('/match', { method: 'POST', body, token: draftToken || undefined, timeout: 30000 })

/** Their last loan to fill the form from, with the draft token of a confirmed draft: { formState, from } or nulls. */
export const fetchPrefill = (token, type, { signal } = {}) =>
  api(`/prefill?type=${encodeURIComponent(type)}`, { token, signal })

/** Who a referral code belongs to (first name and role), or null. */
export const fetchReferrer = (code) =>
  api(`/referrals/${encodeURIComponent(code)}`).then((data) => data.referrer).catch(() => null)

/** The signed-in person, if any — used by the wizard to recognise an agent filling it in. */
export const fetchSession = () => api('/auth/me').then((data) => data.user).catch(() => null)

/** Emails the customer a code they read back to the agent to confirm the application. */
export const requestConsentCode = (email, agentName) =>
  api('/otp/request', { method: 'POST', body: { email, purpose: 'consent', agentName }, base: '/api' })

// A refusal shows the server's message, else `fallback`; no answer shows the client's message.
const refusedWith = (fallback) => (error) => {
  throw error?.status > 0 ? new Error(error.data?.message || fallback) : error
}

/** Looks the customer up (POST /kyc/lookup): only whether there's a record, and its masked contacts. */
export const lookUpCustomer = (idType, id) =>
  api('/kyc/lookup', { method: 'POST', body: { idType, id } }).catch(refusedWith('We couldn’t look you up. Please try again.'))

/** An agent's lookup (POST /kyc/lookup/assisted): the customer's record, or their earlier application, to fill the form from. */
export const lookUpCustomerForAgent = (idType, id) =>
  api('/kyc/lookup/assisted', { method: 'POST', body: { idType, id } }).catch(refusedWith('The lookup didn’t work. Fill the form in by hand.'))

/** Verifies an applicant-provided identifier after explicit consent. */
export const lookupZraApplicant = (lookupType, lookupValue) =>
  api('/zra/application-lookup', { method: 'POST', body: { lookupType, lookupValue, consent: true } })

/** Status 0: no answer came back (unreachable or timed out). */
export const extractApiError = (error) =>
  error?.data?.message ||
  (error?.status > 0 ? 'Something went wrong. Please try again.' : 'We could not reach the server. Check your connection and try again.')
