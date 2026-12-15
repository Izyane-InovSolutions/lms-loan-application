import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'

// The folder rules of src/: app/, features/<name>/, shared/ and domain/. Later tasks only shrink the
// two allowlists below. Paths are relative to frontend/, with forward slashes.

// Files over 600 lines, with today's line count. A listed file may shrink, never grow.
const OVERSIZE = {
  'src/hooks/useApplicationDraft.js': 666,
  'src/pages/DashboardPage.tailwind.jsx': 1917,
  'src/pages/MyApplicationsPage.jsx': 929,
  'src/pages/apply/WizardSteps.jsx': 1623,
  'src/admin/case/CasePanels.jsx': 965,
  'src/admin/case/CaseSummary.jsx': 830,
  'src/admin/case/CasePage.jsx': 1615,
  'src/admin/case/UnderwritingPanel.jsx': 804,
  'src/admin/pages/ApplicationsPage.jsx': 653,
  'src/admin/pages/ProductsTab.jsx': 1687,
  'src/admin/pages/PartnersTab.jsx': 619,
  'src/admin/pages/AuditPage.jsx': 699,
  'src/admin/pages/PipelinePage.jsx': 621,
  'src/admin/pages/UsersPage.jsx': 701,
  'src/admin/pages/RulesPage.jsx': 1329,
}

// Files outside shared/api and features/*/api that may import the backend client (admin/api.js today,
// shared/api/client.js later) directly.
const DIRECT_API = [
  'src/admin/DraftDialog.jsx',
  'src/admin/NotificationBell.jsx',
  'src/admin/auth.jsx',
  'src/admin/case/CasePage.jsx',
  'src/admin/pages/AgentDetailPage.jsx',
  'src/admin/pages/AgentsPage.jsx',
  'src/admin/pages/ApplicationsPage.jsx',
  'src/admin/pages/AuditPage.jsx',
  'src/admin/pages/AuthPages.jsx',
  'src/admin/pages/BranchDetailPage.jsx',
  'src/admin/pages/BranchesPage.jsx',
  'src/features/settings/components/settingsKit.jsx',
  'src/features/settings/tabs/AiTab.jsx',
  'src/features/settings/tabs/LegalTab.jsx',
  'src/features/settings/tabs/LmsTab.jsx',
  'src/features/settings/tabs/NotificationsTab.jsx',
  'src/features/settings/tabs/SampleData.jsx',
  'src/features/settings/tabs/ZraTab.jsx',
  'src/features/settings/tabs/BrandingTab.jsx',
  'src/features/settings/tabs/CrbTab.jsx',
  'src/features/settings/tabs/DangerZoneTab.jsx',
  'src/admin/pages/DataRequestsPage.jsx',
  'src/features/settings/tabs/DocumentTemplatesTab.jsx',
  'src/admin/pages/HealthPage.jsx',
  'src/admin/pages/HomePage.jsx',
  'src/features/settings/tabs/KycTab.jsx',
  'src/admin/pages/PartnerRequestsPage.jsx',
  'src/admin/pages/PartnersTab.jsx',
  'src/admin/pages/PipelinePage.jsx',
  'src/admin/pages/ProductsTab.jsx',
  'src/admin/pages/ProfilePage.jsx',
  'src/admin/pages/RolesPage.jsx',
  'src/admin/pages/RulesPage.jsx',
  'src/features/settings/pages/SettingsPage.jsx',
  'src/features/settings/tabs/ThemePanel.jsx',
  'src/admin/pages/UsersPage.jsx',
  'src/admin/pages/WorkflowPage.jsx',
  'src/pages/MyApplicationsPage.jsx',
]

const MAX_LINES = 600
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const EXTENSIONS = ['.js', '.jsx', '.ts', '.tsx']
const CLIENTS = ['src/admin/api.js', 'src/shared/api/client.js']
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

  it('files stay under 600 lines unless listed, and listed files do not grow', () => {
    const sizeViolations = files
      .filter((f) => !zone(f, 'domain') && !f.endsWith('.d.ts')) // .d.ts: generated
      .flatMap((f) => {
        const lines = fs.readFileSync(path.join(root, f), 'utf8').split('\n').length - 1
        const limit = OVERSIZE[f] ?? MAX_LINES
        return lines > limit ? [`${f} has ${lines} lines, the limit is ${limit}`] : []
      })
    expect(sizeViolations).toEqual([])
  })

  it('only api modules and shared/api call the backend client directly', () => {
    const allowed = (file) =>
      file.startsWith('src/shared/api/') ||
      /^src\/features\/[^/]+\/api\.(js|ts)$/.test(file) ||
      DIRECT_API.includes(file)
    const directApiViolations = local
      .filter((imp) => CLIENTS.includes(imp.target) && !allowed(imp.file))
      .map(describeImport)
    expect(directApiViolations).toEqual([])
  })
})
