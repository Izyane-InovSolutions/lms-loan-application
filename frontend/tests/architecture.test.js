import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'

// The folder rules of src/: app/, features/<name>/, shared/, domain/ and assets/. Paths are relative to frontend/,
// with forward slashes.

const MAX_LINES = 600
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const EXTENSIONS = ['.js', '.jsx', '.ts', '.tsx']
const CLIENTS = ['src/shared/api/client.js']
const ZONES = ['app', 'features', 'shared', 'domain', 'assets']
// Files that call fetch() themselves, outside shared/api and the features' api modules, and why.
const RAW_FETCH = {
  'src/shared/brand/BrandingProvider.jsx': 'reads /branding with If-None-Match and handles the 304 itself',
  'src/shared/lib/reportErrors.js': 'falls back to fetch with keepalive when sendBeacon is missing or refuses',
}
const IMPORT_PATTERNS = [
  /\b(?:import|export)\s[^'"`;]*?\sfrom\s*['"]([^'"]+)['"]/g, // import x from 'y', export * from 'y'
  /\bimport\s*['"]([^'"]+)['"]/g, // import 'y'
  /\bimport\s*\(\s*['"]([^'"]+)['"]\s*\)/g, // import('y')
]

function walk(dir) {
  return fs.readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const full = path.join(dir, entry.name)
    if (entry.isDirectory()) return walk(full)
    return EXTENSIONS.includes(path.extname(entry.name)) ? [full] : []
  })
}

const rel = (file) => path.relative(root, file).split(path.sep).join('/')

function isFile(file) {
  return fs.existsSync(file) && fs.statSync(file).isFile()
}

// Where an import specifier points, as a path relative to frontend/; null if it is a package or
// does not resolve.
function resolveSpecifier(specifier, fromFile) {
  let base
  if (specifier.startsWith('@/')) base = path.join(root, 'src', specifier.slice(2))
  else if (specifier.startsWith('.')) base = path.resolve(path.dirname(fromFile), specifier)
  else return { external: true }
  const candidates = [
    base,
    ...EXTENSIONS.map((ext) => base + ext),
    ...EXTENSIONS.map((ext) => path.join(base, 'index' + ext)),
  ]
  const found = candidates.find(isFile)
  return { target: found ? rel(found) : null }
}

function walkAll(dir) {
  return fs.readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const full = path.join(dir, entry.name)
    return entry.isDirectory() ? walkAll(full) : [full]
  })
}

const files = walk(path.join(root, 'src')).map(rel)
const imports = files.flatMap((file) => {
  const source = fs.readFileSync(path.join(root, file), 'utf8')
  return IMPORT_PATTERNS.flatMap((pattern) =>
    [...source.matchAll(pattern)].map((match) => {
      const resolved = resolveSpecifier(match[1], path.join(root, file))
      return { file, specifier: match[1], ...resolved }
    }),
  )
})
const local = imports.filter((imp) => !imp.external)

const zone = (file, name) => file.startsWith(`src/${name}/`)
const featureOf = (file) => file.match(/^src\/features\/([^/]+)\//)?.[1]
const describeImport = (imp) => `${imp.file} imports ${imp.specifier}`
// shared/api/ and a feature's api.js / api.ts or api/*.js / api/*.ts: the only modules that talk to the backend.
const isApiModule = (file) => zone(file, 'shared/api') || /^src\/features\/[^/]+\/api(\.(js|ts)|\/[^/]+\.(js|ts))$/.test(file)

describe('architecture', () => {
  it('every import resolves', () => {
    const unresolved = local.filter((imp) => !imp.target).map(describeImport)
    expect(unresolved).toEqual([])
  })

  it('domain is plain JavaScript that imports only domain, relatively', () => {
    const domainViolations = [
      ...files.filter((f) => zone(f, 'domain') && !/\.js$/.test(f)).map((f) => `${f} is not plain .js`),
      ...local.filter((imp) => zone(imp.file, 'domain') && imp.specifier.startsWith('@/')).map(describeImport),
      ...local.filter((imp) => zone(imp.file, 'domain') && !imp.specifier.startsWith('@/') && imp.target && !zone(imp.target, 'domain')).map(describeImport),
    ]
    expect(domainViolations).toEqual([])
  })

  it('shared and domain import no feature and no app code', () => {
    const layerViolations = local
      .filter((imp) => zone(imp.file, 'shared') || zone(imp.file, 'domain'))
      .filter((imp) => imp.target && (zone(imp.target, 'features') || zone(imp.target, 'app')))
      .map(describeImport)
    expect(layerViolations).toEqual([])
  })

  it('features import other features only through their index.js', () => {
    const boundaryViolations = local
      .filter((imp) => imp.target && featureOf(imp.target) && featureOf(imp.target) !== featureOf(imp.file))
      .filter((imp) => imp.target !== `src/features/${featureOf(imp.target)}/index.js`)
      .map(describeImport)
    expect(boundaryViolations).toEqual([])
  })

  it('nothing outside app/ imports app/', () => {
    const appImports = local
      .filter((imp) => imp.target && zone(imp.target, 'app') && !zone(imp.file, 'app'))
      .map(describeImport)
    expect(appImports).toEqual([])
  })

  it('files stay under 600 lines outside domain and generated types', () => {
    const sizeViolations = files
      .filter((f) => !zone(f, 'domain') && !f.endsWith('.d.ts')) // .d.ts: generated
      .flatMap((f) => {
        const lines = fs.readFileSync(path.join(root, f), 'utf8').split('\n').length - 1
        return lines > MAX_LINES ? [`${f} has ${lines} lines, the limit is ${MAX_LINES}`] : []
      })
    expect(sizeViolations).toEqual([])
  })

  it('every file under src/ is in app/, features/, shared/, domain/ or assets/', () => {
    const strays = walkAll(path.join(root, 'src'))
      .map(rel)
      .filter((f) => !ZONES.some((name) => zone(f, name)))
    expect(strays).toEqual([])
  })

  it('only api modules and shared/api call the backend client directly', () => {
    const directApiViolations = local
      .filter((imp) => CLIENTS.includes(imp.target) && !isApiModule(imp.file))
      .map(describeImport)
    expect(directApiViolations).toEqual([])
  })

  it('only api modules and shared/api use fetch() or axios (exceptions listed with a reason)', () => {
    const fetchViolations = files
      .filter((f) => !isApiModule(f) && !(f in RAW_FETCH))
      .filter((f) => /\bfetch\(/.test(fs.readFileSync(path.join(root, f), 'utf8')))
      .map((f) => `${f} calls fetch()`)
    const axiosViolations = files
      .filter((f) => !isApiModule(f))
      .filter((f) => /\bfrom\s*['"]axios(?:\/[^'"]*)?['"]|\b(?:import|require)\s*\(?\s*['"]axios(?:\/[^'"]*)?['"]/.test(fs.readFileSync(path.join(root, f), 'utf8')))
      .map((f) => `${f} imports axios`)
    const staleExceptions = Object.keys(RAW_FETCH).filter((f) => !files.includes(f)).map((f) => `${f} is listed in RAW_FETCH but does not exist`)
    expect([...fetchViolations, ...axiosViolations, ...staleExceptions]).toEqual([])
  })
})
