import { and, inArray, notInArray, sql } from 'drizzle-orm'
import { requireUser } from '../_lib/rbac.js'
import { features } from '../_lib/features.js'
import { getDb, schema } from '../_lib/db/client.js'
import { fail, text } from '../_lib/http.js'
import { recordAudit } from '../_lib/audit.js'
import { getPublicSetting, getSetting, setSetting, SETTING_DEFAULTS } from '../_lib/settings.js'
import { describeLms, getLms } from '../_lib/lms/index.js'
import { createFrappeLms } from '../_lib/lms/frappe.js'
import { CrbError, crbProviderFor, describeCrb, product109ConfigFrom, refreshCrb, resolveCrb } from '../_lib/crb/index.js'
import { describeAi, testAiService } from '../_lib/ai/index.js'
import { parseServiceAccount } from '../_lib/ai/cloud/google.js'
import { AI_CONNECTIONS, AI_FIELDS, AI_MODEL_PROVIDERS, OCR_ENGINES } from '../../src/config/aiProviders.js'
import { getSms, toZambianE164 } from '../_lib/sms.js'
import { LEGAL_KINDS, discardLegalDraft, getDraftLegal, getPublishedLegal, isPlaceholder, legalHistory, publishLegalDraft, saveLegalDraft } from '../_lib/legal.js'
import { listRoles } from '../_lib/roles.js'
import { validateStagesConfig } from '../_lib/stages.js'
import { clearTwoFactorCache } from '../_lib/auth/twoFactor.js'
import { brandName } from '../_lib/branding.js'
import { regenerateLegacyWorkflow } from '../_lib/workflowVersions.js'
import { validateDocumentKinds } from '../_lib/templates.js'
import { createZraClient, missingZraConfig, readZraConfig, ZraError } from '../_lib/zra/client.js'
import { getZraConfig } from '../_lib/zra/config.js'

const LEGACY_WORKFLOW_KEYS = ['workflow', 'offers', 'stages', 'lms']
import { BRAND_NAME_MAX } from '../../src/config/branding.js'
import { APPLICANT_FORMS, BUILT_IN_PRODUCT_IDS, DOCUMENT_CATALOGUE, INTEREST_TYPES, LOAN_PURPOSES, LOAN_TYPE_KEY_PATTERN, OTHER_PURPOSE, OTHER_PURPOSE_MAX, PRODUCT_ID_PATTERN, STANDARD_PRODUCTS, buildLoanTypes, buildProducts, defaultDocuments, liveProducts, subcategoryOf } from '../../src/config/loanProducts.js'
import { COLLATERAL_CODE_PATTERN, COLLATERAL_REQUIREMENTS, buildCollateralCatalog } from '../../src/config/collateral.js'
import { GUARANTOR_REQUIREMENTS } from '../../src/config/guarantors.js'
import { PARTNER_ID_PATTERN } from '../../src/config/partners.js'
import { BRANCH_ID_PATTERN } from '../../src/config/branches.js'
import { AUTH_TYPES, CONTACT_TARGETS, FORM_TARGETS, KYC_ID_TYPES, KYC_PRESETS, LOOKUP_LIMIT_RANGE, OTHER_CONTACT_POLICIES, TIDY_UPS } from '../../src/config/kyc.js'
import { KycConfigError, clearKycTokenCache, kycLookup, redactRaw, requestUrl } from '../_lib/kyc/client.js'
import { isHexColour, normaliseTheme } from '../../src/config/theme.js'

/*
 * Settings → everything an administrator configures in the workspace. Each key is
 * validated here before it is stored; credentials are encrypted by settings.js.
 */

const CRB_PROVIDERS = ['environment', 'none', 'demo', 'product109']

const number =(value, { min = -Infinity, max = Infinity, integer = false, label }) => {
  const parsed = Number(value)
  if (!Number.isFinite(parsed) || parsed < min || parsed > max || (integer && !Number.isInteger(parsed))) {
    throw new Error(`${label} must be ${integer ? 'a whole number' : 'a number'}${Number.isFinite(min) ? ` from ${min}` : ''}${Number.isFinite(max) ? ` to ${max}` : ''}.`)
  }
  return parsed
}

const optionalDays = (value, label) => (value === null || value === '' || value === undefined ? null : number(value, { min: 1, max: 3650, integer: true, label }))

const validatePricing = (id, value, label = id === 'personal' ? 'Personal loan' : 'Business loan') => {
  const pricing = {
    enabled: Boolean(value.enabled),
    minAmount: number(value.minAmount, { min: 1, label: `${label}: minimum amount` }),
    maxAmount: number(value.maxAmount, { min: 1, label: `${label}: maximum amount` }),
    exampleAmount: number(value.exampleAmount, { min: 1, label: `${label}: example amount` }),
    minTenure: number(value.minTenure, { min: 1, max: 360, integer: true, label: `${label}: shortest tenure` }),
    maxTenure: number(value.maxTenure, { min: 1, max: 360, integer: true, label: `${label}: longest tenure` }),
    defaultTenure: number(value.defaultTenure, { min: 1, max: 360, integer: true, label: `${label}: default tenure` }),
    interestRate: number(value.interestRate, { min: 0, max: 1, label: `${label}: interest rate` }),
    interestBasis: value.interestBasis === 'month' ? 'month' : 'loan',
    facilityFee: number(value.facilityFee, { min: 0, label: `${label}: facility fee` }),
    facilityFeeType: value.facilityFeeType === 'percent' ? 'percent' : 'fixed',
  }
  if (pricing.minAmount > pricing.maxAmount) throw new Error(`${label}: the minimum amount is above the maximum.`)
  if (pricing.minTenure > pricing.maxTenure) throw new Error(`${label}: the shortest tenure is above the longest.`)
  if (pricing.defaultTenure < pricing.minTenure || pricing.defaultTenure > pricing.maxTenure) throw new Error(`${label}: the default tenure must be within the tenure range.`)
  if (pricing.exampleAmount < pricing.minAmount || pricing.exampleAmount > pricing.maxAmount) throw new Error(`${label}: the example amount must be within the amount range.`)
  if (pricing.facilityFeeType === 'percent' && pricing.facilityFee > 1) throw new Error(`${label}: a percentage fee is a fraction, e.g. 0.02 for 2%.`)
  return pricing
}

const CUSTOM_DOCUMENT_SLOT = /^custom\.[a-z0-9-]{2,40}$/

/** A product's document list: catalogue documents of its form, or its own (custom.*), each once. */
const validateProductDocuments = (form, value, label) => {
  const catalogue = Object.fromEntries(DOCUMENT_CATALOGUE[form].map((entry) => [entry.slot, entry]))
  const seen = new Set()
  const documents = (Array.isArray(value) ? value : []).slice(0, 30).map((entry) => {
    const slot = text(entry?.slot, 50)
    const known = catalogue[slot]
    if (!known && !CUSTOM_DOCUMENT_SLOT.test(slot)) throw new Error(`${label}: unknown document "${slot}".`)
    if (seen.has(slot)) throw new Error(`${label}: "${known?.label || slot}" is listed twice.`)
    seen.add(slot)
    const name = text(entry.label, 80) || known?.label
    if (!name) throw new Error(`${label}: every document needs a name.`)
    return { slot, label: name, docType: known ? known.docType : 'custom', description: text(entry.description, 300), required: Boolean(entry.required) }
  })
  return documents
}

