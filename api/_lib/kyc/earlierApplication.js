import { and, desc, eq, sql } from 'drizzle-orm'
import { getDb, schema } from '../db/client.js'
import { KYC_ID_TYPES } from '../../../src/config/kyc.js'

const { applications } = schema

/*
 * The fallback for an agent's customer lookup (POST /kyc/lookup/assisted): when the
 * customer records have nobody with this ID, the latest application anyone filed with it.
 * Only the person's own details come back (who they are, where they live, their work and
 * next of kin), never what that loan was for, its figures or its documents.
 */

// Where each ID sits in an application's data, and the sections whose details are copied.
const SOURCES = {
  nrc: { loanType: 'personal', idPath: ['personalInfo', 'nrc'] },
  passport: { loanType: 'personal', idPath: ['personalInfo', 'passportNumber'] },
  tpin: { loanType: 'business', idPath: ['businessInfo', 'tpin'] },
}

const SECTIONS = {
  personal: { personalInfo: null, employmentInfo: ['principalObjectiveOfLoan'] },
  business: { businessInfo: ['collateralPledged', 'purposeOfLoan'], directorInfo: null },
}

const clean = (value) => String(value || '').toLowerCase().replace(/[^a-z0-9]/g, '')

/** The person's details from `data` as form paths ("personalInfo.firstName"): text values only. */
export const personalDetails = (loanType, data) => {
  const values = {}
  for (const [section, skip] of Object.entries(SECTIONS[loanType] || {})) {
    for (const [key, value] of Object.entries(data?.[section] || {})) {
      if (skip?.includes(key) || typeof value !== 'string' || !value.trim()) continue
      values[`${section}.${key}`] = value
    }
  }
  return values
}

/** The latest application filed with this ID, as `{ reference, submittedAt, values }`, or null. */
export const earlierApplicationFor = async (idType, id) => {
  const source = SOURCES[idType]
  const wanted = clean(id)
  if (!source || !wanted || KYC_ID_TYPES[idType]?.form !== source.loanType) return null
  const db = await getDb()
  const [section, key] = source.idPath
  const stored = sql`lower(regexp_replace(coalesce(${applications.data}->${section}->>${key}, ''), '[^a-zA-Z0-9]', '', 'g'))`
  const [latest] = await db
    .select({ data: applications.data, reference: applications.reference, submittedAt: applications.submittedAt })
    .from(applications)
    .where(and(eq(applications.loanType, source.loanType), sql`${stored} = ${wanted}`))
    .orderBy(desc(applications.submittedAt))
    .limit(1)
  if (!latest) return null
  return { reference: latest.reference, submittedAt: latest.submittedAt, values: personalDetails(source.loanType, latest.data) }
}
