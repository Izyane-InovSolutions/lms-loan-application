import os from 'node:os'
import path from 'node:path'
import { defineConfig } from 'vitest/config'

// Deliberately separate from vite.config.js, which copies .env into process.env: tests
// must never reach a real database, Redis, Blob store or mail server, whatever .env says.
export default defineConfig({
  resolve: {
    alias: { '@': path.resolve(process.cwd(), 'src') },
  },
  test: {
    environment: 'node',
    include: ['tests/**/*.test.js'],
    env: {
      LOS_PGLITE_DIR: 'memory://',
      LOS_LOCAL_BLOB_DIR: path.join(os.tmpdir(), `los-test-blob-${process.pid}`),
      LMS_PROVIDER: 'none',
      CRB_PROVIDER: 'demo',
      GEOCODER: '',
      DATABASE_URL: '',
      REDIS_URL: '',
      KV_REST_API_URL: '',
      KV_REST_API_TOKEN: '',
      UPSTASH_REDIS_REST_URL: '',
      UPSTASH_REDIS_REST_TOKEN: '',
      BLOB_READ_WRITE_TOKEN: '',
      EMAIL_HOST: 'invalid.invalid',
      EMAIL_PORT: '2525',
      LOS_DEMO_ENABLED: 'true',
      AI_PROVIDER: '',
      GEMINI_API_KEY: '',
      MISTRAL_API_KEY: '',
    },
    // PGlite takes a moment to boot and migrate on first use — in each file's first
    // beforeAll, with every file booting its own at once.
    testTimeout: 30000,
    hookTimeout: 30000,
    // One worker per two logical cores, about half Vitest's default. Each file boots its own
    // in-memory PGlite (isolation), and these CPU-bound boots slow one another down. On a laptop
    // with 12 logical cores, 11 at once took about 20 s each on mains power and 38 s on battery,
    // past the 30 s hook timeout above: the default passed on mains but timed out in up to 30
    // files on battery. With 6 workers the suite passes on both, and takes about as long.
    // `--maxWorkers` on the command line still overrides this.
    maxWorkers: Math.max(1, Math.floor(os.availableParallelism() / 2)),
  },
})
