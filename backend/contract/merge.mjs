/*
 * Builds backend/contract/openapi.node.yaml from openapi.base.yaml + fragments/*.openapi.yaml,
 * and checks it against the routes the Node code actually serves:
 *
 *   - every [METHOD, '/path', handler] tuple in api/_handlers/*.js (mounted under /api/v1)
 *   - every standalone endpoint in server.js's route table (/api/otp/*, /api/draft*, …)
 *
 * Exits non-zero if an operation is missing from the spec, documented but not served,
 * defined twice, or if two fragments define the same schema name.
 *
 *   node backend/contract/merge.mjs
 */
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import yaml from 'js-yaml'

const here = path.dirname(fileURLToPath(import.meta.url))
const root = path.resolve(here, '../..')
const METHODS = ['get', 'post', 'put', 'patch', 'delete', 'head', 'options']
const problems = []

// --- 1. Merge -------------------------------------------------------------------------
const spec = yaml.load(fs.readFileSync(path.join(here, 'openapi.base.yaml'), 'utf8'))
spec.paths = {}
spec.tags = []
const schemaOwner = {}
for (const name of Object.keys(spec.components.schemas)) schemaOwner[name] = 'base'

const fragmentDir = path.join(here, 'fragments')
const fragments = fs.existsSync(fragmentDir) ? fs.readdirSync(fragmentDir).filter((f) => f.endsWith('.openapi.yaml')).sort() : []
for (const file of fragments) {
  let doc
  try {
    doc = yaml.load(fs.readFileSync(path.join(fragmentDir, file), 'utf8'))
  } catch (error) {
    problems.push(`${file}: does not parse: ${error.message.split('\n')[0]}`)
    continue
  }
  for (const [p, item] of Object.entries(doc.paths || {})) {
    spec.paths[p] ||= {}
    for (const [key, value] of Object.entries(item)) {
      if (METHODS.includes(key) && spec.paths[p][key]) problems.push(`${file}: ${key.toUpperCase()} ${p} is already defined by another fragment`)
      spec.paths[p][key] = value
    }
  }
  for (const [name, schema] of Object.entries(doc.components?.schemas || {})) {
    if (schemaOwner[name]) problems.push(`${file}: schema ${name} is already defined in ${schemaOwner[name]}`)
    schemaOwner[name] = file
    spec.components.schemas[name] = schema
  }
  for (const [name, response] of Object.entries(doc.components?.responses || {})) {
    if (spec.components.responses[name]) problems.push(`${file}: response ${name} is already defined`)
    spec.components.responses[name] = response
  }
  for (const [name, parameter] of Object.entries(doc.components?.parameters || {})) {
    spec.components.parameters ||= {}
    if (spec.components.parameters[name]) problems.push(`${file}: parameter ${name} is already defined`)
    spec.components.parameters[name] = parameter
  }
  for (const tag of doc.tags || []) if (!spec.tags.some((t) => t.name === tag.name)) spec.tags.push(tag)
}

// --- 1b. Make `nullable` effective ---------------------------------------------------
// In OpenAPI 3.0, `nullable: true` only counts next to a `type`, siblings of a `$ref` are
// ignored, and validators still apply `allOf`/`oneOf` to a null. So a fragment's
// `{nullable: true, allOf: [{$ref: X}]}` (or nullable beside a $ref or a mixed oneOf),
// meaning "X, or null", is rewritten as `anyOf: [X, null]`, which every validator reads the same way.
const COMPOSITION = ['$ref', 'allOf', 'oneOf', 'anyOf', 'discriminator']
let nullablesFixed = 0
const fixNullables = (node) => {
  if (Array.isArray(node)) return node.forEach(fixNullables)
  if (!node || typeof node !== 'object') return
  for (const value of Object.values(node)) fixNullables(value)
  if (node.nullable === true && !node.type && COMPOSITION.some((key) => key in node)) {
    const inner = {}
    for (const key of COMPOSITION) {
      if (key in node) {
        inner[key] = node[key]
        delete node[key]
      }
    }
    delete node.nullable
    node.anyOf = [inner, { nullable: true, enum: [null] }]
    nullablesFixed += 1
  }
}
fixNullables(spec.paths)
fixNullables(spec.components.schemas)

// --- 2. What the code serves ----------------------------------------------------------
const norm = (p) => p.replace(/\{[^}]+\}/g, '{}').replace(/:[A-Za-z_]+/g, '{}').replace(/\/+$/, '')
const served = new Map() // "METHOD normalised-path" -> source

const handlerDir = path.join(root, 'api/_handlers')
for (const file of fs.readdirSync(handlerDir).filter((f) => f.endsWith('.js'))) {
  const source = fs.readFileSync(path.join(handlerDir, file), 'utf8')
  for (const match of source.matchAll(/\[\s*'(GET|POST|PUT|PATCH|DELETE)'\s*,\s*'([^']+)'/g)) {
    const key = `${match[1]} ${norm('/api/v1' + match[2])}`
    if (served.has(key)) problems.push(`code: ${key} is routed twice (${served.get(key)} and ${file})`)
    served.set(key, `api/_handlers/${file}`)
  }
}

// Standalone endpoints: the method(s) aren't declared in a table, so only the path is checked.
const serverJs = fs.readFileSync(path.join(root, 'server.js'), 'utf8')
const standalone = [...serverJs.matchAll(/'(\/api\/[^']+)':\s*'\/api\/[^']+\.js'/g)].map((m) => m[1])

// --- 3. Compare -----------------------------------------------------------------------
const documented = new Map()
for (const [p, item] of Object.entries(spec.paths)) {
  for (const method of Object.keys(item).filter((k) => METHODS.includes(k))) documented.set(`${method.toUpperCase()} ${norm(p)}`, p)
}
for (const [key, source] of served) if (!documented.has(key)) problems.push(`missing from spec: ${key}  (${source})`)
for (const p of standalone) {
  if (![...documented.keys()].some((key) => key.endsWith(` ${norm(p)}`))) problems.push(`missing from spec: standalone ${p}`)
}
const standaloneSet = new Set(standalone.map(norm))
for (const [key] of documented) {
  const [, p] = key.split(' ')
  if (!served.has(key) && !standaloneSet.has(p)) problems.push(`documented but not served: ${key}`)
}

// --- 4. Write + report ----------------------------------------------------------------
spec.tags.sort((a, b) => a.name.localeCompare(b.name))
const out = path.join(here, 'openapi.node.yaml')
// Written to a temporary file and renamed, so a test run reading the spec never sees half of it.
const temporary = `${out}.${process.pid}.tmp`
fs.writeFileSync(temporary, `# Generated by backend/contract/merge.mjs: do not edit.\n${yaml.dump(spec, { lineWidth: 120, noRefs: true })}`)
fs.renameSync(temporary, out)

const ops = [...documented.keys()].length
console.log(`fragments: ${fragments.length}  operations documented: ${ops}  served by code: ${served.size} (+${standalone.length} standalone paths)`)
console.log(`schemas: ${Object.keys(spec.components.schemas).length}  nullable fixes: ${nullablesFixed}  written: ${path.relative(root, out)}`)
if (problems.length) {
  console.error(`\n${problems.length} problem(s):\n  ${problems.join('\n  ')}`)
  process.exit(1)
}
console.log('OK: every served route is documented and every documented route is served.')
