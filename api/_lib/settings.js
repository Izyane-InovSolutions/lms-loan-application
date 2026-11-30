import { eq } from 'drizzle-orm'
import { getDb, schema } from './db/client.js'
import { decryptSecret, encryptSecret, isEncrypted } from './secrets.js'
import { DEFAULT_LOAN_TYPES, DEFAULT_PRICING } from '../../src/config/loanProducts.js'
import { DEFAULT_COLLATERAL_CATALOG } from '../../src/config/collateral.js'
import { AI_FIELDS, AI_SECRET_FIELDS } from '../../src/config/aiProviders.js'
import { DEFAULT_STAGES_CONFIG } from '../../src/config/stages.js'
import { DEFAULT_BRAND_NAME } from '../../src/config/branding.js'
import { DEFAULT_THEME } from '../../src/config/theme.js'
import { DEFAULT_KYC } from '../../src/config/kyc.js'

/*
 * Admin-editable configuration. Each key has a default here, so a fresh database
 * behaves sensibly and a missing row is never an error. Values are merged one level
 * deep over the defaults, so adding a field later needs no data migration.
 *
 * Fields listed in SECRET_FIELDS are stored encrypted (secrets.js) and never sent back
 * to the browser; the admin sees whether one is set, not its value.
 */
export const SETTING_DEFAULTS = {
  // The institution's customer records platform, to fill application forms (src/config/kyc.js).
  kyc: DEFAULT_KYC,
  /*
   * The name and logo applicants and staff see (Settings → Branding). `logo` is the stored
   * file ({ pathname, url, contentType, size, filename, version }), or null for the
   * bundled one. Only the logo upload endpoint sets it (api/_handlers/branding.js).
   */
  branding: {
    name: DEFAULT_BRAND_NAME,
    logo: null,
    // The letterhead on generated documents: address and contacts at the top right, and a
    // band of this colour under the header and above the footer.
    address: '',
    phone: '',
    email: '',
    website: '',
    // The theme (Settings → Branding → Theme, src/config/theme.js): the accent colour, which
    // documents and emails use too, the sidebar, corners and font.
    ...DEFAULT_THEME,
  },
  // When to hand applications to the LMS: on submit, once approved, or once the customer
  // has accepted the offer (the default when acceptance is required).
  lms: { syncOn: 'approval', sendPrescreen: false },
  /*
   * How to reach the LMS. Entered in Settings → LMS connection once the LMS team provides
   * it; environment variables (LMS_BASE_URL, …) still work and are used when this is off.
   */
  lmsConnection: {
    enabled: false,
    provider: 'frappe',
    baseUrl: '',
    // token: API key + secret ("Authorization: token key:secret"); password: login method + sid
    authMethod: 'token',
    apiKey: '',
    apiSecret: '',
    username: '',
    password: '',
    // Frappe method paths, as the LMS team names them.
    methods: {
      login: '/api/method/auth_api.user_management.api.auth.login',
      upload: '/api/method/upload_file',
      create: '/api/method/rolaface_lms_app.modules.loan.custom_api.loanApplication.api.create_custom_loan_application',
      byEmail: '/api/method/rolaface_lms_app.modules.loan.custom_api.loanApplication.api.get_custom_loan_application_by_email',
    },
    // Sent with every application so a resend can be matched to what the LMS already has.
    referenceField: 'los_reference',
    // Where the LMS keeps its status, and which values mean the loan was paid out.
    statusField: 'loan_application_status',
    disbursedStatuses: ['Disbursed'],
    timeoutSeconds: 60,
    // Also send each collateral item (with its valuation) and each guarantor as lists —
    // collateral_items and guarantors — for an LMS method made to accept them. Off: only the
    // one-line collateral_pledged, as every LMS method takes.
    sendSecurity: false,
  },
  zra: {
    enabled: false,
    baseUrl: '',
    apiKey: '',
    username: '',
    password: '',
    timeoutSeconds: 10,
  },
  /*
   * The credit bureau (Settings → Credit bureau, api/_lib/crb). "environment" keeps
   * following CRB_PROVIDER and the CRB_* variables; none, demo (sample scores) and
   * product109 use the values here. A CA bundle stays a server file (CRB_CA_FILE).
   */
  crb: {
    provider: 'environment',
    wsdlUrl: '',
    transportUsername: '',
    transportPassword: '',
    messageUsername: '',
    messagePassword: '',
    code: '',
    infinityCode: '',
    // Defined by the bureau contract; the existing adapter sends 2 for both.
    reportReason: 2,
    reportSector: 2,
    timeoutSeconds: 30,
    // UAT only: "NRC|other names|surname" of the bureau's test person. Refused in production.
    testIdentity: '',
    // Pre-screening pulls a report as each application arrives, when the check is allowed.
    autoPull: true,
    // Off: the check is part of every application, and applicants are told so rather than
    // asked (src/config/consent.js, crb_notice). On: they choose with a consent checkbox.
    askConsent: false,
  },
  workflow: {
    // A second person must approve what an officer recommends (four-eyes).
    requireSecondApproval: true,
    // Days an open case may sit before it is flagged as overdue in the queue.
    slaDays: 3,
    // Nothing is approved until a legal officer has verified every collateral item and
    // document, with no issue left open (src/config/legalReview.js).
    requireLegalReview: true,
    // Nor until every pledged collateral item is valued (Appraisal). An unsecured loan has none to value.
    requireValuation: true,
    // Note: how much each person may finally approve is now a per-user limit band on their
    // team profile (users.approvalMin / approvalMax), not a workflow-wide setting.
  },
  offers: {
    // The customer confirms an approved offer before it is paid out or sent to the LMS.
    requireAcceptance: true,
    // An unaccepted offer lapses after this many days.
    expiryDays: 14,
    // Accepting means signing the offer letter (drawn or typed, confirmed
    // by an emailed code), stamped into signed copies kept with the case.
    requireSignature: true,
  },
  /*
   * The lender's own document kinds (Settings → Documents), beside the built-in offer
   * letter and facility letter: [{ key, label, description, requiresSignature, retired }].
   * Their templates live with the others (templates.js); the workflow says where each is sent.
   */
  documents: { kinds: [] },
  // The processing flow around the fixed backbone: renamed statuses, the checklist, and
  // the workspace's own stages (src/config/stages.js). Empty stage lists: the flow as built.
  stages: DEFAULT_STAGES_CONFIG,
  // Automatic decline on a failed rule. Off: rules recommend, people decide.
  prescreen: { autoDecline: false },
  /*
   * MoU partners whose employees get pre-approved loans (src/config/partners.js):
   * { list: [{ id, name, mouReference, mouEndsOn, active, staffList: { version, uploadedAt, uploadedByName, count } }] }.
   * The staff lists themselves are in the partner_staff table.
   */
  partners: { list: [] },
  // The lender's branches (src/config/branches.js): { list: [{ id, name, town, phone, active }] }.
  branches: { list: [] },
  /*
   * Loan products by id (Settings → Loan products, src/config/loanProducts.js): the two
   * built-in ones and any the workspace added, each with its pricing, documents and
   * collateral rules. Only what differs from the defaults needs to be stored.
   */
  products: DEFAULT_PRICING,
  // Loan types (Personal loans, Business loans, …): what products are grouped under, each on an application form.
  loanTypes: { types: DEFAULT_LOAN_TYPES },
  // The collateral the lender accepts (src/config/collateral.js): types, with their haircut
  // and loan-to-value, and the items applicants pick from. Products choose types from these.
  collateral: DEFAULT_COLLATERAL_CATALOG,
  /*
   * How long closed applications are kept before they and their documents are deleted.
   * null keeps them indefinitely. Approved and paid-out loans are kept by default: they
   * are loan records.
   */
  retention: {
    declinedDays: 180,
    withdrawnDays: 90,
    expiredDays: 90,
    disbursedDays: null,
    auditLogDays: null,
  },
  notifications: {
    // Also email staff their notifications (they can opt out individually).
    staffEmail: true,
    // Text customers when something needs them or a decision is made (needs an SMS provider).
    customerSms: false,
  },
  sms: {
    provider: 'none',
    username: '',
    apiKey: '',
    senderId: '',
  },
  // What applicants are offered while applying. Set by admins; applicants don't choose.
  customerOptions: {
    // Staff may see unfinished applications and contact the applicant to help finish them.
    helpWithFinishing: true,
    // Applicants confirm their email or phone with a one-time code before their
    // application is saved, against applications in someone else's name (verification.js).
    verifyAtStart: true,
    // Once confirmed, applicants may fill the form from their last loan (portal or LMS).
    prefillFromLastLoan: true,
    // An agent filing for a customer enters a code emailed to the customer, read back to
    // them, as proof the customer agrees. Off: the agent confirms it for the customer.
    assistedConsentCode: true,
  },
  // Built-in roles an admin deleted (Team → Roles). They stay in the code, so they can be
  // brought back; until then they're left out of every list (api/_lib/roles.js).
  removedRoles: { keys: [] },
  security: {
    // Roles that must use two-step sign-in. Members without it are asked to set it up.
    requireTwoFactorRoles: [],
  },
  /*
   * Which model reads uploads and reviews applications (api/_lib/ai), and the connection
   * details for each backend (src/config/aiProviders.js). "environment" keeps following
   * AI_PROVIDER; any field left blank falls back to its environment variable.
   */
  ai: {
    // Admin switch for AI document checks and the AI prescreen, for applicants and staff alike.
    enabled: true,
    // AI insights: the AI's review of a whole application (score, recommendation, summary,
    // flags, and the applicant's guidance before submitting). Off, documents are still read.
    insights: true,
    provider: 'environment',
    // When the chosen model is overloaded, rate-limited or times out, try these in order.
    fallback: true,
    fallbacks: ['gemini', 'mistral'],
    // Optional OCR before the model: only for files the model can't read, or always.
    ocr: 'off',
    ocrMode: 'when_needed',
    ...Object.fromEntries(AI_FIELDS.map((field) => [field.key, ''])),
  },
}

