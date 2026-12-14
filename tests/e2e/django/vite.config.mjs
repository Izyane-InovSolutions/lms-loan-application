// TEST-ONLY: the browser tests against the Django backend (CI job "Browser tests (Django backend)").
//
// The production bundle (`vite build`; mode e2e for the same VITE_ flags as the Node browser job,
// such as demo sign-in) served by `vite preview`, with /api proxied to E2E_BACKEND_URL, the way a
// same-domain reverse proxy would send it. Node's in-process API handlers (local-api-dev) and its
// blob middleware are removed; anything under /api or /local-blob that is not proxied is answered
// 599 and logged as [TRIPWIRE], so no request can be served by Node.
//
// E2E_PROXY_LOG (optional): a file that gets one line per proxied request, with the answering
// server, and any tripwire hit; CI checks it after the run.
import fs from 'node:fs'
import path from 'node:path'
import base from '../../../vite.config.js'

const BACKEND = process.env.E2E_BACKEND_URL
if (!BACKEND) throw new Error('Set E2E_BACKEND_URL to the Django server, e.g. http://127.0.0.1:8000')
const LOG = process.env.E2E_PROXY_LOG
const log = (line) => LOG && fs.appendFileSync(LOG, `${new Date().toISOString()} ${line}\n`)

export default async (env) => {
  const config = await base(env)
  config.plugins = config.plugins.filter((plugin) => !['local-api-dev', 'local-blob-static'].includes(plugin?.name))
  config.plugins.push({
    name: 'e2e-api-tripwire',
    configurePreviewServer(server) {
      return () =>
        server.middlewares.use((req, res, next) => {
          if (!req.url.startsWith('/api') && !req.url.startsWith('/local-blob')) return next()
          log(`[TRIPWIRE] unproxied ${req.method} ${req.url}`)
          res.statusCode = 599
          res.end('not proxied')
        })
    },
  })
  // Inside .e2e/, which the test run empties first and git ignores; never the deployable dist/.
  config.build = { ...config.build, outDir: path.resolve('.e2e/dist-django'), emptyOutDir: true }
  config.preview = {
    proxy: {
      '/api': {
        target: BACKEND,
        changeOrigin: false, // the browser's Host travels on, as a same-domain reverse proxy sends it
        configure: (proxy) => {
          proxy.on('proxyRes', (res, req) => log(`[proxy] ${req.method} ${req.url.split('?')[0]} -> ${res.statusCode} server=${res.headers.server || '-'}`))
          proxy.on('error', (error, req) => log(`[proxy-error] ${req.method} ${req.url} ${error.message}`))
        },
      },
    },
  }
  return config
}
