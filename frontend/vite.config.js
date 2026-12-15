import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const here = path.dirname(fileURLToPath(import.meta.url))

// A stamp for this build (and for each start of the dev server): the page compares it with the
// one the browser last ran and drops stale display caches when it changes (index.html).
const APP_BUILD = process.env.LOS_BUILD_ID || Date.now().toString(36)

const buildStampPlugin = () => ({
  name: 'los-build-stamp',
  transformIndexHtml: (html) => html.replaceAll('__APP_BUILD__', APP_BUILD),
})

// `vite dev` and `vite preview` send /api to the Django backend (LOS_API_URL, default
// http://127.0.0.1:8000), as nginx and Caddy do in production. Start it from backend/ with
// `manage.py runserver 127.0.0.1:8000`.
const DEFAULT_API_URL = 'http://127.0.0.1:8000'

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, here, '')
  const target = env.LOS_API_URL || DEFAULT_API_URL

  // changeOrigin false: the browser's Host travels on, as a same-domain reverse proxy sends it,
  // so Django's same-origin check compares the page's own origin with it.
  const apiProxy = {
    '/api': {
      target,
      changeOrigin: false,
      configure: (proxy) => {
        proxy.on('error', (error, req) => console.error(`[api-proxy] ${req.method} ${req.url}: ${error.message} (is Django running on ${target}?)`))
      },
    },
  }

  return {
    plugins: [react(), buildStampPlugin()],
    resolve: {
      alias: {
        '@': path.resolve(here, 'src'),
      },
    },
    server: {
      port: 3000,
      proxy: apiProxy,
    },
    preview: {
      proxy: apiProxy,
    },
  }
})
