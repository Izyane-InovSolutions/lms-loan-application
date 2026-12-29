import { desc, eq } from 'drizzle-orm'
import { schema } from '../db/client.js'
import { HttpError } from '../http.js'
import { identityFor } from './identity.js'
import { safeStr } from './normalize.js'

/*
 * Whether a case's latest credit report can support a pre-approved offer. A stored report is
 * not enough: the bureau's answer may hold no credit profile, or be about someone else. What
 * is in the report decides, never its responseCode, whose meaning the bureau hasn't confirmed.
 *
 * Only the newest report counts, so an unusable one is never passed over for an older good one.
 * backend/applications/crb_usable.py is the same rule for Django: change both together.
 */
const REFUSALS = {
  applicant_unverified: 'The credit bureau can’t be asked about this applicant, because the application has no usable NRC and name: send it to full review.',
  no_report: 'The credit report isn’t in yet: run the credit check first, or send it to full review.',
  sample: 'The latest credit report is test data, not the applicant’s: run the credit check again, or send it to full review.',
  no_profile: 'The credit bureau’s latest answer has no credit profile, and doesn’t say why: run the credit check again, or send it to full review.',
  identity_mismatch: 'The latest credit report is for a different NRC from the applicant’s: send it to full review.',
  incomplete: 'The latest credit report is incomplete: run the credit check again, or send it to full review.',
}

// The same test as the bureau test identity's (product109.js).
const isProduction = () => process.env.NODE_ENV === 'production' || process.env.VERCEL_ENV === 'production'

/** Whether the bureau sent any value here. A zero counts: someone with no debts still has a profile. */
const hasContent = (value) => {
  if (value && typeof value === 'object') return Object.values(value).some(hasContent)
  return typeof value !== 'boolean' && safeStr(value) !== null
}

const applicantNrc = (application) => {
  try {
    return identityFor(application).nrc
  } catch (error) {
    if (error instanceof HttpError) return null
    throw error
  }
}

/** Why `row`, the case's newest crb_reports row, can't support the offer: a REFUSALS key, or null when it can. */
export const reportRefusal = (application, row) => {
  const nrc = applicantNrc(application)
  if (!nrc) return 'applicant_unverified'
  if (!row) return 'no_report'
  const report = row.report || {}
  const sample = Boolean(report.sample) || row.provider === 'demo'
  if ((sample || report.testIdentity) && isProduction()) return 'sample'
  // The sample bureau makes its report from the applicant's own NRC, and returns no profile to check.
  if (sample) return null
  if (report.found !== true) return 'no_profile'
  const { mismatch, reportedNrc, reportedName } = report.identity || {}
  if (mismatch || (reportedNrc && reportedNrc !== nrc)) return 'identity_mismatch'
  const { scoreOutput, accountList, summary } = report.reportData || {}
  return reportedNrc && reportedName && hasContent([scoreOutput, accountList, summary]) ? null : 'incomplete'
}

/** The case's newest report: { reportId, refusal, message }, the last two null when it can support the offer. */
export const creditReportCheck = async (db, application) => {
  const { crbReports } = schema
  const [row] = await db
    .select({ id: crbReports.id, provider: crbReports.provider, report: crbReports.report })
    .from(crbReports)
    .where(eq(crbReports.applicationId, application.id))
    .orderBy(desc(crbReports.createdAt))
    .limit(1)
  const refusal = reportRefusal(application, row)
  return { reportId: row?.id ?? null, refusal, message: refusal && REFUSALS[refusal] }
}

/** The check, or a 409 carrying it as `creditReport`, for the handler to audit once the action is rolled back. */
export const requireUsableReport = async (db, application) => {
  const check = await creditReportCheck(db, application)
  if (check.refusal) throw Object.assign(new HttpError(409, check.message, 'invalid_state'), { creditReport: check })
  return check
}
