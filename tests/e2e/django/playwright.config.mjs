// TEST-ONLY: the repo's browser suite (tests/e2e) against the Django backend.
//
//   E2E_BACKEND_URL=http://127.0.0.1:8000 E2E_REDIS_URL=redis://127.0.0.1:6379/0 \
//     npx playwright test --config tests/e2e/django/playwright.config.mjs
//
// Same tests, timeouts and browser as playwright.config.js (the Node run); only the web server
// differs: the production bundle under `vite preview` (vite.config.mjs here), proxying /api to
// Django. One-time codes are read from Django's Redis (E2E_REDIS_URL, see helpers.js).
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import base from '../../../playwright.config.js'

for (const name of ['E2E_BACKEND_URL', 'E2E_REDIS_URL']) {
  if (!process.env[name]) throw new Error(`Set ${name} for the Django browser tests (see tests/e2e/django/playwright.config.mjs)`)
}

const repo = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../..')
const vite = 'tests/e2e/django/vite.config.mjs'

export default {
  ...base,
  testDir: path.join(repo, 'tests/e2e'),
  outputDir: path.join(repo, 'test-results/django'),
  reporter: process.env.CI
    ? [['github'], ['list'], ['html', { open: 'never', outputFolder: path.join(repo, 'test-results/django-report') }]]
    : 'list',
  webServer: {
    ...base.webServer,
    // As the Node run: the test store folder .e2e/ is emptied first; then build, then serve.
    command: `node -e "require('fs').rmSync('.e2e',{recursive:true,force:true})" && npx vite build --config ${vite} --mode e2e --logLevel warn && npx vite preview --config ${vite} --mode e2e --port 4317 --strictPort`,
    cwd: repo,
    timeout: 300000,
  },
}
