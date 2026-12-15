import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { defineConfig } from 'vitest/config'

const here = path.dirname(fileURLToPath(import.meta.url))

// Unit tests of the frontend's own code: no server, no proxy, no .env.
export default defineConfig({
  resolve: {
    alias: { '@': path.resolve(here, 'src') },
  },
  test: {
    environment: 'node',
    include: ['tests/**/*.test.js'],
  },
})