/** One product, built-in or added: its words, form, pricing, documents and collateral rules. */
const validateProduct = (id, value, current, collateralTypes, loanTypes, partners = []) => {
  const builtIn = BUILT_IN_PRODUCT_IDS.includes(id)
  const form = builtIn ? id : current?.form || STANDARD_PRODUCTS[id]?.form || value.form
  if (!APPLICANT_FORMS[form]) throw new Error(`Choose the application form "${text(value.name, 80) || id}" uses.`)
  const name = text(value.name, 80)
  if (name.length < 3) throw new Error('Every loan product needs a name of at least 3 characters.')
  const label = name
  // The loan type it belongs to: one that uses the same application form.
  const loanTypeKey = value.loanType ?? current?.loanType ?? STANDARD_PRODUCTS[id]?.loanType ?? form
  const loanType = loanTypes.find((type) => type.key === loanTypeKey)
  if (!loanType) throw new Error(`${label}: choose the loan category it belongs to.`)
  if (loanType.form !== form) throw new Error(`${label} uses the ${APPLICANT_FORMS[form].label.toLowerCase()} form, so it can only belong to a loan category that uses that form.`)
  // Its sub category in that loan category: one the category has, else (left unchosen) its first.
  // Moved to another category, a sub category it doesn't have gives way to that category's first.
  const moved = loanType.key !== (current?.loanType ?? STANDARD_PRODUCTS[id]?.loanType ?? form)
  const hasSub = (key) => loanType.subcategories.some((entry) => entry.key === key)
  const subcategoryKey = value.subcategory ?? (moved ? null : current?.subcategory ?? STANDARD_PRODUCTS[id]?.subcategory) ?? null
  if (value.subcategory && !moved && !hasSub(value.subcategory)) throw new Error(`${label}: choose one of the sub categories of ${loanType.label}.`)
  const subcategory = subcategoryOf({ loanType: loanType.key, subcategory: subcategoryKey }, loanTypes).key
  const requirement = Object.keys(COLLATERAL_REQUIREMENTS).includes(value.collateral?.requirement) ? value.collateral.requirement : 'none'
  const known = new Set(collateralTypes.map((type) => type.key))
  return {
    ...validatePricing(id, value, label),
    form,
    loanType: loanType.key,
    subcategory,
    name,
    // What it's for (LOAN_PURPOSES of its form, or 'other' with its own wording), or null for
    // general purpose; the interest type it is sold as.
    ...purposeFields(value, form, label),
    interestType: INTEREST_TYPES[value.interestType] ? value.interestType : 'fixed',
    preApproval: preApprovalFields(value, form, label, partners),
    // Whether applicants name guarantors (src/config/guarantors.js).
    guarantors: { requirement: GUARANTOR_REQUIREMENTS[value.guarantors?.requirement] ? value.guarantors.requirement : 'none' },
    // Who qualifies (src/config/eligibility.js).
    eligibility: {
      minIncome:
        value.eligibility?.minIncome === null || value.eligibility?.minIncome === '' || value.eligibility?.minIncome === undefined
          ? null
          : number(value.eligibility.minIncome, { min: 0, label: `${label}: the minimum ${form === 'personal' ? 'net pay' : 'monthly revenue'}` }) || null,
      repaymentShare: number(value.eligibility?.repaymentShare ?? (form === 'personal' ? 0.4 : 0.3), { min: 0.05, max: 1, label: `${label}: the share of income for repayments` }),
    },
    tagline: text(value.tagline, 120),
    description: text(value.description, 600),
    // Left out of the request: kept as they are (or the form's usual ones), never emptied by omission.
    documents: value.documents === undefined ? current?.documents || defaultDocuments(form) : validateProductDocuments(form, value.documents, label),
    collateral: {
      requirement,
      types: (Array.isArray(value.collateral?.types) ? value.collateral.types : []).filter((key, index, list) => known.has(key) && list.indexOf(key) === index),
      requiredFrom: requirement === 'amount' ? number(value.collateral?.requiredFrom, { min: 1, label: `${label}: the amount collateral is required from` }) : null,
      mustCover: ['required', 'amount'].includes(requirement) && Boolean(value.collateral?.mustCover),
    },
    // Added products keep the time they were made, which orders them after the built-in ones.
    ...(builtIn ? {} : { createdAt: current?.createdAt || STANDARD_PRODUCTS[id]?.createdAt || new Date().toISOString() }),
  }
}

/**
 * Pre-approval for one MoU partner's employees (src/config/partners.js): personal-loan
 * products only, with a partner that exists, and an optional limit within the product's.
 */
const preApprovalFields = (value, form, label, partners) => {
  const input = value.preApproval || {}
  if (!input.enabled) return { enabled: false, partnerId: null, maxAmount: null }
  if (form !== 'personal') throw new Error(`${label}: only personal loans can be pre-approved for a partner's employees.`)
  const partner = partners.find((entry) => entry.id === input.partnerId)
  if (!partner) throw new Error(`${label}: choose the partner whose employees it is pre-approved for.`)
  const maxAmount = input.maxAmount === null || input.maxAmount === '' || input.maxAmount === undefined ? null : number(input.maxAmount, { min: 1, label: `${label}: the pre-approved limit` })
  const minAmount = Number(value.minAmount)
  const productMax = Number(value.maxAmount)
  if (maxAmount !== null && (maxAmount < minAmount || maxAmount > productMax)) {
    throw new Error(`${label}: the pre-approved limit must be between K${minAmount.toLocaleString()} and K${productMax.toLocaleString()}.`)
  }
  return { enabled: true, partnerId: partner.id, maxAmount }
}

/**
 * MoU partners (Settings → Partners). Each partner keeps its staff list's details, which
 * only its upload sets; one left out is removed, which is refused while a product still
 * names it.
 */
const validatePartners = async (value) => {
  const stored = (await getSetting('partners')).list || []
  const products = buildProducts(await getSetting('products'))
  const ids = new Set()
  const list = (Array.isArray(value?.list) ? value.list : []).slice(0, 100).map((entry) => {
    const name = text(entry?.name, 80)
    if (name.length < 2) throw new Error('Every partner needs a name.')
    const id = text(entry.id, 40) || name.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 40)
    if (!PARTNER_ID_PATTERN.test(id)) throw new Error(`${name}: the partner id can only use lower-case letters, numbers and dashes.`)
    if (ids.has(id)) throw new Error(`The partner "${name}" is listed twice.`)
    ids.add(id)
    const mouReference = text(entry.mouReference, 60)
    if (!mouReference) throw new Error(`${name}: give the MoU reference.`)
    const mouEndsOn = text(entry.mouEndsOn, 10)
    if (!/^\d{4}-\d{2}-\d{2}$/.test(mouEndsOn) || Number.isNaN(Date.parse(mouEndsOn))) throw new Error(`${name}: give the date the MoU ends.`)
    const current = stored.find((partner) => partner.id === id)
    return { id, name, mouReference, mouEndsOn, active: entry.active !== false, staffList: current?.staffList || { version: 0, uploadedAt: null, uploadedByName: null, count: 0 } }
  })
  for (const partner of stored) {
    if (ids.has(partner.id)) continue
    const using = products.find((product) => !product.deleted && product.preApproval?.enabled && product.preApproval.partnerId === partner.id)
    if (using) throw new Error(`${partner.name} is still set on the loan product “${using.name}”. Turn its pre-approval off first.`)
  }
  return { list }
}

