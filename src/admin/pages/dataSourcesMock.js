/*
 * Settings → Data sources, on sample data. Where the workspace's reference lists come from:
 * typed in here (Settings → Loan products, as today), read from the LMS, or read from another
 * system's API. Nothing here reaches a server: the source settings, the records "in the
 * source" and the sync history are made up so the tab can be shown and tried. When a real
 * sync exists, replace the MOCK_ values with `/settings/dataSources` calls and keep the
 * helpers at the bottom, which are pure.
 */

import { DEFAULT_COLLATERAL_ITEMS, DEFAULT_COLLATERAL_TYPES } from '@/config/collateral'

const minutesAgo = (minutes) => new Date(Date.now() - minutes * 60000).toISOString()

export const SOURCE_KINDS = {
  workspace: { label: 'This workspace', hint: 'Typed in by hand under Settings → Loan products.' },
  lms: { label: 'The LMS', hint: 'Read over the LMS connection (Settings → LMS connection).' },
  api: { label: 'Another system’s API', hint: 'Any system that lists the records as JSON over https.' },
}

export const SCHEDULES = {
  manual: 'Only when someone presses Sync now',
  hourly: 'Every hour',
  daily: 'Every night at 02:00',
}

export const ON_MISSING = {
  retire: { label: 'Switch it off here', hint: 'It can no longer be chosen; applications that use it keep it.' },
  keep: { label: 'Keep it as it is', hint: 'Only records still in the source are updated.' },
}

/** How a column of records is shown: plain text, a fraction as a percentage, kwacha, months. */
export const formatValue = (format, value, lookup) => {
  if (value === undefined || value === null || value === '') return '—'
  if (format === 'percent') return `${Math.round(Number(value) * 1000) / 10}%`
  if (format === 'money') return `K${Number(value).toLocaleString('en-ZM')}`
  if (format === 'months') return `${value} months`
  if (format === 'type') return lookup?.[value] || value
  return String(value)
}

/*
 * The three lists. `key` is the field that identifies a record in both places; `fields` are
 * ours, each with the source field it is read from by default (`theirs`).
 */
export const DATA_SOURCES = [
  {
    id: 'products',
    label: 'Loan products',
    noun: 'product',
    key: 'code',
    fields: [
      { key: 'code', label: 'Code', theirs: 'name', required: true },
      { key: 'name', label: 'Name', theirs: 'product_name', required: true },
      { key: 'category', label: 'Category', theirs: 'loan_category', required: true },
      { key: 'interestRate', label: 'Interest rate', theirs: 'rate_of_interest', required: true, format: 'percent' },
      { key: 'maxAmount', label: 'Largest amount', theirs: 'maximum_loan_amount', required: false, format: 'money' },
      { key: 'maxTenure', label: 'Longest tenure', theirs: 'repayment_periods', required: false, format: 'months' },
    ],
  },
  {
    id: 'collateralTypes',
    label: 'Collateral types',
    noun: 'type',
    key: 'key',
    fields: [
      { key: 'key', label: 'Key', theirs: 'security_class', required: true },
      { key: 'label', label: 'Name', theirs: 'description', required: true },
      { key: 'haircut', label: 'Haircut', theirs: 'haircut_pct', required: true, format: 'percent' },
      { key: 'ltv', label: 'Loan-to-value', theirs: 'ltv_pct', required: true, format: 'percent' },
    ],
  },
  {
    id: 'collateralItems',
    label: 'Collateral items',
    noun: 'item',
    key: 'code',
    fields: [
      { key: 'code', label: 'Code', theirs: 'item_code', required: true },
      { key: 'name', label: 'Name', theirs: 'item_name', required: true },
      { key: 'type', label: 'Type', theirs: 'security_class', required: true, format: 'type' },
    ],
  },
]

export const sourceById = (id) => DATA_SOURCES.find((source) => source.id === id)

