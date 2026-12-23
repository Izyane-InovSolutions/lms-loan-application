// Read immutable template vocabulary/starting wording, without importing any server module.
import fs from 'node:fs'
import { fileURLToPath } from 'node:url'
import { TEMPLATE_KINDS, MERGE_FIELDS, SIGNATURE_FIELD, starterTemplate } from '../../src/config/templates.js'
const source = fs.readFileSync(fileURLToPath(new URL('../../api/_lib/templates.js', import.meta.url)), 'utf8')
const snippet = source.slice(source.indexOf('const PLACEHOLDERS ='), source.indexOf('/** The published template of a kind')).replace(/^export /gm, '')
const wording = new Function('starterTemplate', snippet + ';return {placeholders:PLACEHOLDERS,earlierBodies:EARLIER_BODIES};')(starterTemplate)
const value = { kinds: TEMPLATE_KINDS, fields: MERGE_FIELDS, signatureField: SIGNATURE_FIELD, ...wording }
const file = fileURLToPath(new URL('./template-vocabulary.json', import.meta.url))
const text = JSON.stringify(value, null, 2) + '\n'
if (process.argv.includes('--check')) {
  if (fs.readFileSync(file, 'utf8').replace(/\r\n/g, '\n') !== text) throw new Error('Template vocabulary differs from Node; regenerate it.')
} else fs.writeFileSync(file, text)