/**
 * Branches (Branches page). A branch that staff or cases still reference can be
 * retired (active: false) but not removed.
 */
const validateBranches = async (value) => {
  const stored = (await getSetting('branches')).list || []
  const ids = new Set()
  const list = (Array.isArray(value?.list) ? value.list : []).slice(0, 200).map((entry) => {
    const name = text(entry?.name, 80)
    if (name.length < 2) throw new Error('Every branch needs a name.')
    const id = text(entry.id, 40) || name.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 40)
    if (!BRANCH_ID_PATTERN.test(id)) throw new Error(`${name}: the branch id can only use lower-case letters, numbers and dashes.`)
    // "none" stands for cases with no branch (Branches page, Applications filter).
    if (id === 'none') throw new Error(`${name}: "none" is reserved. Choose another name or id.`)
    if (ids.has(id)) throw new Error(`The branch "${name}" is listed twice.`)
    ids.add(id)
    return { id, name, town: text(entry.town, 80), phone: text(entry.phone, 30), active: entry.active !== false }
  })
  const removed = stored.filter((branch) => !ids.has(branch.id))
  if (removed.length) {
    const db = await getDb()
    const removedIds = removed.map((branch) => branch.id)
    // Disabled (and deleted) accounts don't hold a branch in use.
    const [staff] = await db
      .select({ id: schema.users.id })
      .from(schema.users)
      .where(and(inArray(schema.users.branchId, removedIds), notInArray(schema.users.status, ['disabled', 'deleted'])))
      .limit(1)
    const [cases] = await db.select({ id: schema.applications.id }).from(schema.applications).where(inArray(schema.applications.branchId, removedIds)).limit(1)
    if (staff || cases) throw new Error('A branch that staff or applications still use can’t be removed. Retire it instead.')
  }
  return { list }
}

/** A product's purpose: a listed one, 'other' with the admin's own wording, or general (null). */
const purposeFields = (value, form, label) => {
  if (value.purpose === OTHER_PURPOSE) {
    const customPurpose = text(value.customPurpose, OTHER_PURPOSE_MAX)
    if (!customPurpose) throw new Error(`${label}: say what the loan is for, or choose one of the listed purposes.`)
    return { purpose: OTHER_PURPOSE, customPurpose }
  }
  return { purpose: LOAN_PURPOSES[form].some((entry) => entry.key === value.purpose) ? value.purpose : null, customPurpose: '' }
}

const validateProducts = async (value) => {
  const stored = await getSetting('products')
  const { types } = buildCollateralCatalog(await getSetting('collateral'))
  const loanTypes = buildLoanTypes(await getSetting('loanTypes'))
  const partners = (await getSetting('partners')).list || []
  const products = {}
  for (const [id, entry] of Object.entries(value || {})) {
    if (!BUILT_IN_PRODUCT_IDS.includes(id) && !PRODUCT_ID_PATTERN.test(id)) throw new Error(`"${id}" can’t be a product id: use lower-case letters, numbers and dashes.`)
    if (id.startsWith('match-')) throw new Error(`Product ids can’t start with "match-": it is kept for “we’ll match you” applications.`)
    if (stored[id]?.deleted) throw new Error(`The product "${id}" was deleted. Give a new product another id.`)
    products[id] = validateProduct(id, entry || {}, stored[id], types, loanTypes, partners)
  }
  if (!buildProducts({ ...stored, ...products }).some((product) => product.enabled)) throw new Error('Keep at least one loan product switched on.')
  return products
}

/**
 * The loan categories and their sub categories. A category keeps the application form it was
 * made with; one left out is deleted, which is refused while any product (on or off) still
 * belongs to it. The same goes for a sub category, and every category keeps at least one.
 */
const validateLoanTypes = async (value) => {
  const stored = buildLoanTypes(await getSetting('loanTypes'))
  const products = liveProducts(buildProducts(await getSetting('products')))
  const keys = new Set()
  const types = (Array.isArray(value?.types) ? value.types : []).slice(0, 30).map((entry) => {
    const key = text(entry?.key, 40)
    if (!LOAN_TYPE_KEY_PATTERN.test(key)) throw new Error(`"${key}" can’t be a loan category key: use lower-case letters, numbers and dashes.`)
    if (keys.has(key)) throw new Error(`The loan category "${key}" is listed twice.`)
    keys.add(key)
    const label = text(entry.label, 60)
    if (label.length < 2) throw new Error('Every loan category needs a name.')
    const existing = stored.find((type) => type.key === key)
    const form = existing ? existing.form : entry.form
    if (!APPLICANT_FORMS[form]) throw new Error(`Choose the application form “${label}” uses.`)
    const subKeys = new Set()
    // Left out of the request: kept as they are (a new category: the default ones), never emptied by omission.
    const given = Array.isArray(entry.subcategories) ? entry.subcategories : existing?.subcategories || buildLoanTypes({ types: [{ key, label, form }] })[0].subcategories
    const subcategories = given.slice(0, 20).map((sub) => {
      const subKey = text(sub?.key, 40)
      if (!LOAN_TYPE_KEY_PATTERN.test(subKey)) throw new Error(`"${subKey}" can’t be a sub category key: use lower-case letters, numbers and dashes.`)
      if (subKeys.has(subKey)) throw new Error(`${label}: the sub category "${subKey}" is listed twice.`)
      subKeys.add(subKey)
      const subLabel = text(sub.label, 60)
      if (subLabel.length < 2) throw new Error(`${label}: every sub category needs a name.`)
      return { key: subKey, label: subLabel, description: text(sub.description, 300) }
    })
    if (!subcategories.length) throw new Error(`${label}: keep at least one sub category.`)
    if (existing) {
      for (const sub of existing.subcategories) {
        if (subKeys.has(sub.key)) continue
        const count = products.filter((product) => product.loanType === key && subcategoryOf(product, stored)?.key === sub.key).length
        if (count) throw new Error(`“${sub.label}” still has ${count} ${count === 1 ? 'product' : 'products'}. Move ${count === 1 ? 'it' : 'them'} to another sub category first.`)
      }
    }
    return { key, label, description: text(entry.description, 300), form, subcategories }
  })
  if (!types.length) throw new Error('Keep at least one loan category.')
  for (const type of stored) {
    if (keys.has(type.key)) continue
    const count = products.filter((product) => product.loanType === type.key).length
    if (count) throw new Error(`“${type.label}” still has ${count} ${count === 1 ? 'product' : 'products'}. Move ${count === 1 ? 'it' : 'them'} to another loan category first.`)
  }
  return { types }
}

