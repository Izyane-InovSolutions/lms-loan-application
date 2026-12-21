// TEST-ONLY: loan buyouts, consolidation, top-ups and clearance letters through the real pages, the Django
// backend, its database and its workflow (backend/docs/LOAN_BUYOUT_UAT_SCENARIOS.md lists the scenarios).
//
// Needs a disposable parity stack (Postgres, Redis, Mailpit and Django), started so that Django asks the test
// edge who answers each route. From the repository's root, then from frontend/:
//
//   LOS_PROBE_URL=http://127.0.0.1:57191 bash backend/parity/stack.sh up 9
//   npx playwright test --config tests/e2e/buyouts/playwright.config.mjs
//
// E2E_SLOT picks another slot (its ports are offset by 10 × slot, as in stack.sh; LOS_PROBE_URL is then
// 57101 + 10 × slot). Never point this at a database that matters: it creates staff, rules and cases.
// The ordinary browser tests (playwright.config.js) leave this folder out.
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const offset = Number(process.env.E2E_SLOT || 9) * 10
const at = (port) => `http://127.0.0.1:${port + offset}`
export const STACK = { django: at(53002), edge: at(57101), lms: at(57102), site: `http://localhost:${57103 + offset}`, database: `postgres://los:parity@127.0.0.1:${55432 + offset}/los_parity` }

// The pages' /api goes to the edge, which hands it to Django (edge.mjs).
process.env.E2E_BACKEND_URL = STACK.edge
process.env.E2E_REDIS_URL = `redis://127.0.0.1:${56379 + offset}`
process.env.E2E_DATABASE_URL = STACK.database
process.env.E2E_EDGE_URL = STACK.edge
process.env.E2E_LMS_URL = STACK.lms
process.env.E2E_SITE_URL = STACK.site

const { default: base } = await import('../../../playwright.config.js')
const here = path.dirname(fileURLToPath(import.meta.url))
const frontend = path.resolve(here, '../../..')
const repo = path.resolve(frontend, '..')
const python = ['Scripts/python.exe', 'bin/python'].map((name) => path.join(repo, 'backend/.venv', name)).find((file) => fs.existsSync(file)) || 'python'
// E2E_REUSE=1 keeps servers that are already running, to try one scenario again without building the pages anew.
const reuse = process.env.E2E_REUSE === '1'
const service = (command, url) => ({ command, url, cwd: repo, reuseExistingServer: reuse, timeout: 60000 })

export default {
  ...base,
  testDir: here,
  testIgnore: [],
  outputDir: path.join(frontend, 'test-results/buyouts'),
  // Each scenario is a whole loan, with up to five people in it.
  timeout: 1200000,
  // A parity stack has no worker: each request sends its own emails, one by one, before it answers.
  // On a computer short of memory that has taken more than a minute, so these limits only catch what is stuck.
  expect: { timeout: 180000 },
  reporter: process.env.CI ? [['github'], ['list'], ['html', { open: 'never', outputFolder: path.join(frontend, 'test-results/buyouts-report') }]] : 'list',
  // Its own port: Windows may have reserved 4317, and another run of the browser tests may be using it.
  use: { ...base.use, baseURL: STACK.site, actionTimeout: 60000 },
  webServer: [
    service(`node frontend/tests/e2e/buyouts/edge.mjs ${new URL(STACK.edge).port} ${STACK.django}`, `${STACK.edge}/__edge`),
    service(`"${python}" backend/tests/lms_simulator.py ${new URL(STACK.lms).port}`, `${STACK.lms}/simulator/state`),
    { ...base.webServer, command: base.webServer.command.replace('--port 4317', `--port ${new URL(STACK.site).port}`), url: STACK.site, reuseExistingServer: reuse },
  ],
}
