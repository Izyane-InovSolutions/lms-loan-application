/*
 * Settings → Ledger connections, on sample data. Nothing here reaches a server: the
 * connections, posting rules and journal entries are made up so the tab can be shown and
 * tried before a real ledger integration exists. When one does, replace these with
 * `/settings/ledger` calls and keep the helpers at the bottom, which are pure.
 */

const minutesAgo = (minutes) => new Date(Date.now() - minutes * 60000).toISOString()

/** The accounting systems a ledger connection can talk to. */
export const LEDGER_SYSTEMS = [
  { id: 'dynamics', label: 'Microsoft Dynamics 365 Business Central' },
  { id: 'sage', label: 'Sage 300' },
  { id: 'quickbooks', label: 'QuickBooks Online' },
  { id: 'erpnext', label: 'ERPNext (Frappe Accounts)' },
  { id: 't24', label: 'Temenos T24 (core banking)' },
]

export const systemLabel = (id) => LEDGER_SYSTEMS.find((system) => system.id === id)?.label || 'Unknown system'

export const CURRENCIES = ['ZMW', 'USD']

/** How entries reach the ledger: one journal per payout, or one batch a day. */
export const POSTING_MODES = {
  realtime: { label: 'As each loan is paid out', hint: 'One journal per payout, posted within a minute.' },
  daily: { label: 'Once a day, in one batch', hint: 'A single journal at the time below, with a line per loan.' },
}

export const CONNECTION_STATUSES = {
  connected: { label: 'Connected', tone: 'success' },
  error: { label: 'Needs attention', tone: 'destructive' },
  untested: { label: 'Not tested', tone: 'muted' },
  disabled: { label: 'Off', tone: 'muted' },
}

export const MOCK_CONNECTIONS = [
  {
    id: 'gl-head-office',
    name: 'Head office general ledger',
    system: 'dynamics',
    enabled: true,
    status: 'connected',
    baseUrl: 'https://bc.izyane-finance.example/api/v2.0',
    company: 'IZY-ZM-01',
    currency: 'ZMW',
    clientId: 'los-integration',
    clientSecretSet: true,
    postingMode: 'realtime',
    batchTime: '18:00',
    lastSyncAt: minutesAgo(6),
    entriesPosted: 1284,
    lastError: '',
  },
  {
    id: 'gl-copperbelt',
    name: 'Copperbelt branch books',
    system: 'sage',
    enabled: true,
    status: 'error',
    baseUrl: 'https://sage.copperbelt.example/sdata',
    company: 'CB-KITWE',
    currency: 'ZMW',
    clientId: 'los-kitwe',
    clientSecretSet: true,
    postingMode: 'daily',
    batchTime: '17:30',
    lastSyncAt: minutesAgo(60 * 26),
    entriesPosted: 312,
    lastError: 'Sign-in refused: the API token expired on 15 Dec. Ask the Sage administrator for a new one.',
  },
  {
    id: 'gl-sandbox',
    name: 'Test ledger (sandbox)',
    system: 'erpnext',
    enabled: false,
    status: 'disabled',
    baseUrl: 'https://erp-sandbox.example/api',
    company: 'SANDBOX',
    currency: 'USD',
    clientId: 'sandbox-bot',
    clientSecretSet: false,
    postingMode: 'realtime',
    batchTime: '18:00',
    lastSyncAt: null,
    entriesPosted: 0,
    lastError: '',
  },
]

/** A blank connection for "Add a ledger". */
export const newConnection = () => ({
  id: `gl-${Math.random().toString(36).slice(2, 8)}`,
  name: '',
  system: 'dynamics',
  enabled: false,
  status: 'untested',
  baseUrl: '',
  company: '',
  currency: 'ZMW',
  clientId: '',
  clientSecretSet: false,
  postingMode: 'realtime',
  batchTime: '18:00',
  lastSyncAt: null,
  entriesPosted: 0,
  lastError: '',
})

/** The chart of accounts, as the connected ledger would return it. */
export const MOCK_ACCOUNTS = [
  { code: '1010', name: 'Disbursement bank account (Zanaco)' },
  { code: '1020', name: 'Mobile money float (Airtel Money)' },
  { code: '1200', name: 'Loans receivable' },
  { code: '1210', name: 'Interest receivable' },
  { code: '2300', name: 'Credit life insurance payable' },
  { code: '2310', name: 'Withholding tax payable' },
  { code: '4000', name: 'Interest income' },
  { code: '4100', name: 'Arrangement fee income' },
  { code: '5100', name: 'Loan loss expense' },
]

export const accountLabel = (code) => {
  const account = MOCK_ACCOUNTS.find((entry) => entry.code === code)
  return account ? `${account.code} · ${account.name}` : '—'
}