/** How many applications were made under a product (a built-in one: also those from before products, by their form). */
const applicationsUnder = async (id) => {
  const db = await getDb()
  const { applications } = schema
  const own = sql`${applications.productId} = ${id}`
  const [{ count }] = await db
    .select({ count: sql`count(*)::int` })
    .from(applications)
    .where(BUILT_IN_PRODUCT_IDS.includes(id) ? sql`(${own} or (${applications.productId} is null and ${applications.loanType} = ${id}))` : own)
  return count
}

/**
 * Deletes a loan product. One no application was made under is removed for good; one with
 * applications is kept for them (their documents, pricing and name still read) but leaves
 * every list and can never be offered again. At least one product must stay switched on.
 */
const deleteProduct = async (req, res, { params }) => {
  const actor = await requireUser(req, { permission: 'settings.manage' })
  const stored = await getSetting('products')
  const product = liveProducts(buildProducts(stored)).find((entry) => entry.id === params.id)
  if (!product) fail(404, 'That loan product doesn’t exist.', 'not_found')
  const used = await applicationsUnder(product.id)
  const next = used ? { ...(stored[product.id] || {}), deleted: true, enabled: false } : null
  if (!buildProducts({ ...stored, [product.id]: next }).some((entry) => entry.enabled)) fail(400, 'Keep at least one loan product switched on. Switch another on before deleting this one.', 'invalid_input')
  const saved = await setSetting('products', { [product.id]: next }, actor)
  await recordAudit({ req, actor, action: 'settings.product_deleted', entityType: 'setting', entityId: 'products', detail: { id: product.id, name: product.name, applications: used, kept: Boolean(used) } })
  return { products: saved, kept: Boolean(used), applications: used }
}

/** Whether any application pledged collateral matching this ({ type } or { code }). */
const collateralInUse = async (match) => {
  const db = await getDb()
  const [row] = await db
    .select({ id: schema.applications.id })
    .from(schema.applications)
    .where(sql`${schema.applications.data} -> 'collateral' -> 'items' @> ${JSON.stringify([match])}::jsonb`)
    .limit(1)
  return Boolean(row)
}

// A haircut or loan-to-value as a fraction (the screen sends 30% as 0.3); said back in percent.
const share = (value, label, { min, max }) => {
  const parsed = Number(value)
  if (value === '' || value === null || !Number.isFinite(parsed) || parsed < min || parsed > max) throw new Error(`${label} must be from ${Math.round(min * 100)}% to ${Math.round(max * 100)}%.`)
  return parsed
}

/**
 * The collateral types and items. One left out is deleted, unless applications already
 * name it: then it is switched off, so they still read. A type can't go while items use it.
 */
const validateCollateral = async (value) => {
  const stored = buildCollateralCatalog(await getSetting('collateral'))
  const typeKeys = new Set()
  const types = (Array.isArray(value?.types) ? value.types : []).slice(0, 40).map((entry) => {
    const key = text(entry?.key, 40)
    if (!/^[a-z][a-z0-9_]{1,39}$/.test(key)) throw new Error(`"${key}" can’t be a collateral type key: use lower-case letters, numbers and underscores.`)
    if (typeKeys.has(key)) throw new Error(`The collateral type "${key}" is listed twice.`)
    typeKeys.add(key)
    const label = text(entry.label, 60)
    if (label.length < 2) throw new Error('Every collateral type needs a name.')
    return {
      key,
      label,
      haircut: share(entry.haircut, `${label}: the haircut`, { min: 0, max: 0.99 }),
      ltv: share(entry.ltv, `${label}: the loan-to-value ratio`, { min: 0.01, max: 1 }),
      retired: Boolean(entry.retired),
    }
  })
  for (const type of stored.types) {
    if (typeKeys.has(type.key) || !(await collateralInUse({ type: type.key }))) continue
    types.push({ ...type, retired: true })
    typeKeys.add(type.key)
  }
  if (!types.some((type) => !type.retired)) throw new Error('Keep at least one collateral type active.')

  const codes = new Set()
  const items = (Array.isArray(value?.items) ? value.items : stored.items).slice(0, 200).map((entry) => {
    const code = text(entry?.code, 20).toUpperCase()
    if (!COLLATERAL_CODE_PATTERN.test(code)) throw new Error(`"${code}" can’t be a collateral code: use 2 to 20 capital letters, numbers and dashes.`)
    if (codes.has(code)) throw new Error(`The collateral code "${code}" is used twice.`)
    codes.add(code)
    const name = text(entry.name, 80)
    if (name.length < 2) throw new Error(`Collateral ${code} needs a name.`)
    if (!typeKeys.has(entry.type)) {
      const deleted = stored.types.find((type) => type.key === entry.type)
      throw new Error(deleted ? `${code} still uses the type “${deleted.label}”. Move it to another type, or delete it, first.` : `Choose a collateral type for ${code}.`)
    }
    return { code, type: entry.type, name, retired: Boolean(entry.retired) }
  })
  for (const item of stored.items) if (!codes.has(item.code) && typeKeys.has(item.type) && (await collateralInUse({ code: item.code }))) items.push({ ...item, retired: true })
  return { types, items }
}

// A single leading slash: "//host/…" is a protocol-relative URL and would leave the LMS host.
const path = (value, label) => {
  const cleaned = text(value, 300)
  if (!cleaned.startsWith('/') || cleaned.startsWith('//') || cleaned.includes('\\')) throw new Error(`${label} must be a path starting with /.`)
  return cleaned
}

// Model ids go into request paths and bodies; blank means the default.
const modelName = (value, label) => {
  const cleaned = text(value, 200)
  if (cleaned && !/^[\w.:/@-]+$/.test(cleaned)) throw new Error(`${label} should be a model id such as gemini-3.8-flash or mistral-small-latest.`)
  return cleaned
}

const AI_FIELD_LABELS = Object.fromEntries(AI_CONNECTIONS.flatMap((connection) => connection.fields.map((field) => [field.key, `${connection.label}: ${field.label}`])))

/** One AI connection field (src/config/aiProviders.js). Secrets: null clears, blank keeps. */
const aiField = (field, raw) => {
  const label = AI_FIELD_LABELS[field.key]
  if (field.secret && raw === null) return null
  if (field.kind === 'json') {
    const cleaned = String(raw ?? '').trim()
    if (cleaned.length > 20000) throw new Error(`${label} is too long to be a service account key.`)
    if (cleaned) parseServiceAccount(cleaned)
    return cleaned
  }
  if (field.secret) return text(raw, 500)
  if (field.kind === 'model') return modelName(raw, label)
  if (field.kind === 'url') {
    const cleaned = text(raw, 300).replace(/\/+$/, '')
    if (cleaned && !/^https:\/\/[^\s]+$/i.test(cleaned) && !(field.allowHttp && /^http:\/\/[^\s]+$/i.test(cleaned))) {
      throw new Error(`${label} must start with https://${field.allowHttp ? ' (or http:// on your own network)' : ''}.`)
    }
    return cleaned
  }
  return text(raw, 200)
}

const aiFieldValues = (value, { onlyPresent = false } = {}) =>
  Object.fromEntries(AI_FIELDS.filter((field) => !onlyPresent || value[field.key]).map((field) => [field.key, aiField(field, value[field.key])]))

