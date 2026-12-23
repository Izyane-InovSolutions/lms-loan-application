// Test vectors from the real Node code, for backend/tests/test_security_compat.py.
//
// Run from the repo root with explicit env (never .env files):
//   env -i PATH="$PATH" SYSTEMROOT="$SYSTEMROOT" LOS_SECRETS_KEY=compat-vectors-key node backend/tests/vectors/make_vectors.mjs
//
// It imports api/_lib/... as is. Randomness (salts, IVs, tokens) is made deterministic by
// replacing crypto.randomBytes on the shared node:crypto module, so Python must reproduce the
// exact bytes, not just accept them. No database or Redis is touched: createSession runs against
// a stand-in db handle (globalThis.__losDb), and redisKv against a stand-in client.
// Writes backend/tests/vectors/vectors.json.

import crypto from 'node:crypto'
import { readFileSync, writeFileSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const here = path.dirname(fileURLToPath(import.meta.url))
const repo = path.resolve(here, '../../..')
const KEY = 'compat-vectors-key'
if (process.env.LOS_SECRETS_KEY !== KEY) throw new Error(`Run with LOS_SECRETS_KEY=${KEY}`)
for (const name of ['NODE_ENV', 'VERCEL', 'SESSION_COOKIE_SECURE', 'CLIENT_IP_HEADER', 'DATABASE_URL', 'REDIS_URL']) delete process.env[name]

// ---- deterministic randomness ----------------------------------------------------------------
const realRandomBytes = crypto.randomBytes
let queue = []
crypto.randomBytes = (n, ...rest) => {
  if (rest.length || !queue.length) return realRandomBytes(n, ...rest)
  const next = queue.shift()
  if (next.length !== n) throw new Error(`queued ${next.length} bytes, asked for ${n}`)
  return next
}
const bytes = (n, seed) => Buffer.from(Array.from({ length: n }, (_, i) => (seed * 31 + i * 7) & 255))
const withBytes = async (list, fn) => {
  queue = [...list]
  try {
    return await fn()
  } finally {
    if (queue.length) throw new Error('unused queued bytes')
    queue = []
  }
}

const lib = (p) => import(path.join(repo, p).replace(/\\/g, '/').replace(/^([A-Za-z]):/, 'file:///$1:'))
const password = await lib('api/_lib/auth/password.js')
const tokens = await lib('api/_lib/auth/tokens.js')
const token = await lib('api/_lib/token.js')
const secrets = await lib('api/_lib/secrets.js')
const signing = await lib('api/_lib/signing.js')
const privacy = await lib('api/_handlers/privacy.js')
const totp = await lib('api/_lib/auth/totp.js')
const sessions = await lib('api/_lib/auth/sessions.js')
const http = await lib('api/_lib/http.js')
const rateLimit = await lib('api/_lib/rateLimit.js')
const redisKv = await lib('api/_lib/redisKv.js')

const attempt = async (fn) => {
  try {
    return { ok: await fn() }
  } catch (error) {
    return { error: error.message, code: error.code ?? null, status: error.status ?? null }
  }
}

const out = { key: KEY }

// ---- passwords -------------------------------------------------------------------------------
const passwordInputs = ['correct horse battery staple', 'Zambia-2026!Lusaka', 'pässwörd-ünïcödé', 'emoji 😀 password ok', 'x'.repeat(128), '  spaces  around  ']
out.passwordHashes = []
for (const [i, pw] of passwordInputs.entries()) {
  const salt = bytes(16, i + 1)
  const stored = await withBytes([salt], () => password.hashPassword(pw))
  out.passwordHashes.push({ password: pw, salt: salt.toString('hex'), stored })
}
const validationInputs = ['a'.repeat(11), 'a'.repeat(12), 'a'.repeat(128), 'a'.repeat(129), 'a'.repeat(10) + '😀', 'a'.repeat(127) + '😀', 'a'.repeat(126) + '😀', '', 12345678901234, null]
out.passwordValidation = []
for (const input of validationInputs) out.passwordValidation.push({ input, result: await attempt(() => password.validatePassword(input) ?? 'valid') })
const good = out.passwordHashes[0].stored
const [goodSalt, goodHash] = good.split(':')
const verifyCases = [
  [passwordInputs[0], good],
  ['wrong password here', good],
  [passwordInputs[0], `${good}:extra`],
  [passwordInputs[0], `${goodSalt}:${goodHash.toUpperCase()}`],
  [passwordInputs[0], `${goodSalt}:${goodHash.slice(0, 64)}`],
  [passwordInputs[0], `${goodSalt}:${goodHash.slice(0, 63)}`],
  [passwordInputs[0], `${goodSalt}:${goodHash.slice(0, 10)}zz${goodHash.slice(12)}`],
  [passwordInputs[0], `${goodSalt}:zz`],
  [passwordInputs[0], 'nocolon'],
  [passwordInputs[0], `:${goodHash}`],
  [passwordInputs[0], `${goodSalt}:`],
  [passwordInputs[0], ''],
  [passwordInputs[0], null],
  ['y'.repeat(129), good],
  [42, good],
]
out.passwordVerify = []
for (const [pw, stored] of verifyCases) out.passwordVerify.push({ password: pw, stored, result: await attempt(() => password.verifyPassword(pw, stored)) })

// ---- tokens ----------------------------------------------------------------------------------
out.newTokens = []
for (const seed of [1, 2, 250]) {
  const raw = bytes(32, seed)
  out.newTokens.push({ bytes: raw.toString('hex'), token: await withBytes([raw], () => tokens.newToken()) })
}
out.generateTokens = []
for (const seed of [3, 4]) {
  const raw = bytes(24, seed)
  out.generateTokens.push({ bytes: raw.toString('hex'), token: await withBytes([raw], () => token.generateToken()) })
}
out.hashToken = ['', 'abc', 'BwcHBwcHBwcHBwcHBwcHBwcHBwcHBwcHBwcHBwcHBwc', 'ünïcödé 😀', 'lone \ud83d surrogate', 12345].map((input) => ({ input, hash: tokens.hashToken(input) }))
out.normalizeEmail = [' A@B.CO ', 'a@b', 'a b@c.co', 'x@y.z\n', '﻿user@site.org', 'a@b.c', ['list@x.co'], null, '', 'İSTANBUL@x.co', 'a b@c.co'].map((input) => ({ input, result: token.normalizeEmail(input) }))
out.otpCodeSamples = Array.from({ length: 5 }, () => token.generateOtpCode())
out.referralSamples = Array.from({ length: 5 }, () => tokens.newReferralCode())

// ---- secrets ---------------------------------------------------------------------------------
const plains = ['s3cret', 'pässwörd 😀', 'a'.repeat(100), '{"json":true}', 0, false, 123.5]
out.encrypt = []
for (const [i, plain] of plains.entries()) {
  const iv = bytes(12, i + 10)
  out.encrypt.push({ plain, iv: iv.toString('base64'), stored: await withBytes([iv], () => secrets.encryptSecret(plain)) })
}
out.encryptNull = [null, '', undefined].map((plain) => secrets.encryptSecret(plain))
out.encryptRandom = plains.slice(0, 3).map((plain) => ({ plain, stored: secrets.encryptSecret(plain) }))
const sample = out.encrypt[0].stored
const [, , ivB64, tagB64, dataB64] = sample.split(':')
const tag = Buffer.from(tagB64, 'base64')
const iv = Buffer.from(ivB64, 'base64')
const data = Buffer.from(dataB64, 'base64')
const decryptCases = [
  sample,
  `${sample}:extra:parts`,
  `enc:v1:${ivB64.replace(/=+$/, '')}:${tagB64.replace(/=+$/, '')}:${dataB64.replace(/=+$/, '')}`,
  `enc:v1:${iv.toString('base64url')}:${tag.toString('base64url')}:${data.toString('base64url')}`,
  `enc:v1:${ivB64} :${tagB64}\n:${dataB64}`,
  `enc:v1:${ivB64}:${tag.subarray(0, 12).toString('base64')}:${dataB64}`,
  `enc:v1:${ivB64}:${tag.subarray(0, 11).toString('base64')}:${dataB64}`,
  `enc:v1:${ivB64}:${tagB64}:${Buffer.from(data.map((b, i) => (i === 0 ? b ^ 1 : b))).toString('base64')}`,
  `enc:v1:${ivB64}:${tagB64}`,
  'enc:v1:',
  'plain text credential',
  'ENC:V1:abc',
  '',
  null,
  42,
]
out.decrypt = decryptCases.map((stored) => ({ stored, result: secrets.decryptSecret(stored) }))
// A value encrypted under the development key, read with the configured one (wrong key → null).
process.env.LOS_SECRETS_KEY = ''
const devEncrypted = await withBytes([bytes(12, 99)], () => secrets.encryptSecret('dev secret'))
process.env.LOS_SECRETS_KEY = KEY
out.devKey = { stored: devEncrypted, decryptWithConfiguredKey: secrets.decryptSecret(devEncrypted) }
out.sealKeys = {}
for (const [label, env] of [['configured', KEY], ['padded', `  ${KEY}\n`], ['bom', `﻿${KEY}`], ['dev', '']]) {
  process.env.LOS_SECRETS_KEY = env
  out.sealKeys[label] = { env, signature: secrets.sealKey('signature').toString('hex'), subject: secrets.sealKey('data-request-subject').toString('hex'), encrypted: await withBytes([bytes(12, 5)], () => secrets.encryptSecret('k')) }
}
process.env.LOS_SECRETS_KEY = ''
process.env.NODE_ENV = 'production'
out.deployedWithoutKey = {
  sealKey: secrets.sealKey('signature'),
  decrypt: secrets.decryptSecret(sample),
  encrypt: await attempt(() => secrets.encryptSecret('x')),
  hashSubject: await attempt(() => privacy.hashSubject('a@b.co')),
}
delete process.env.NODE_ENV
process.env.LOS_SECRETS_KEY = KEY

// ---- seal ------------------------------------------------------------------------------------
// sealedFields is private to signing.js: evaluate its own source text, unchanged.
const signingSource = readFileSync(path.join(repo, 'api/_lib/signing.js'), 'utf8')
const start = signingSource.indexOf('const sealedFields = ')
const end = signingSource.indexOf('const sealOf = ')
if (start < 0 || end < start) throw new Error('sealedFields not found in signing.js')
const sealedFields = new Function('crypto', `return (${signingSource.slice(start + 'const sealedFields = '.length, end).trim()})`)(crypto)

const png = `data:image/png;base64,${Buffer.from([0x89, 0x50, 0x4e, 0x47, 1, 2, 3]).toString('base64')}`
const sealRows = [
  { id: '0b6f3c1e-5d1a-4c3b-9a7e-2f4d6b8c0a11', applicationId: '7f1e2d3c-4b5a-4968-8776-655443322110', signerName: 'Jane Banda', signerEmail: 'jane@example.com', method: 'drawn', image: png, codeVerified: true, capturedBy: null, ip: null, documents: [], signedAt: '2026-12-03T10:15:42.123Z' },
  {
    id: '1c7a4d2f-6e2b-4d4c-8b8f-3a5e7c9d1b22',
    applicationId: '8a2f3e4d-5c6b-4a79-9887-766554433221',
    signerName: 'Chilufya Mwansa — “Ñoño” 日本 😀',
    signerEmail: 'chilufya@exämple.zm',
    method: 'typed',
    image: png,
    codeVerified: false,
    capturedBy: '9b3a4f5e-6d7c-4b8a-a998-877665544332',
    ip: '::ffff:10.0.0.1',
    userAgent: 'not sealed',
    documents: [
      { kind: 'offer_letter', label: 'Offer letter', documentId: 'aaaaaaaa-0000-4000-8000-000000000001', sha256: 'a'.repeat(64), signedDocumentId: 'bbbbbbbb-0000-4000-8000-000000000002', signedSha256: 'b'.repeat(64), templateVersion: 3 },
      { kind: 'loan_agreement', documentId: 'cccccccc-0000-4000-8000-000000000003', sha256: 'c'.repeat(64), templateVersion: null },
    ],
    signedAt: '2026-01-02T03:04:05.000Z',
  },
  { id: 'q"uote\\back/slash', applicationId: 'ctl\u0000\u0001\u001f\u007f\b\f\n\r\t', signerName: 'line sep  lone \ud83d', signerEmail: '<script>&amp;', method: 'drawn', image: '', codeVerified: 1, capturedBy: undefined, ip: '203.0.113.9', documents: null, signedAt: '1999-12-31T23:59:59.999Z' },
  { id: 'nums', applicationId: 'x', signerName: 'n', signerEmail: 'e', method: 'typed', image: null, codeVerified: 'yes', capturedBy: null, ip: null, documents: [{ kind: 1.5e21, documentId: 0.000001, sha256: -0, signedDocumentId: 1e-7, signedSha256: 123456789012345680000 }, { kind: 0.1, documentId: 100, sha256: 2 ** 53 + 2, signedDocumentId: true, signedSha256: false }], signedAt: '2026-12-03T10:15:42.001Z' },
  { id: 'empty-doc', applicationId: 'x', signerName: '', signerEmail: '', method: '', image: 'not a data url', codeVerified: 0, capturedBy: null, ip: '', documents: [{}], signedAt: '0001-01-01T00:00:00.000Z' },
]
out.seal = []
for (const row of sealRows) {
  const record = { ...row, signedAt: new Date(row.signedAt) }
  const fields = sealedFields(record)
  const seal = crypto.createHmac('sha256', secrets.sealKey('signature')).update(fields).digest('hex')
  const valid = signing.verifySeal({ ...record, seal })
  if (valid !== true) throw new Error(`verifySeal disagrees for ${row.id}`)
  const tampered = signing.verifySeal({ ...record, signerName: `${record.signerName}x`, seal })
  out.seal.push({ row, fields, seal, verifyTampered: tampered })
}
out.verifySealEdge = { unsealed: signing.verifySeal({ ...sealRows[0], signedAt: new Date(sealRows[0].signedAt), seal: null }), wrongLength: signing.verifySeal({ ...sealRows[0], signedAt: new Date(sealRows[0].signedAt), seal: 'abc' }), noRow: signing.verifySeal(null) }
out.subjectHash = [' Jane@Example.COM ', 'jane@example.com', 'ünï@x.co'].map((email) => ({ email, hash: privacy.hashSubject(email) }))

// ---- JS formatting primitives ------------------------------------------------------------------
const numbers = [0, -0, 1, -1, 1.5, 0.1, 0.000001, 1e-7, 123e-20, 1e21, 1.5e21, 1e20, 123456789012345680000, 2 ** 53, 2 ** 53 + 2, 2 ** 64, 5e-324, 1.7976931348623157e308, 100, 0.3, 1 / 3, 4.35, 0.000123, 12345.6789, NaN, Infinity, -Infinity]
out.numbers = numbers.map((n) => ({ value: Number.isFinite(n) ? n : String(n), json: JSON.stringify(n), string: String(n) }))
out.pgTimestamps = ['2026-12-03 10:15:42.123456+00', '2026-12-03 10:15:42.58+00', '2026-12-03 10:15:42.9999+00', '2026-12-03 10:15:42+00', '2026-12-03 12:15:42.5+02', '2026-12-03 10:15:42.0005+00', '1969-12-31 23:59:59.9995+00'].map((text) => ({ text, iso: new Date(text).toISOString() }))
out.jsonStrings = ['plain', 'ünï 日本 😀', '"\\/', '\u0000\u001f\u007f\u0080  ', 'lone \ud800 and \udfff', '😀'].map((s) => ({ value: s, json: JSON.stringify(s) }))

// ---- TOTP ------------------------------------------------------------------------------------
const rfcSecret = totp.base32Encode(Buffer.from('12345678901234567890'))
const secretsForTotp = [rfcSecret, 'JBSWY3DPEHPK3PXP', 'jbsw y3dp ehpk 3pxp==']
const times = [59000, 1111111109000, 1111111111000, 1234567890000, 2000000000000, 20000000000000, 1764763200123]
out.totp = { rfcSecret, codes: [] }
for (const secret of secretsForTotp) for (const t of times) out.totp.codes.push({ secret, time: t, code: totp.totpCode(secret, t) })
const now = 1764763200123
const s0 = 'JBSWY3DPEHPK3PXP'
const at = (offset) => totp.totpCode(s0, now + offset * 30000)
out.totp.match = [at(0), at(-1), at(1), at(2), at(-2), ` ${at(0).slice(0, 3)} ${at(0).slice(3)} `, '12345', '1234567', 'abcdef', '', null, Number(at(0))].map((code) => ({ secret: s0, now, code, step: totp.matchTotp(s0, code, now) }))
out.totp.base32Encode = [0, 1, 2, 3, 4, 5, 6, 7, 20].map((n) => ({ hex: bytes(n, n).toString('hex'), text: totp.base32Encode(bytes(n, n)) }))
out.totp.base32Decode = ['MZXW6YTBOI', 'mzxw6ytboi======', ' MZXW 6YTB OI\n', 'MZXW6YTBOI=  ', 'MZXW1', 'M', ''].map((text) => {
  try {
    return { text, hex: totp.base32Decode(text).toString('hex') }
  } catch (error) {
    return { text, error: error.message }
  }
})
out.totp.otpauth = [
  { secret: s0, email: 'a+b@x.co' },
  { secret: s0, email: 'jane@example.com', issuer: 'Zed Bank & Co / Lusaka (ü) 100%' },
].map((args) => ({ args, url: totp.otpauthUrl(args) }))
const recoverySeeds = Array.from({ length: 10 }, (_, i) => bytes(5, i + 40))
const recovery = await withBytes(recoverySeeds, () => totp.newRecoveryCodes())
out.totp.recovery = { bytes: recoverySeeds.map((b) => b.toString('hex')), ...recovery }
out.totp.useRecovery = [recovery.codes[0], recovery.codes[1].toLowerCase(), recovery.codes[2].replace('-', ''), 'AAAA-BBBB', '', null].map((code) => ({ code, remaining: totp.useRecoveryCode(recovery.hashes, code) }))
out.totp.useRecoveryNotArray = totp.useRecoveryCode(null, recovery.codes[0])

// ---- sessions: cookies and the inserted row (stand-in db) ----------------------------------------
const inserted = []
const fakeDb = {
  insert: () => ({ values: async (values) => inserted.push(values) }),
  update: () => ({ set: () => ({ where: async () => {} }) }),
  delete: () => ({ where: async () => {} }),
}
globalThis.__losDb = Promise.resolve(fakeDb)
const fakeRes = () => {
  const headers = {}
  return { headers, setHeader: (name, value) => (headers[name.toLowerCase()] = value) }
}
const longUa = 'U'.repeat(299) + '😀' + 'tail'
out.sessions = { create: [], clear: [] }
for (const [secure, nodeEnv] of [['', ''], ['', 'production'], ['true', ''], [' TRUE ', ''], ['false', 'production'], ['False', ''], ['yes', '']]) {
  process.env.SESSION_COOKIE_SECURE = secure
  if (nodeEnv) process.env.NODE_ENV = nodeEnv
  else delete process.env.NODE_ENV
  for (const role of ['admin', 'customer']) {
    const raw = bytes(32, role.length + secure.length)
    const res = fakeRes()
    const before = Date.now()
    const result = await withBytes([raw], () => attempt(() => sessions.createSession({ headers: { 'user-agent': longUa, 'x-forwarded-for': '198.51.100.7, 10.0.0.1' }, socket: { remoteAddress: '127.0.0.1' } }, res, { id: 'u1', role })))
    const row = inserted.pop()
    if (result.error) queue = []
    out.sessions.create.push({
      secure,
      nodeEnv,
      role,
      bytes: raw.toString('hex'),
      cookie: res.headers['set-cookie'] ?? null,
      error: result.error ?? null,
      row: row ? { id: row.id, userId: row.userId, ip: row.ip, userAgent: row.userAgent, lifetimeMs: Math.round((row.expiresAt.getTime() - before) / 1000) * 1000 } : null,
    })
  }
  const res = fakeRes()
  const cleared = await attempt(() => sessions.destroySession({ headers: {} }, res))
  out.sessions.clear.push({ secure, nodeEnv, cookie: res.headers['set-cookie'] ?? null, error: cleared.error ?? null })
}
delete process.env.SESSION_COOKIE_SECURE
delete process.env.NODE_ENV
delete globalThis.__losDb

out.parseCookies = ['', 'los_session=abc', 'a=1; los_session=x%20y%3D; b', ' los_session = spaced ', 'los_session=first; los_session=second', 'flag; =empty; k=v=w', 'los_session=%E6%97%A5', 'bad=%E6%97; los_session=ok', 'bad=%zz', 'x=%', 'los_session=+plus+', 'los_session='].map((header) => {
  try {
    return { header, cookies: http.parseCookies({ headers: { cookie: header } }) }
  } catch (error) {
    return { header, error: error.name }
  }
})

// ---- client IP and rate keys -----------------------------------------------------------------------
const ipCases = [
  [{}, '', '10.9.8.7'],
  [{ 'x-forwarded-for': '203.0.113.5' }, '', '10.9.8.7'],
  [{ 'x-forwarded-for': ' 203.0.113.5 , 10.0.0.1' }, '', '10.9.8.7'],
  [{ 'x-forwarded-for': ', 10.0.0.1' }, '', '10.9.8.7'],
  [{ 'x-forwarded-for': '203.0.113.5', 'cf-connecting-ip': '198.51.100.1' }, 'CF-Connecting-IP ', '10.9.8.7'],
  [{ 'x-forwarded-for': '203.0.113.5' }, 'cf-connecting-ip', '10.9.8.7'],
  [{ 'x-forwarded-for': '203.0.113.5' }, 'cf-connecting-ip', undefined],
  [{}, '', undefined],
  [{ 'x-real-ip': '2001:db8::1' }, 'x-real-ip', '10.9.8.7'],
]
out.clientIp = ipCases.map(([headers, configured, remote]) => {
  process.env.CLIENT_IP_HEADER = configured
  const req = { headers, socket: remote ? { remoteAddress: remote } : undefined }
  return { headers, clientIpHeader: configured, remoteAddress: remote ?? null, ip: http.clientIp(req), ipOf: rateLimit.ipOf(req) }
})
delete process.env.CLIENT_IP_HEADER
out.rateKeys = [
  ['login', 'jane@example.com|203.0.113.5'],
  ['login-ip', 'unknown'],
  ['otp-fail-email', 'ünï@x.co'],
  ['2fa-fail', '0b6f3c1e-5d1a-4c3b-9a7e-2f4d6b8c0a11'],
  ['kyc-lookup-id', 'nrc:123456/78/1'],
  ['forgot', 5],
  ['zra-applicant', null],
].map(([scope, value]) => ({ scope, value, key: rateLimit.rateKey(scope, value) }))

// ---- KV encoding (stand-in ioredis client) -------------------------------------------------------
const calls = []
const store = new Map()
const fakeClient = {
  set: async (...args) => (calls.push(args), store.set(args[0], args[1]), 'OK'),
  get: async (key) => (store.has(key) ? store.get(key) : null),
  del: async (...keys) => keys.length,
  incr: async () => 1,
  expire: async () => 1,
  exists: async () => 0,
}
const kv = redisKv.createRedisKv(fakeClient)
const kvValues = [
  ['s', 'jane@example.com', {}],
  ['n', 1, {}],
  ['numstr', '123', {}],
  ['f', 1.0, { ex: 60 }],
  ['obj', { id: 'x', code: '123456', createdAt: 1764763200123, nested: { a: [1, 'b', null, true] } }, { ex: 600 }],
  ['uni', { name: 'Ñoño 日本 😀', ctl: '\u0000\n' }, { px: 1500 }],
  ['keep', ['a'], { keepTtl: true }],
  ['nx', 'owner-uuid', { ex: 180, nx: true }],
  ['xx', true, { xx: true }],
  ['both', null, { ex: 2, px: 5, nx: true, xx: true }],
  ['zero', 0, { ex: 0 }],
  ['float', 0.1, {}],
]
out.kvSet = []
for (const [key, value, options] of kvValues) {
  await kv.set(key, value, options)
  out.kvSet.push({ key, value, options, args: calls.pop().map(String) })
}
out.kvGet = []
for (const raw of ['"jane"', '1', '"1"', '{"a":1}', 'not json', '[1,2', 'NaN', 'true', 'null', ' 42 ', '1.0', '""', '']) {
  store.set('raw', raw)
  out.kvGet.push({ raw, value: await kv.get('raw') })
}
out.kvGet.push({ raw: null, value: await kv.get('missing') })

writeFileSync(path.join(here, 'vectors.json'), JSON.stringify(out, null, 1) + '\n')
console.log(`vectors.json: ${Object.keys(out).length} groups`)
process.exit(0)