const defaultMapping = (id) => Object.fromEntries(sourceById(id).fields.map((field) => [field.key, field.theirs]))

/** Each list's settings, as saved. */
export const MOCK_SETTINGS = {
  products: {
    kind: 'lms',
    path: '/api/resource/Loan Product',
    baseUrl: '',
    apiKeySet: false,
    recordsAt: 'data',
    schedule: 'hourly',
    onMissing: 'retire',
    mapping: defaultMapping('products'),
    lastSync: { at: minutesAgo(52), ok: true, message: '5 products read: 1 updated, 4 unchanged.' },
  },
  collateralTypes: {
    kind: 'workspace',
    path: '',
    baseUrl: '',
    apiKeySet: false,
    recordsAt: 'data',
    schedule: 'manual',
    onMissing: 'retire',
    mapping: defaultMapping('collateralTypes'),
    lastSync: null,
  },
  collateralItems: {
    kind: 'api',
    path: '',
    baseUrl: 'https://core.izyane-finance.example/api/v1/collateral-items',
    apiKeySet: true,
    recordsAt: 'items',
    schedule: 'daily',
    onMissing: 'keep',
    mapping: defaultMapping('collateralItems'),
    lastSync: { at: minutesAgo(60 * 9), ok: false, message: 'The core banking API answered 503 Service Unavailable. The list here was left as it was.' },
  },
}

const typeRecord = ({ key, label, haircut, ltv }) => ({ key, label, haircut, ltv })
const itemRecord = ({ code, name, type }) => ({ code, name, type })

/** What the workspace holds now. */
export const MOCK_CURRENT = {
  products: [
    { code: 'PL-SAL', name: 'Salary advance', category: 'Personal', interestRate: 0.05, maxAmount: 50000, maxTenure: 12 },
    { code: 'PL-VEH', name: 'Vehicle loan', category: 'Personal', interestRate: 0.045, maxAmount: 250000, maxTenure: 48 },
    { code: 'PL-EDU', name: 'School fees loan', category: 'Personal', interestRate: 0.04, maxAmount: 30000, maxTenure: 10 },
    { code: 'BL-WC', name: 'Working capital', category: 'Business', interestRate: 0.05, maxAmount: 500000, maxTenure: 12 },
    { code: 'BL-EQP', name: 'Equipment finance', category: 'Business', interestRate: 0.042, maxAmount: 750000, maxTenure: 36 },
  ],
  collateralTypes: DEFAULT_COLLATERAL_TYPES.map(typeRecord),
  collateralItems: DEFAULT_COLLATERAL_ITEMS.map(itemRecord),
}

/** What the source would answer if asked now. */
export const MOCK_INCOMING = {
  products: [
    { code: 'PL-SAL', name: 'Salary advance', category: 'Personal', interestRate: 0.045, maxAmount: 50000, maxTenure: 12 },
    { code: 'PL-VEH', name: 'Vehicle loan', category: 'Personal', interestRate: 0.045, maxAmount: 250000, maxTenure: 48 },
    { code: 'BL-WC', name: 'Working capital', category: 'Business', interestRate: 0.05, maxAmount: 500000, maxTenure: 12 },
    { code: 'BL-EQP', name: 'Equipment finance', category: 'Business', interestRate: 0.042, maxAmount: 750000, maxTenure: 36 },
    { code: 'PL-MED', name: 'Medical loan', category: 'Personal', interestRate: 0.04, maxAmount: 40000, maxTenure: 12 },
  ],
  collateralTypes: [
    ...DEFAULT_COLLATERAL_TYPES.filter((type) => type.key !== 'receivables').map((type) => typeRecord(type.key === 'land_buildings' ? { ...type, haircut: 0.25, ltv: 0.75 } : type)),
    { key: 'livestock', label: 'Livestock', haircut: 0.5, ltv: 0.5 },
  ],
  collateralItems: [
    ...DEFAULT_COLLATERAL_ITEMS.filter((item) => item.code !== 'LB-PLOT').map((item) => itemRecord(item.code === 'EQ-MCH' ? { ...item, name: 'Plant and machinery' } : item)),
    { code: 'MV-MOTO', name: 'Motorcycle', type: 'motor_vehicle' },
  ],
}