/**
 * Settings → Customer records: the connection, three lookups, how to read the answer, the
 * field mappings and what an applicant who confirms another contact gets (src/config/kyc.js).
 * Secrets left blank keep what is stored (setSetting).
 */
const lookupLimit = (entry, fallback) => {
  const number = Math.round(Number(entry))
  if (entry === undefined || entry === null || entry === '') return fallback
  if (!Number.isFinite(number) || number < LOOKUP_LIMIT_RANGE.min || number > LOOKUP_LIMIT_RANGE.max) {
    throw new Error(`Lookup limits must be between ${LOOKUP_LIMIT_RANGE.min} and ${LOOKUP_LIMIT_RANGE.max} an hour.`)
  }
  return number
}

const validateKyc = (value) => {
  const line = (entry, max = 300) => String(entry ?? '').trim().slice(0, max)
  const enabled = Boolean(value.enabled)
  const baseUrl = line(value.baseUrl, 500)
  if (baseUrl) {
    try {
      requestUrl({ baseUrl }, '', '')
    } catch (error) {
      throw new Error(error instanceof KycConfigError ? error.message : 'The base URL isn’t a valid address.')
    }
  }
  const authType = Object.hasOwn(AUTH_TYPES, value.authType) ? value.authType : 'none'
  const lookups = Object.fromEntries(
    Object.keys(KYC_ID_TYPES).map((type) => {
      const entry = value.lookups?.[type] || {}
      const path = line(entry.path, 500)
      if (entry.enabled && !path.includes('{id}')) throw new Error(`The ${KYC_ID_TYPES[type].label} lookup must put {id} where the number goes.`)
      return [type, { enabled: Boolean(entry.enabled), method: entry.method === 'POST' ? 'POST' : 'GET', path, body: String(entry.body ?? '').slice(0, 2000) }]
    })
  )
  if (enabled && !baseUrl) throw new Error('Enter the platform’s base URL.')
  if (enabled && !Object.values(lookups).some((entry) => entry.enabled)) throw new Error('Turn on at least one lookup.')
  const mapping = (rows, form) =>
    (Array.isArray(rows) ? rows : []).slice(0, 60).flatMap((row) => {
      const field = String(row?.field || '')
      const path = line(row?.path, 200)
      if (!field || !path) return []
      if (!Object.hasOwn(FORM_TARGETS[form], field) && !Object.hasOwn(CONTACT_TARGETS, field)) throw new Error(`Unknown form field: ${field}.`)
      return [{ field, path, tidy: Object.hasOwn(TIDY_UPS, row.tidy) ? row.tidy : 'none' }]
    })
  const policy = Object.hasOwn(OTHER_CONTACT_POLICIES, value.otherContact?.policy) ? value.otherContact.policy : 'none'
  const allFields = new Set([...Object.keys(FORM_TARGETS.personal), ...Object.keys(FORM_TARGETS.business)])
  return {
    enabled,
    preset: Object.hasOwn(KYC_PRESETS, value.preset) ? value.preset : 'custom',
    baseUrl,
    timeoutSeconds: Math.min(Math.max(Math.round(Number(value.timeoutSeconds) || 10), 1), 60),
    authType,
    apiKeyHeader: line(value.apiKeyHeader, 100) || 'X-API-Key',
    apiKey: value.apiKey === null ? null : line(value.apiKey, 1000),
    bearerToken: value.bearerToken === null ? null : line(value.bearerToken, 4000),
    username: line(value.username, 200),
    password: value.password === null ? null : line(value.password, 1000),
    tokenUrl: line(value.tokenUrl, 500),
    clientId: line(value.clientId, 300),
    clientSecret: value.clientSecret === null ? null : line(value.clientSecret, 1000),
    scope: line(value.scope, 300),
    headers: (Array.isArray(value.headers) ? value.headers : [])
      .slice(0, 10)
      .map((header) => ({ name: line(header?.name, 100), value: line(header?.value, 1000) }))
      .filter((header) => /^[A-Za-z0-9-]+$/.test(header.name)),
    lookups,
    foundPath: line(value.foundPath, 200),
    foundValue: line(value.foundValue, 200),
    recordPath: line(value.recordPath, 200),
    mappings: { personal: mapping(value.mappings?.personal, 'personal'), business: mapping(value.mappings?.business, 'business') },
    limits: {
      perIdPerHour: lookupLimit(value.limits?.perIdPerHour, 5),
      perIpPerHour: lookupLimit(value.limits?.perIpPerHour, 20),
    },
    otherContact: { policy, fields: policy === 'fields' ? (Array.isArray(value.otherContact?.fields) ? value.otherContact.fields : []).filter((field) => allFields.has(field)) : [] },
  }
}

