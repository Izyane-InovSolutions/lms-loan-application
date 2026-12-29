/*
 * Exports, as JSON next to this script, the defaults the Django port takes from Node:
 *
 *   setting_defaults.json  SETTING_DEFAULTS and SECRET_FIELDS (api/_lib/settings.js)
 *   default_rows.json      the rows Node creates lazily on first read (keep-or-fix #3):
 *                          the legal placeholders v1 (legal.js), each built-in template v1
 *                          (templates.js), the default credit rules v1 (prescreen/rulesets.js)
 *                          and the first workflow version (workflowVersions.js), made by
 *                          Node's own functions against a throwaway in-memory database.
 *
 * Run from the repo root:   node backend/configuration/defaults/export.mjs [--check]
 * --check compares instead of writing and exits 1 on any difference (used by the golden test).
 */
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

const here = path.dirname(fileURLToPath(import.meta.url))
const root = path.resolve(here, '../../..')
process.chdir(root)
delete process.env.DATABASE_URL
delete process.env.VERCEL
process.env.NODE_ENV = 'development'
process.env.LOS_PGLITE_DIR = 'memory://'
const load = (file) => import(pathToFileURL(path.join(root, file)).href)

const { SETTING_DEFAULTS, getPublicSetting } = await load('api/_lib/settings.js')
const { AI_SECRET_FIELDS } = await load('src/config/aiProviders.js')
const { getPublishedLegal, LEGAL_KINDS } = await load('api/_lib/legal.js')
const { getPublishedTemplate, listDocumentKinds } = await load('api/_lib/templates.js')
const { getPublishedRuleset } = await load('api/_lib/prescreen/rulesets.js')
const { getPublishedWorkflow } = await load('api/_lib/workflowVersions.js')
const { getDb, schema } = await load('api/_lib/db/client.js')

// SECRET_FIELDS is private to settings.js: read its literal from the source...
const source = fs.readFileSync(path.join(root, 'api/_lib/settings.js'), 'utf8').replace(/\r\n/g, '\n')
const literal = source.match(/\nconst SECRET_FIELDS = (\{[\s\S]*?\n\})\n/)
if (!literal) throw new Error('SECRET_FIELDS not found in api/_lib/settings.js')
const SECRET_FIELDS = new Function('AI_SECRET_FIELDS', `return ${literal[1]}`)(AI_SECRET_FIELDS)
// ...and check it against what getPublicSetting masks on an empty database.
for (const key of Object.keys(SETTING_DEFAULTS)) {
  const masked = Object.keys(await getPublicSetting(key)).filter((field) => field.endsWith('Set')).map((field) => field.slice(0, -3))
  if (JSON.stringify(masked) !== JSON.stringify(SECRET_FIELDS[key] || [])) throw new Error(`SECRET_FIELDS.${key} does not match getPublicSetting`)
}

const pick = (row, keys) => Object.fromEntries(keys.map((key) => [key, row[key]]))

const legal = []
for (const kind of LEGAL_KINDS) legal.push(pick(await getPublishedLegal(kind), ['kind', 'version', 'status', 'title', 'body']))
const templates = []
for (const kind of await listDocumentKinds({ includeRetired: true })) {
  templates.push(pick(await getPublishedTemplate(kind.key), ['kind', 'version', 'status', 'source', 'title', 'body', 'fields']))
}
const ruleset = pick(await getPublishedRuleset(), ['version', 'status', 'rules', 'note'])
await getPublishedWorkflow()
const db = await getDb()
const [workflowRow] = await db.select().from(schema.workflowVersions)
const workflow = pick(workflowRow, ['version', 'status', 'definition', 'legacy', 'note'])

const outputs = {
  'setting_defaults.json': { defaults: SETTING_DEFAULTS, secretFields: SECRET_FIELDS },
  'default_rows.json': { legal, templates, ruleset, workflow },
}

let differs = false
for (const [name, value] of Object.entries(outputs)) {
  const text = JSON.stringify(value, null, 2) + '\n'
  const file = path.join(here, name)
  if (process.argv.includes('--check')) {
    const current = fs.existsSync(file) ? fs.readFileSync(file, 'utf8').replace(/\r\n/g, '\n') : ''
    if (current !== text) {
      console.error(`${name} is out of date: run node backend/configuration/defaults/export.mjs`)
      differs = true
    }
  } else {
    fs.writeFileSync(file, text)
    console.log(`wrote ${name}`)
  }
}
process.exit(differs ? 1 : 0)
