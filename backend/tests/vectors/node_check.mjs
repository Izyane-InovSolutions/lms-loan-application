// Runs Python-made values through the real Node code, for backend/tests/test_security_compat.py.
//
//   node backend/tests/vectors/node_check.mjs <ops.json> <results.json>
//
// <ops.json> is a list of { op, ... }; <results.json> gets one { ok } or { error } per op.
// Env is passed explicitly by the test (LOS_SECRETS_KEY, and DATABASE_URL / REDIS_URL of a parity
// stack for the session and KV ops); .env files are never read.

import { readFileSync, writeFileSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const here = path.dirname(fileURLToPath(import.meta.url))
const repo = path.resolve(here, '../../..')
const lib = (p) => import(path.join(repo, p).replace(/\\/g, '/').replace(/^([A-Za-z]):/, 'file:///$1:'))

const [opsFile, resultsFile] = process.argv.slice(2)
const ops = JSON.parse(readFileSync(opsFile, 'utf8'))

const password = await lib('api/_lib/auth/password.js')
const secrets = await lib('api/_lib/secrets.js')
const signing = await lib('api/_lib/signing.js')
const privacy = await lib('api/_handlers/privacy.js')
const totp = await lib('api/_lib/auth/totp.js')

const request = (headers = {}) => ({ headers, socket: { remoteAddress: '127.0.0.1' } })
let kvModule = null
const kv = async () => (kvModule ||= (await lib('api/_lib/kv.js')).default)

const handlers = {
  verifyPassword: ({ password: pw, stored }) => password.verifyPassword(pw, stored),
  decrypt: ({ stored }) => secrets.decryptSecret(stored),
  verifySeal: ({ row }) => signing.verifySeal({ ...row, signedAt: new Date(row.signedAt) }),
  hashSubject: ({ email }) => privacy.hashSubject(email),
  matchTotp: ({ secret, code, now }) => totp.matchTotp(secret, code, now),
  createSession: async ({ user, headers }) => {
    const sessions = await lib('api/_lib/auth/sessions.js')
    const res = { headers: {}, setHeader(name, value) { this.headers[name.toLowerCase()] = value } }
    await sessions.createSession(request(headers), res, user)
    return res.headers['set-cookie']
  },
  getSessionUser: async ({ cookie }) => {
    const sessions = await lib('api/_lib/auth/sessions.js')
    const user = await sessions.getSessionUser(request({ cookie }))
    return user ? { id: user.id, email: user.email, status: user.status } : null
  },
  kvSet: async ({ key, value, options }) => (await kv()).set(key, value, options || {}),
  kvGet: async ({ key }) => (await kv()).get(key),
  checkOtp: async ({ email, code, purpose, headers }) => {
    const otp = await lib('api/_lib/otp.js')
    return otp.checkOtp({ email, code, purpose, req: request(headers) })
  },
  countAttempt: async ({ key, window }) => (await lib('api/_lib/rateLimit.js')).countAttempt(key, window),
}

const results = []
for (const op of ops) {
  try {
    const value = await handlers[op.op](op)
    results.push({ ok: value === undefined ? null : value })
  } catch (error) {
    results.push({ error: error.message })
  }
}
writeFileSync(resultsFile, JSON.stringify(results))
process.exit(0)