const VALIDATORS = {
  kyc: validateKyc,
  // The name only: the logo is set by its own upload endpoint (branding.js), never from a
  // body here, which could otherwise point it at any stored file.
  // Each panel of Settings → Branding (name, letterhead, theme) saves only its own fields;
  // those it leaves out keep their saved values.
  branding: (value) => {
    const next = {}
    if (value.name !== undefined) {
      next.name = text(value.name, BRAND_NAME_MAX).replace(/\s+/g, ' ')
      if (next.name.length < 2) throw new Error('Give the product a name of at least two characters.')
    }
    if (value.email !== undefined) {
      next.email = text(value.email, 120)
      if (next.email && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(next.email)) throw new Error('The letterhead email address doesn’t look right.')
    }
    for (const [key, max] of [['address', 200], ['phone', 40], ['website', 120]]) if (value[key] !== undefined) next[key] = text(value[key], max)
    if (value.colour !== undefined && !isHexColour(String(value.colour).trim())) throw new Error('Give the accent colour as a hex value, like #1b4f72.')
    // The theme: unknown choices fall back to the defaults rather than failing.
    const theme = normaliseTheme(value)
    for (const key of ['colour', 'sidebar', 'radius', 'font']) if (value[key] !== undefined) next[key] = theme[key]
    return next
  },
  lms: (value) => {
    if (!['submit', 'approval'].includes(value.syncOn)) throw new Error('Choose when to send applications to the LMS.')
    return { syncOn: value.syncOn, sendPrescreen: Boolean(value.sendPrescreen) }
  },
  lmsConnection: (value) => {
    const baseUrl = text(value.baseUrl, 300).replace(/\/+$/, '')
    if (value.enabled && !/^https:\/\/[^\s]+$/i.test(baseUrl) && !/^http:\/\/(localhost|127\.0\.0\.1)(:\d+)?/.test(baseUrl)) {
      throw new Error('The LMS address must start with https:// (http:// only for localhost).')
    }
    const methods = value.methods || {}
    return {
      enabled: Boolean(value.enabled),
      provider: 'frappe',
      baseUrl,
      authMethod: value.authMethod === 'password' ? 'password' : 'token',
      apiKey: text(value.apiKey, 200),
      apiSecret: value.apiSecret === null ? null : text(value.apiSecret, 500),
      username: text(value.username, 200),
      password: value.password === null ? null : String(value.password || '').slice(0, 500),
      methods: {
        login: path(methods.login, 'The login method'),
        upload: path(methods.upload, 'The upload method'),
        create: path(methods.create, 'The create-application method'),
        byEmail: path(methods.byEmail, 'The find-by-email method'),
      },
      referenceField: text(value.referenceField, 100),
      statusField: text(value.statusField, 100) || 'status',
      disbursedStatuses: (Array.isArray(value.disbursedStatuses) ? value.disbursedStatuses : String(value.disbursedStatuses || '').split(','))
        .map((entry) => text(entry, 60))
        .filter(Boolean),
      timeoutSeconds: number(value.timeoutSeconds, { min: 5, max: 300, integer: true, label: 'The timeout' }),
      sendSecurity: Boolean(value.sendSecurity),
    }
  },
  zra: (value) => {
    const baseUrl = text(value.baseUrl, 300).replace(/\/+$/, '')
    if (baseUrl) {
      let url
      try {
        url = new URL(baseUrl)
      } catch {
        throw new Error('The ZRA address must be a valid HTTPS origin.')
      }
      if (url.protocol !== 'https:' || url.username || url.password || url.pathname !== '/' || url.search || url.hash) {
        throw new Error('The ZRA address must be an HTTPS origin without a path or credentials.')
      }
    }
    return {
      enabled: Boolean(value.enabled),
      baseUrl,
      apiKey: value.apiKey === null ? null : text(value.apiKey, 500),
      username: value.username === null ? null : text(value.username, 200),
      password: value.password === null ? null : String(value.password || '').slice(0, 500),
      timeoutSeconds: number(value.timeoutSeconds, { min: 5, max: 120, integer: true, label: 'The ZRA timeout' }),
    }
  },
  crb: (value) => {
    const provider = CRB_PROVIDERS.includes(value.provider) ? value.provider : 'environment'
    const wsdlUrl = text(value.wsdlUrl, 500)
    if (wsdlUrl) {
      let url
      try {
        url = new URL(wsdlUrl)
      } catch {
        throw new Error('The WSDL address must be a valid HTTPS address.')
      }
      // Plain HTTP only to this machine, as the adapter allows (a local stand-in).
      const local = ['localhost', '127.0.0.1', '[::1]'].includes(url.hostname)
      if (!(url.protocol === 'https:' || (local && url.protocol === 'http:')) || url.username || url.password) {
        throw new Error('The WSDL address must use HTTPS and carry no credentials.')
      }
    }
    const testIdentity = text(value.testIdentity, 200)
    if (testIdentity && testIdentity.split('|').map((part) => part.trim()).filter(Boolean).length !== 3) {
      throw new Error('The bureau test identity must be "NRC|other names|surname".')
    }
    // Passwords are kept as typed: spaces may be part of them.
    const secret = (field) => (value[field] === null ? null : String(value[field] || '').slice(0, 500))
    return {
      provider,
      wsdlUrl,
      transportUsername: text(value.transportUsername, 200),
      transportPassword: secret('transportPassword'),
      messageUsername: text(value.messageUsername, 200),
      messagePassword: secret('messagePassword'),
      code: text(value.code, 100),
      infinityCode: text(value.infinityCode, 100),
      reportReason: number(value.reportReason, { min: 1, max: 99, integer: true, label: 'The report reason' }),
      reportSector: number(value.reportSector, { min: 1, max: 99, integer: true, label: 'The report sector' }),
      timeoutSeconds: number(value.timeoutSeconds, { min: 5, max: 120, integer: true, label: 'The bureau timeout' }),
      testIdentity,
      autoPull: value.autoPull !== false,
      askConsent: Boolean(value.askConsent),
    }
  },
  workflow: (value) => ({
    requireSecondApproval: Boolean(value.requireSecondApproval),
    requireLegalReview: value.requireLegalReview !== false,
    requireValuation: value.requireValuation !== false,
    slaDays: number(value.slaDays, { min: 1, max: 60, integer: true, label: 'The target days' }),
  }),
  offers: (value) => ({
    requireAcceptance: Boolean(value.requireAcceptance),
    requireSignature: value.requireSignature !== false,
    expiryDays: number(value.expiryDays, { min: 1, max: 90, integer: true, label: 'The offer period' }),
  }),
  prescreen: (value) => ({ autoDecline: Boolean(value.autoDecline) }),
  products: validateProducts,
  partners: validatePartners,
  branches: validateBranches,
  collateral: validateCollateral,
  loanTypes: validateLoanTypes,
  retention: (value) => ({
    declinedDays: optionalDays(value.declinedDays, 'Declined applications'),
    withdrawnDays: optionalDays(value.withdrawnDays, 'Withdrawn applications'),
    expiredDays: optionalDays(value.expiredDays, 'Expired offers'),
    disbursedDays: optionalDays(value.disbursedDays, 'Paid-out loans'),
    auditLogDays: optionalDays(value.auditLogDays, 'The audit log'),
  }),
  notifications: (value) => ({ staffEmail: Boolean(value.staffEmail), customerSms: Boolean(value.customerSms) }),
  sms: (value) => {
    const provider = value.provider === 'africastalking' ? 'africastalking' : 'none'
    return { provider, username: text(value.username, 100), apiKey: value.apiKey === null ? null : text(value.apiKey, 300), senderId: text(value.senderId, 11) }
  },
  ai: (value) => {
    const providerIds = AI_MODEL_PROVIDERS.map((entry) => entry.id)
    return {
      enabled: value.enabled !== false,
      insights: value.insights !== false,
      provider: ['environment', 'off', ...providerIds].includes(value.provider) ? value.provider : 'environment',
      fallback: Boolean(value.fallback),
      fallbacks: (Array.isArray(value.fallbacks) ? value.fallbacks : []).filter((id, index, list) => providerIds.includes(id) && list.indexOf(id) === index),
      ocr: ['off', ...OCR_ENGINES.map((entry) => entry.id)].includes(value.ocr) ? value.ocr : 'off',
      ocrMode: value.ocrMode === 'always' ? 'always' : 'when_needed',
      ...aiFieldValues(value),
    }
  },
  customerOptions: (value) => ({ helpWithFinishing: value.helpWithFinishing !== false, verifyAtStart: value.verifyAtStart !== false, prefillFromLastLoan: value.prefillFromLastLoan !== false, assistedConsentCode: value.assistedConsentCode !== false }),
  stages: (value) => validateStagesConfig(value),
  documents: (value) => validateDocumentKinds(value),
  security: async (value) => {
    const known = new Set((await listRoles()).map((role) => role.key))
    return { requireTwoFactorRoles: (Array.isArray(value.requireTwoFactorRoles) ? value.requireTwoFactorRoles : []).filter((role) => known.has(role)) }
  },
}