/** What the workspace posts, and to which accounts. */
export const MOCK_POSTING_RULES = [
  { event: 'payout', label: 'Loan paid out', hint: 'The principal leaves the bank and becomes a loan on the books.', debit: '1200', credit: '1010', enabled: true },
  { event: 'fee', label: 'Arrangement fee charged', hint: 'The product’s fee, added to the loan.', debit: '1200', credit: '4100', enabled: true },
  { event: 'insurance', label: 'Credit life insurance', hint: 'The premium collected for the insurer.', debit: '1200', credit: '2300', enabled: true },
  { event: 'reversal', label: 'Payout reversed', hint: 'A payout the LMS reported in error, taken back.', debit: '1010', credit: '1200', enabled: false },
]

export const MOCK_JOURNALS = [
  { id: 'JV-2026-04821', connection: 'gl-head-office', reference: 'APP-2026-00418', event: 'payout', amount: 45000, status: 'posted', at: minutesAgo(6) },
  { id: 'JV-2026-04820', connection: 'gl-head-office', reference: 'APP-2026-00418', event: 'fee', amount: 1350, status: 'posted', at: minutesAgo(6) },
  { id: 'JV-2026-04819', connection: 'gl-head-office', reference: 'APP-2026-00415', event: 'payout', amount: 12500, status: 'posted', at: minutesAgo(48) },
  { id: 'JV-2026-04818', connection: 'gl-head-office', reference: 'APP-2026-00415', event: 'insurance', amount: 187.5, status: 'posted', at: minutesAgo(48) },
  { id: null, connection: 'gl-head-office', reference: 'APP-2026-00412', event: 'payout', amount: 80000, status: 'pending', at: minutesAgo(2) },
  { id: null, connection: 'gl-copperbelt', reference: 'APP-2026-00409', event: 'payout', amount: 30000, status: 'failed', at: minutesAgo(60 * 20), error: 'Sign-in refused' },
  { id: null, connection: 'gl-copperbelt', reference: 'APP-2026-00409', event: 'fee', amount: 900, status: 'failed', at: minutesAgo(60 * 20), error: 'Sign-in refused' },
  { id: 'JV-2026-01177', connection: 'gl-copperbelt', reference: 'APP-2026-00396', event: 'payout', amount: 18000, status: 'posted', at: minutesAgo(60 * 26) },
]

export const JOURNAL_STATUSES = {
  posted: { label: 'Posted', tone: 'success' },
  pending: { label: 'Waiting', tone: 'warning' },
  failed: { label: 'Failed', tone: 'destructive' },
}

// ---------------------------------------------------------------------------
// Pure helpers (tests/ledgerMock.test.js).

/** What stops a posting rule from balancing, or '' when it is fine. Rules switched off are not checked. */
export const ruleProblem = (rule) => {
  if (!rule.enabled) return ''
  if (!rule.debit || !rule.credit) return 'Choose both a debit and a credit account.'
  if (rule.debit === rule.credit) return 'The debit and credit accounts must differ.'
  return ''
}

/** What a connection lacks before it can be tested or switched on, as field labels. */
export const connectionGaps = (connection) =>
  [
    !connection.name?.trim() && 'name',
    !/^https:\/\/\S+$/.test(connection.baseUrl || '') && 'an https address',
    !connection.company?.trim() && 'company code',
    !connection.clientId?.trim() && 'client ID',
    !connection.clientSecretSet && !connection.clientSecret && 'client secret',
  ].filter(Boolean)

/** Counts by status, and the total posted, for one connection's journals (or all, without an id). */
export const journalSummary = (journals, connectionId) => {
  const mine = connectionId ? journals.filter((entry) => entry.connection === connectionId) : journals
  const count = (status) => mine.filter((entry) => entry.status === status).length
  return {
    posted: count('posted'),
    pending: count('pending'),
    failed: count('failed'),
    postedAmount: mine.filter((entry) => entry.status === 'posted').reduce((sum, entry) => sum + entry.amount, 0),
  }
}

/**
 * The answer a test of `connection` gets, made up: missing details fail as the server would
 * report them; the sample Copperbelt ledger keeps failing on its expired token; the rest
 * reach the ledger and read its chart of accounts.
 */
export const mockTestResult = (connection) => {
  const gaps = connectionGaps(connection)
  if (gaps.length) return { ok: false, message: `Missing ${gaps.join(', ')}.` }
  if (connection.status === 'error' && !connection.clientSecret) return { ok: false, message: connection.lastError }
  return {
    ok: true,
    message: `Reached ${systemLabel(connection.system)} as ${connection.clientId}. Company ${connection.company} has ${MOCK_ACCOUNTS.length} accounts in ${connection.currency}.`,
  }
}
