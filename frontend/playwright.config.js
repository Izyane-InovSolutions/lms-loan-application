import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { defineConfig } from '@playwright/test'

/*
 * Browser tests of the real app against the Django backend: `npm run test:e2e`.
 *
 *   E2E_BACKEND_URL=http://127.0.0.1:8000 E2E_REDIS_URL=redis://127.0.0.1:6379/0 npm run test:e2e
 *
 * The production bundle (mode e2e: .env.e2e's VITE_ flags, such as demo sign-in) is built and
 * served by `vite preview` (tests/e2e/vite.config.js), with /api proxied to Django. One-time codes
 * are read from Django's Redis (E2E_REDIS_URL, tests/e2e/helpers.js). Locally the installed Google
 * Chrome is used, so nothing is downloaded; CI installs Playwright's Chromium instead.
 */
for (const name of ['E2E_BACKEND_URL', 'E2E_REDIS_URL']) {
  if (!process.env[name]) throw new Error(`Set ${name} for the browser tests (see playwright.config.js)`)
}

const here = path.dirname(fileURLToPath(import.meta.url))
const PORT = 4317
const VITE = 'tests/e2e/vite.config.js'

export default defineConfig({
  testDir: 'tests/e2e',
  // The loan buyout scenarios need a disposable stack, so they have a configuration of their own (tests/e2e/buyouts).
  testIgnore: '**/buyouts/**',
  timeout: 90000,
  expect: { timeout: 15000 },
  fullyParallel: false,
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [['github'], ['list'], ['html', { open: 'never' }]] : 'list',
  use: {
    baseURL: `http://localhost:${PORT}`,
    channel: process.env.CI ? undefined : 'chrome',
    viewport: { width: 1280, height: 900 },
    geolocation: { latitude: -15.4167, longitude: 28.2833, accuracy: 25 },
    permissions: ['geolocation'],
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  webServer: {
    command: `npx vite build --config ${VITE} --mode e2e --logLevel warn && npx vite preview --config ${VITE} --mode e2e --port ${PORT} --strictPort`,
    cwd: here,
    url: `http://localhost:${PORT}`,
    reuseExistingServer: false,
    timeout: 300000,
  },
})