const getSettings = async (req) => {
  await requireUser(req, { permission: 'settings.manage' })
  const entries = await Promise.all(Object.keys(SETTING_DEFAULTS).map(async (key) => [key, await getPublicSetting(key)]))
  const [lms, terms, privacy] = await Promise.all([describeLms(), getPublishedLegal('terms'), getPublishedLegal('privacy')])
  const zraConfig = await getZraConfig()
  await refreshCrb({ force: true })
  return {
    settings: Object.fromEntries(entries),
    integrations: {
      lms,
      zra: { source: zraConfig.source, configured: missingZraConfig(zraConfig.config).length === 0 },
      crb: describeCrb(),
      ai: await describeAi(),
      geocoder: (process.env.GEOCODER || '').trim() || null,
      sms: Boolean(await getSms()),
      email: Boolean(process.env.EMAIL_HOST && process.env.EMAIL_HOST_USER),
      secretsKey: Boolean((process.env.LOS_SECRETS_KEY || '').trim()),
      virusScan: Boolean((process.env.CLAMAV_HOST || '').trim()),
    },
    legalPlaceholders: { terms: isPlaceholder(terms), privacy: isPlaceholder(privacy) },
  }
}

const saveSetting = async (req, res, { params }) => {
  const actor = await requireUser(req, { permission: 'settings.manage' })
  const validate = VALIDATORS[params.key]
  // Retention periods are only edited where LOS_RETENTION_SETTINGS_ENABLED allows it (features.js).
  if (!validate || (params.key === 'retention' && !features().retentionSettings)) fail(404, 'Unknown setting.', 'not_found')
  // Branches decide who sees which cases: an administrator's call, as the Settings tab is.
  if (params.key === 'branches' && actor.role !== 'admin') fail(403, 'Only an administrator can change the branches.', 'forbidden')
  let value
  try {
    value = await validate(req.body || {})
  } catch (error) {
    fail(400, error.message, 'invalid_input')
  }
  const before = await getPublicSetting(params.key)
  let saved
  try {
    saved = await setSetting(params.key, value, actor)
  } catch (error) {
    // e.g. LOS_SECRETS_KEY missing on a deployment.
    fail(400, error.message, 'cannot_save')
  }
  if (params.key === 'security') clearTwoFactorCache()
  if (params.key === 'crb') await refreshCrb({ force: true })
  if (params.key === 'kyc') clearKycTokenCache()
  // These still describe the workflow until someone publishes one from the editor.
  if (LEGACY_WORKFLOW_KEYS.includes(params.key)) await regenerateLegacyWorkflow(actor)
  await recordAudit({ req, actor, action: 'settings.updated', entityType: 'setting', entityId: params.key, detail: { before, after: saved } })
  return { [params.key]: saved }
}

/**
 * Tries the LMS connection — the saved one, or the values in the form before saving.
 * Secrets left blank fall back to the saved ones only for the saved address: a test
 * pointed at another host must bring its own, or it would hand that host our credentials.
 */
const testLms = async (req) => {
  const actor = await requireUser(req, { permission: 'settings.manage' })
  let client
  if (req.body && Object.keys(req.body).length) {
    let form
    try {
      form = VALIDATORS.lmsConnection({ ...req.body, enabled: true })
    } catch (error) {
      fail(400, error.message, 'invalid_input')
    }
    const saved = await getSetting('lmsConnection')
    const sameHost = Boolean(saved.baseUrl) && form.baseUrl === saved.baseUrl
    if (!sameHost && ((form.authMethod === 'token' && !form.apiSecret) || (form.authMethod !== 'token' && !form.password))) {
      fail(400, 'Enter the secret or password again to test a new LMS address.', 'secret_required')
    }
    client = createFrappeLms({ ...form, apiSecret: form.apiSecret || (sameHost ? saved.apiSecret : ''), password: form.password || (sameHost ? saved.password : '') })
  } else {
    client = await getLms()
    if (!client) fail(400, 'No LMS connection is set up yet.', 'lms_not_configured')
  }
  try {
    const result = await client.testConnection()
    await recordAudit({ req, actor, action: 'settings.lms_tested', detail: { ok: true } })
    return { ok: true, message: `Connected in ${result.milliseconds} ms.` }
  } catch (error) {
    await recordAudit({ req, actor, action: 'settings.lms_tested', detail: { ok: false } })
    return { ok: false, message: error.message || 'The LMS could not be reached.' }
  }
}

const testZra = async (req) => {
  const actor = await requireUser(req, { permission: 'settings.manage' })
  let config
  if (req.body && Object.keys(req.body).length) {
    let form
    try {
      form = VALIDATORS.zra({ ...req.body, enabled: true })
    } catch (error) {
      fail(400, error.message, 'invalid_input')
    }
    const [saved, environment] = await Promise.all([getSetting('zra'), Promise.resolve(readZraConfig())])
    const sameHost = Boolean(saved.baseUrl) && form.baseUrl === saved.baseUrl
    const sameEnvironmentHost = Boolean(environment.baseUrl) && form.baseUrl === environment.baseUrl
    const fallback = sameHost ? saved : sameEnvironmentHost ? environment : {}
    config = {
      ...form,
      apiKey: form.apiKey || fallback.apiKey || '',
      username: form.username || fallback.username || '',
      password: form.password || fallback.password || '',
    }
  } else {
    config = (await getZraConfig()).config
  }

  const missing = missingZraConfig(config)
  if (missing.length) fail(400, `Configure the ZRA connection first (missing ${missing.join(', ')}).`, 'zra_not_configured')

  const startedAt = Date.now()
  try {
    await createZraClient({ config }).authenticate()
    await recordAudit({ req, actor, action: 'settings.zra_tested', detail: { ok: true } })
    return { ok: true, message: `Authenticated with ZRA in ${Date.now() - startedAt} ms.` }
  } catch (error) {
    await recordAudit({ req, actor, action: 'settings.zra_tested', detail: { ok: false } })
    return { ok: false, message: error instanceof ZraError ? error.message : 'ZRA could not be reached.' }
  }
}

/**
 * Tries the credit bureau — the saved setup, or the form's values before saving — without
 * an enquiry (product109.js testConnection). Passwords left blank fall back to the saved
 * or environment ones only for the same WSDL address, as for the LMS and ZRA.
 */
const testCrb = async (req) => {
  const actor = await requireUser(req, { permission: 'settings.manage' })
  let resolved
  if (req.body && Object.keys(req.body).length) {
    let form
    try {
      form = VALIDATORS.crb(req.body)
    } catch (error) {
      fail(400, error.message, 'invalid_input')
    }
    if (form.provider === 'environment') {
      resolved = resolveCrb(null)
    } else {
      const [saved, environment] = await Promise.all([getSetting('crb'), Promise.resolve(resolveCrb(null).config)])
      const fallback = saved.wsdlUrl && form.wsdlUrl === saved.wsdlUrl ? saved : environment.wsdlUrl && form.wsdlUrl === environment.wsdlUrl ? environment : {}
      resolved = {
        source: 'settings',
        provider: form.provider,
        config: product109ConfigFrom({ ...form, transportPassword: form.transportPassword || fallback.transportPassword || '', messagePassword: form.messagePassword || fallback.messagePassword || '' }),
      }
    }
  } else {
    await refreshCrb({ force: true })
    resolved = resolveCrb()
  }

  let crb
  try {
    crb = crbProviderFor(resolved)
  } catch (error) {
    fail(400, error.message, 'invalid_input')
  }
  if (!crb) fail(400, 'No credit bureau is selected.', 'crb_not_configured')
  if (crb.sample) return { ok: true, message: 'Sample data needs no connection: credit checks will return made-up scores.' }

  try {
    const { milliseconds } = await crb.testConnection()
    await recordAudit({ req, actor, action: 'settings.crb_tested', detail: { ok: true, source: resolved.source } })
    return { ok: true, message: `Reached the bureau and its Product 109 service in ${milliseconds} ms. The message username and password are only checked by a real credit check.` }
  } catch (error) {
    await recordAudit({ req, actor, action: 'settings.crb_tested', detail: { ok: false, source: resolved.source, code: error?.code || null } })
    return { ok: false, message: error instanceof CrbError ? error.message : 'The credit bureau could not be reached.' }
  }
}

