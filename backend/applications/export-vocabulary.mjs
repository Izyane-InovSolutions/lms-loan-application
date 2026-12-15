// Static vocabulary projection used by the customer summary; no database or env files.
import fs from 'node:fs'
import { fileURLToPath } from 'node:url'
import { LOAN_PRODUCTS, STANDARD_PRODUCTS, DEFAULT_PRICING, DEFAULT_ELIGIBILITY, DEFAULT_COLLATERAL_RULES, DEFAULT_LOAN_TYPES, DEFAULT_SUBCATEGORIES, DOCUMENT_CATALOGUE, APPLICANT_FORMS, LOAN_PURPOSES, productDefaults } from '../../frontend/src/domain/loanProducts.js'
import { APPLICATION_STATUSES, WITHDRAWABLE_STATUSES } from '../../frontend/src/domain/applications.js'
import { DEFAULT_PRE_APPROVAL } from '../../frontend/src/domain/partners.js'
import { DEFAULT_COLLATERAL_CATALOG } from '../../frontend/src/domain/collateral.js'
import { STEP_TITLES, STEP_SLUGS } from '../../frontend/src/domain/applicationSteps.js'
import { CONSENT_NOTICES } from '../../frontend/src/domain/consent.js'
const result = {
  products: LOAN_PRODUCTS.map(({ id, name, form }) => ({ id, name, form })),
  statuses: APPLICATION_STATUSES,
  withdrawable: WITHDRAWABLE_STATUSES,
  stepTitles: STEP_TITLES,
  stepSlugs: STEP_SLUGS,
  consents: CONSENT_NOTICES,
}
const outputs = {
  'vocabulary.json': result,
  'catalogue.json': { builtIn: LOAN_PRODUCTS.filter(p => ['personal','business'].includes(p.id)), standard: STANDARD_PRODUCTS,
    pricing: DEFAULT_PRICING, eligibility: DEFAULT_ELIGIBILITY, collateralRules: DEFAULT_COLLATERAL_RULES,
    loanTypes: DEFAULT_LOAN_TYPES, subcategories: DEFAULT_SUBCATEGORIES, documentCatalogue: DOCUMENT_CATALOGUE,
    forms: APPLICANT_FORMS, formDefaults: Object.fromEntries(['personal','business'].map(f => [f,productDefaults(f)])),
    preApproval: DEFAULT_PRE_APPROVAL, collateralCatalog: DEFAULT_COLLATERAL_CATALOG, purposes: LOAN_PURPOSES },
}
for (const [name, value] of Object.entries(outputs)) {
  const file = fileURLToPath(new URL('./' + name, import.meta.url))
  const text = JSON.stringify(value, null, 2) + '\n'
  if (process.argv.includes('--check')) {
    if (fs.readFileSync(file, 'utf8').replace(/\r\n/g, '\n') !== text) {
      console.error(name + ' differs from Node; regenerate it.')
      process.exit(1)
    }
  } else fs.writeFileSync(file, text)
}
