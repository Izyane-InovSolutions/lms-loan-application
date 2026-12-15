// Immutable business-rule vocabulary only: no server imports, env files or database.
import fs from 'node:fs'
import { FACTS, OPERATORS, OUTCOMES, DEFAULT_POLICIES, DEFAULT_RULES } from '../../frontend/src/domain/creditRules.js'
import { DEFAULT_ELIGIBILITY_RULES, ELIGIBILITY_FACT_KEYS, DOCUMENT_RULE_FACTS } from '../../frontend/src/domain/productEligibility.js'
import { FORMER_STANDARD_MIN_INCOME } from '../../frontend/src/domain/loanProducts.js'
const target = new URL('./policy-vocabulary.json', import.meta.url)
const value = JSON.stringify({facts: FACTS, operators: OPERATORS, outcomes: OUTCOMES, policies: DEFAULT_POLICIES,
  rules: DEFAULT_RULES, eligibility: DEFAULT_ELIGIBILITY_RULES, eligibilityFacts: ELIGIBILITY_FACT_KEYS,
  documentFacts: DOCUMENT_RULE_FACTS, formerMinimums: FORMER_STANDARD_MIN_INCOME}, null, 2) + '\n'
if (process.argv.includes('--check')) {
  if (fs.readFileSync(target, 'utf8').replace(/\r\n/g, '\n') !== value) throw new Error('policy-vocabulary.json differs from the JS rules; regenerate it.')
} else fs.writeFileSync(target, value)