/** Sends a test text to the admin's number. */
const testSms = async (req) => {
  await requireUser(req, { permission: 'settings.manage' })
  const sms = await getSms()
  if (!sms) fail(400, 'Save an SMS provider first.', 'sms_not_configured')
  const to = toZambianE164(req.body?.phone)
  if (!to) fail(400, 'Enter a Zambian mobile number, e.g. 0971234567.', 'invalid_input')
  try {
    await sms.send(to, `Test message from the ${await brandName()} workspace.`)
    return { ok: true, message: `Sent to ${to}.` }
  } catch (error) {
    return { ok: false, message: error.message }
  }
}

/**
 * Tries one model provider or OCR engine with the values in the form (blank ones fall
 * back to the saved values, then the environment).
 */
const testAi = async (req) => {
  const actor = await requireUser(req, { permission: 'settings.manage' })
  const service = String(req.body?.service || '')
  let values
  try {
    values = aiFieldValues(req.body?.values || {}, { onlyPresent: true })
  } catch (error) {
    fail(400, error.message, 'invalid_input')
  }
  const result = await testAiService(service, values)
  await recordAudit({ req, actor, action: 'settings.ai_tested', detail: { service, ok: result.ok } })
  return result
}

// ---------------------------------------------------------------------------
// Terms and privacy notice
// ---------------------------------------------------------------------------

const assertKind = (kind) => {
  if (!LEGAL_KINDS.includes(kind)) fail(404, 'Unknown document.', 'not_found')
}

/** Public: the published text applicants read before submitting. */
const publishedLegal = async (req, res, { params }) => {
  assertKind(params.kind)
  const document = await getPublishedLegal(params.kind)
  return { kind: document.kind, version: document.version, title: document.title, body: document.body, publishedAt: document.publishedAt }
}

const legalForAdmin = async (req, res, { params }) => {
  await requireUser(req, { permission: 'settings.manage' })
  assertKind(params.kind)
  const [published, draft, history] = await Promise.all([getPublishedLegal(params.kind), getDraftLegal(params.kind), legalHistory(params.kind)])
  return { published, draft, history, placeholder: isPlaceholder(published) }
}

const saveLegal = async (req, res, { params }) => {
  const actor = await requireUser(req, { permission: 'settings.manage' })
  assertKind(params.kind)
  const title = text(req.body?.title, 200)
  const body = String(req.body?.body || '').trim().slice(0, 50000)
  if (title.length < 3 || body.length < 20) fail(400, 'Give the document a title and its full text.', 'invalid_input')
  const draft = await saveLegalDraft(params.kind, { title, body })
  await recordAudit({ req, actor, action: 'legal.draft_saved', entityType: 'legal', entityId: params.kind })
  return { draft }
}

const discardLegal = async (req, res, { params }) => {
  const actor = await requireUser(req, { permission: 'settings.manage' })
  assertKind(params.kind)
  await discardLegalDraft(params.kind)
  await recordAudit({ req, actor, action: 'legal.draft_discarded', entityType: 'legal', entityId: params.kind })
  return { ok: true }
}

const publishLegal = async (req, res, { params }) => {
  const actor = await requireUser(req, { permission: 'settings.manage' })
  assertKind(params.kind)
  const published = await publishLegalDraft(params.kind, actor)
  if (!published) fail(400, 'Save a draft before publishing.', 'no_draft')
  await recordAudit({ req, actor, action: 'legal.published', entityType: 'legal', entityId: params.kind, detail: { version: published.version } })
  return { published }
}

/** The processing flow, for every staff member's pipeline, case page and status names. */
const stagesForStaff = async (req) => {
  await requireUser(req, { staff: true })
  return { stages: await getSetting('stages'), requireAcceptance: (await getSetting('offers')).requireAcceptance }
}

/**
 * Test lookup (Settings → Customer records): one ID against the saved connection, or the
 * form's values before saving. Secrets left blank come from the saved ones only for the
 * saved address, as testLms does, so a test pointed elsewhere never carries our credentials.
 */
const KYC_SECRETS = ['apiKey', 'bearerToken', 'password', 'clientSecret']
const testKyc = async (req) => {
  const actor = await requireUser(req, { permission: 'settings.manage' })
  const saved = await getSetting('kyc')
  let config = saved
  if (req.body?.form) {
    let form
    try {
      form = validateKyc({ ...req.body.form, enabled: false })
    } catch (error) {
      fail(400, error.message, 'invalid_input')
    }
    const sameHost = (() => {
      try {
        return new URL(form.baseUrl).host === new URL(saved.baseUrl).host && (!form.tokenUrl || form.tokenUrl === saved.tokenUrl)
      } catch {
        return false
      }
    })()
    config = { ...form }
    for (const field of KYC_SECRETS) if (!config[field]) config[field] = sameHost ? saved[field] : ''
  }
  const idType = Object.hasOwn(KYC_ID_TYPES, req.body?.idType) ? req.body.idType : 'nrc'
  const id = text(req.body?.id, 60)
  if (!id) fail(400, 'Enter an ID number to look up.', 'invalid_input')
  const result = await kycLookup(config, idType, id)
  await recordAudit({ req, actor, action: 'settings.kyc_tested', entityType: 'setting', entityId: 'kyc', detail: { idType, status: result.status, httpStatus: result.httpStatus } })
  return { status: result.status, httpStatus: result.httpStatus, ms: result.ms, error: result.error || null, raw: result.raw === undefined ? null : redactRaw(result.raw), values: result.values || {}, contacts: result.contacts || {} }
}

export const settingsRoutes = [
  ['GET', '/settings', getSettings],
  ['GET', '/stages', stagesForStaff],
  ['PUT', '/settings/:key', saveSetting],
  ['DELETE', '/settings/products/:id', deleteProduct],
  ['POST', '/settings/lms/test', testLms],
  ['POST', '/settings/zra/test', testZra],
  ['POST', '/settings/crb/test', testCrb],
  ['POST', '/settings/sms/test', testSms],
  ['POST', '/settings/kyc/test', testKyc],
  ['POST', '/settings/ai/test', testAi],
  ['GET', '/legal/:kind', publishedLegal],
  ['GET', '/admin/legal/:kind', legalForAdmin],
  ['PUT', '/admin/legal/:kind/draft', saveLegal],
  ['DELETE', '/admin/legal/:kind/draft', discardLegal],
  ['POST', '/admin/legal/:kind/publish', publishLegal],
]