// ---------------------------------------------------------------------------
// Pure helpers (tests/dataSourcesMock.test.js).

export const CHANGES = {
  new: { label: 'New', tone: 'info' },
  changed: { label: 'Changed', tone: 'warning' },
  missing: { label: 'Not in source', tone: 'destructive' },
  same: { label: 'Unchanged', tone: 'muted' },
}

/**
 * How `incoming` differs from `current`, record by record (matched on `key`): new, changed
 * (with the fields that differ), unchanged, or missing from the source. Records already
 * switched off here are left out. Ordered: changes first, then the rest as they came.
 */
export const diffRecords = (current, incoming, key, fields) => {
  const live = current.filter((record) => !record.retired)
  const byKey = new Map(live.map((record) => [record[key], record]))
  const seen = new Set()
  const rows = incoming.map((record) => {
    seen.add(record[key])
    const before = byKey.get(record[key])
    if (!before) return { id: record[key], change: 'new', before: null, after: record, changedFields: [] }
    const changedFields = fields.map((field) => field.key).filter((field) => String(before[field] ?? '') !== String(record[field] ?? ''))
    return { id: record[key], change: changedFields.length ? 'changed' : 'same', before, after: record, changedFields }
  })
  const missing = live.filter((record) => !seen.has(record[key])).map((record) => ({ id: record[key], change: 'missing', before: record, after: null, changedFields: [] }))
  const order = { new: 0, changed: 1, missing: 2, same: 3 }
  return [...rows, ...missing].sort((a, b) => order[a.change] - order[b.change])
}

/** What a sync would do: counts, with records missing from the source retired only when the setting says so. */
export const syncSummary = (diff, onMissing) => {
  const count = (change) => diff.filter((row) => row.change === change).length
  return { added: count('new'), updated: count('changed'), retired: onMissing === 'retire' ? count('missing') : 0, kept: onMissing === 'retire' ? 0 : count('missing'), unchanged: count('same') }
}

/** One line for a sync's result. */
export const describeSummary = (summary, noun) => {
  const parts = [
    summary.added && `${summary.added} added`,
    summary.updated && `${summary.updated} updated`,
    summary.retired && `${summary.retired} switched off`,
    summary.kept && `${summary.kept} kept though gone from the source`,
  ].filter(Boolean)
  return parts.length ? `${parts.join(', ')}.` : `No changes: every ${noun} matches the source.`
}

/** The list after a sync: the source's records, then those it no longer has, switched off or kept. */
export const applySync = (current, incoming, key, onMissing) => {
  const incomingKeys = new Set(incoming.map((record) => record[key]))
  const gone = current.filter((record) => !incomingKeys.has(record[key])).map((record) => (onMissing === 'retire' ? { ...record, retired: true } : record))
  return [...incoming.map((record) => ({ ...record })), ...gone]
}

/** What a list's settings lack before it can sync, as phrases; nothing for one typed in here. */
export const settingsGaps = (settings, source) => {
  if (settings.kind === 'workspace') return []
  const gaps = []
  if (settings.kind === 'lms' && !settings.path?.trim()) gaps.push('the LMS path')
  if (settings.kind === 'api') {
    if (!/^https:\/\/\S+$/.test(settings.baseUrl || '')) gaps.push('an https address')
    if (!settings.apiKeySet && !settings.apiKey) gaps.push('an API key')
  }
  const unmapped = source.fields.filter((field) => field.required && !settings.mapping?.[field.key]?.trim())
  if (unmapped.length) gaps.push(`a source field for ${unmapped.map((field) => field.label.toLowerCase()).join(', ')}`)
  return gaps
}