const SECRET_FIELDS = {
  lmsConnection: ['apiSecret', 'password'],
  zra: ['apiKey', 'username', 'password'],
  crb: ['transportPassword', 'messagePassword'],
  sms: ['apiKey'],
  kyc: ['apiKey', 'bearerToken', 'password', 'clientSecret'],
  ai: AI_SECRET_FIELDS,
}

const mergeDeep = (base, override) => {
  if (!override || typeof override !== 'object' || Array.isArray(override)) return override === undefined ? base : override
  const merged = { ...base }
  Object.entries(override).forEach(([key, value]) => {
    merged[key] = base && typeof base[key] === 'object' && !Array.isArray(base[key]) && base[key] !== null ? mergeDeep(base[key], value) : value
  })
  return merged
}

const readRow = async (key) => {
  const db = await getDb()
  const [row] = await db.select().from(schema.settings).where(eq(schema.settings.key, key)).limit(1)
  return row?.value || {}
}

/** The setting with secrets decrypted — for server use only. */
export const getSetting = async (key) => {
  const value = mergeDeep(SETTING_DEFAULTS[key], await readRow(key))
  for (const field of SECRET_FIELDS[key] || []) value[field] = decryptSecret(value[field]) || ''
  return value
}

/** The setting as the admin screen may see it: secrets replaced by whether they are set. */
export const getPublicSetting = async (key) => {
  const value = mergeDeep(SETTING_DEFAULTS[key], await readRow(key))
  for (const field of SECRET_FIELDS[key] || []) {
    value[`${field}Set`] = isEncrypted(value[field])
    value[field] = ''
  }
  return value
}

/**
 * Saves a setting. For secret fields, an empty value keeps what is stored (the form
 * never receives it to send back) and `null` clears it.
 */
export const setSetting = async (key, value, actor) => {
  const db = await getDb()
  const stored = await readRow(key)
  const next = mergeDeep(mergeDeep(SETTING_DEFAULTS[key], stored), value)
  for (const field of SECRET_FIELDS[key] || []) {
    delete next[`${field}Set`]
    if (value[field] === null) next[field] = null
    else if (value[field]) next[field] = encryptSecret(value[field])
    else next[field] = stored[field] ?? null
  }
  await db
    .insert(schema.settings)
    .values({ key, value: next, updatedBy: actor?.id ?? null, updatedAt: new Date() })
    .onConflictDoUpdate({ target: schema.settings.key, set: { value: next, updatedBy: actor?.id ?? null, updatedAt: new Date() } })
  return getPublicSetting(key)
}
