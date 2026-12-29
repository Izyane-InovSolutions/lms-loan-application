// Immutable schemas/prompts from Node's source; functions are evaluated only for schemas.
import fs from 'node:fs'
const source = name => fs.readFileSync(new URL(`../../api/_lib/ai/${name}.js`, import.meta.url), 'utf8')
  .replace(/^import .*$/gm, '').replace(/export const /g, 'const ')
const documents = new Function(source('documents') + ';return {DOCUMENT_SPECS,buildSchema,SYSTEM_PROMPT};')()
const prescreen = new Function(source('prescreen') + ';return {SCHEMA,SYSTEM_PROMPT};')()
const value = JSON.stringify({documents: documents.DOCUMENT_SPECS,
  documentSchemas: Object.fromEntries(Object.entries(documents.DOCUMENT_SPECS).map(([key,spec]) => [key,documents.buildSchema(spec)])),
  documentSystem: documents.SYSTEM_PROMPT, prescreenSchema: prescreen.SCHEMA, prescreenSystem: prescreen.SYSTEM_PROMPT}, null, 2) + '\n'
const target = new URL('./content.json', import.meta.url)
if (process.argv.includes('--check')) {
  if (fs.readFileSync(target, 'utf8').replace(/\r\n/g, '\n') !== value) throw new Error('AI content differs from Node; regenerate it.')
} else fs.writeFileSync(target, value)
