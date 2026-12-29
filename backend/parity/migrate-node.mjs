// The reference Drizzle migrator with explicit test configuration only. Never load .env files.
import { fileURLToPath } from 'node:url'
import pg from 'pg'
import { drizzle } from 'drizzle-orm/node-postgres'
import { migrate } from 'drizzle-orm/node-postgres/migrator'

const url = new URL(process.env.DATABASE_URL || 'about:blank')
if (!['postgres:', 'postgresql:'].includes(url.protocol)
    || !['127.0.0.1', 'localhost', '[::1]', '::1'].includes(url.hostname)
    || !['/los_parity', '/los_schema_node', '/los_schema_fresh'].includes(url.pathname)) {
  throw new Error('The parity migrator requires an explicitly configured local test database.')
}
const pool = new pg.Pool({ connectionString: url.href, max: 1 })
try {
  await migrate(drizzle(pool), { migrationsFolder: fileURLToPath(new URL('../../api/_lib/db/migrations', import.meta.url)) })
  console.log('Migrations applied.')
} finally {
  await pool.end()
}
