import crypto from 'node:crypto'
import fs from 'node:fs'
import path from 'node:path'
import { describe, expect, it, vi } from 'vitest'
import { client, emailCode, PDF } from './helpers.js'

/*
 * Writes to one draft at the same time (api/_lib/draftLock.js). Every writer reads the whole
 * draft record, changes it and writes it back; without the lock, simultaneous uploads (or an
 * autosave during one) lost each other's documents.
 *
 * The store here behaves like Redis, not like the shared in-memory map of helpers.js: values are
 * copied on the way in and out, and every call yields, so concurrent requests really interleave.
 */
const map = new Map()
const tick = () => new Promise((resolve) => setImmediate(resolve))
const live = (key) => {
  const entry = map.get(key)
  if (entry?.expiresAt && Date.now() > entry.expiresAt) map.delete(key)
  return map.get(key)
}
const kv = {
  async get(key) {
    await tick()
    const entry = live(key)
    return entry ? structuredClone(entry.value) : null
  },
  async set(key, value, options = {}) {
    await tick()
    if (options.nx && live(key)) return null
    const expiresAt = options.ex ? Date.now() + options.ex * 1000 : options.px ? Date.now() + options.px : null
    map.set(key, { value: structuredClone(value), expiresAt })
    return 'OK'
  },
  async del(key) {
    await tick()
    map.delete(key)
  },
  async incr(key) {
    await tick()
    const value = (Number(live(key)?.value) || 0) + 1
    map.set(key, { value, expiresAt: live(key)?.expiresAt ?? null })
    return value
  },
  async expire(key, seconds) {
    const entry = live(key)
    if (entry) entry.expiresAt = Date.now() + seconds * 1000
  },
  async exists(key) {
    return live(key) ? 1 : 0
  },
}
vi.mock('../api/_lib/kv.js', () => ({ default: kv }))

// Switches for the failure cases: a store that stays busy, and a draft cleared while a file is stored.
const faults = { busy: false, clearDraftAfterPut: null }
vi.mock('../api/_lib/draftLock.js', async (importOriginal) => {
  const real = await importOriginal()
  return {
    ...real,
    withDraftLock: (email, fn) => (faults.busy ? Promise.reject(new real.DraftBusyError(`draftLock:${email}`)) : real.withDraftLock(email, fn)),
  }
})
vi.mock('../api/_lib/blob.js', async (importOriginal) => {
  const real = await importOriginal()
  return {
    ...real,
    putBlob: async (...args) => {
      const stored = await real.putBlob(...args)
      if (faults.clearDraftAfterPut) {
        map.delete(`draft:${faults.clearDraftAfterPut}`)
        faults.clearDraftAfterPut = null
      }
      return stored
    },
  }
})

const { default: documentsHandler } = await import('../api/draft/documents.js')
const { default: draftHandler } = await import('../api/draft/index.js')
const { default: verifyHandler } = await import('../api/otp/verify.js')
const { withLock, DraftBusyError } = await import('../api/_lib/draftLock.js')
const { createRedisKv } = await import('../api/_lib/redisKv.js')

const BLOB_DIR = process.env.LOS_LOCAL_BLOB_DIR
const pdf = (label) => Buffer.concat([PDF, Buffer.from(`% ${label}\n`)])

/** A verified draft with a token, as the wizard has after its first save. */
const newDraft = async ({ verified = true } = {}) => {
  const email = `race-${crypto.randomBytes(4).toString('hex')}@example.com`
  const token = crypto.randomBytes(24).toString('hex')
  const draft = {
    id: crypto.randomUUID(),
    loanType: 'personal',
    currentStep: 1,
    personalData: { personalInfo: { firstName: 'Ada', surname: 'Banda', email } },
    documents: {},
    ...(verified ? { verified: { channel: 'email', value: email, at: Date.now() } } : {}),
  }
  await kv.set(`draft:${email}`, draft, { ex: 3600 })
  await kv.set(`draftToken:${token}`, email, { ex: 3600 })
  return { email, token, auth: { authorization: `Bearer ${token}` } }
}
const upload = (auth, fieldKey, { filename = `${fieldKey.split('.').pop()}.pdf`, data = pdf(fieldKey), contentType = 'application/pdf' } = {}) =>
  client(documentsHandler).upload('/api/draft/documents', { filename, contentType, data, fields: { fieldKey } }, auth)
const stored = async (email) => (await kv.get(`draft:${email}`)).documents
const fileOf = (ref) => fs.readFileSync(path.join(BLOB_DIR, ref.pathname))
const filesIn = (email) => {
  const folder = path.join(BLOB_DIR, 'drafts', email)
  return fs.existsSync(folder) ? fs.readdirSync(folder) : []
}
const slots = (n) => Array.from({ length: n }, (_, i) => `personal.documents.custom.slot${i}`)

describe('simultaneous writes to one draft', () => {
  it.each([2, 5, 10, 20])('keeps all %i documents uploaded at the same moment, each record matching its file', async (n) => {
    const { email, auth } = await newDraft()
    await upload(auth, 'personal.documents.payslips') // already there before the burst
    const answers = await Promise.all(slots(n).map((key) => upload(auth, key)))
    expect(answers.map((a) => a.status)).toEqual(Array(n).fill(200))
    const documents = await stored(email)
    expect(Object.keys(documents).sort()).toEqual([...slots(n), 'personal.documents.payslips'].sort())
    for (const answer of answers) {
      expect(documents[answer.body.fieldKey].pathname).toBe(answer.body.pathname)
      expect(fileOf(documents[answer.body.fieldKey]).equals(pdf(answer.body.fieldKey))).toBe(true)
    }
    expect(new Set(Object.values(documents).map((ref) => ref.pathname)).size).toBe(n + 1)
    expect(filesIn(email)).toHaveLength(n + 1) // no file without a record
  })

  it('keeps every document when autosaves run during the uploads', async () => {
    const { email, auth } = await newDraft()
    const saves = Array.from({ length: 10 }, (_, i) =>
      client(draftHandler).put('/draft', { loanType: 'personal', currentStep: 2, personalData: { personalInfo: { firstName: `Ada ${i}`, surname: 'Banda', email } } }, auth)
    )
    const answers = await Promise.all([...slots(10).map((key) => upload(auth, key)), ...saves])
    expect(answers.map((a) => a.status)).toEqual(Array(20).fill(200))
    expect(Object.keys(await stored(email)).sort()).toEqual(slots(10).sort())
  })

  it('keeps documents uploaded while a resume code marks the draft confirmed', async () => {
    const { email, auth } = await newDraft({ verified: false })
    await emailCode(kv, 'resume', email, '246810')
    const [verify, ...uploads] = await Promise.all([client(verifyHandler).post('/otp/verify', { email, code: '246810' }), ...slots(5).map((key) => upload(auth, key))])
    expect(verify.status).toBe(200)
    expect(uploads.map((a) => a.status)).toEqual(Array(5).fill(200))
    const draft = await kv.get(`draft:${email}`)
    expect(draft.verified?.value).toBe(email)
    expect(Object.keys(draft.documents).sort()).toEqual(slots(5).sort())
  })

  it('ends uploads to one slot with one record that describes the file stored', async () => {
    const { email, auth } = await newDraft()
    const key = 'personal.documents.nrcCopy'
    const answers = await Promise.all(Array.from({ length: 6 }, (_, i) => upload(auth, key, { filename: 'nrc.pdf', data: pdf(`version ${i}`) })))
    expect(answers.map((a) => a.status)).toEqual(Array(6).fill(200))
    const ref = (await stored(email))[key]
    const last = answers.find((a) => a.body.uploadedAt === ref.uploadedAt)
    expect(fileOf(ref).length).toBe(last.body.size)
    expect(filesIn(email)).toEqual(['personal.documents.nrcCopy-nrc.pdf'])
  })
})

describe('failed uploads leave the draft and its files as they were', () => {
  it('refuses a file that is not a document, without touching the draft', async () => {
    const { email, auth } = await newDraft()
    await upload(auth, 'personal.documents.payslips')
    const before = await stored(email)
    const answer = await upload(auth, 'personal.documents.bankStatements', { filename: 'notes.txt', contentType: 'text/plain', data: Buffer.from('just text') })
    expect(answer.status).toBe(400)
    expect(await stored(email)).toEqual(before)
    expect(filesIn(email)).toEqual(['personal.documents.payslips-payslips.pdf'])
  })

  it('removes the new file when the draft was cleared while it was stored, and does not bring the draft back', async () => {
    const { email, auth } = await newDraft()
    faults.clearDraftAfterPut = email
    const answer = await upload(auth, 'personal.documents.payslips')
    expect(answer.status).toBe(404)
    expect(await kv.get(`draft:${email}`)).toBeNull()
    expect(filesIn(email)).toEqual([])
  })

  it('answers 503 busy when the draft stays locked, keeping the slot’s previous file and record', async () => {
    const { email, auth } = await newDraft()
    const key = 'personal.documents.payslips'
    const first = await upload(auth, key, { filename: 'pay.pdf', data: pdf('first') })
    faults.busy = true
    try {
      const second = await upload(auth, key, { filename: 'pay.pdf', data: pdf('second') })
      expect(second.status).toBe(503)
      expect(second.body.code).toBe('busy')
      const save = await client(draftHandler).put('/draft', { currentStep: 3 }, auth)
      expect(save.status).toBe(503)
    } finally {
      faults.busy = false
    }
    const ref = (await stored(email))[key]
    expect(ref.uploadedAt).toBe(first.body.uploadedAt)
    expect(fileOf(ref).equals(pdf('first'))).toBe(true)
    expect((await kv.get(`draft:${email}`)).currentStep).toBe(1)
  })
})

describe('the draft lock', () => {
  it('lets one holder in at a time, and frees the key after each', async () => {
    let inside = 0
    let most = 0
    const work = () =>
      withLock('draftLock:test-exclusive', async () => {
        inside += 1
        most = Math.max(most, inside)
        await new Promise((resolve) => setTimeout(resolve, 5))
        inside -= 1
      })
    await Promise.all(Array.from({ length: 8 }, work))
    expect(most).toBe(1)
    expect(await kv.get('draftLock:test-exclusive')).toBeNull()
  })

  it('gives up with DraftBusyError when the wait runs out, and never runs the work', async () => {
    await kv.set('draftLock:test-held', 'someone-else', { px: 60000 })
    const work = vi.fn()
    await expect(withLock('draftLock:test-held', work, { waitMs: 50 })).rejects.toBeInstanceOf(DraftBusyError)
    expect(work).not.toHaveBeenCalled()
    expect(await kv.get('draftLock:test-held')).toBe('someone-else') // another holder's lock is not released
  })

  it('releases its lock when the work fails', async () => {
    await expect(withLock('draftLock:test-throws', async () => { throw new Error('boom') })).rejects.toThrow('boom')
    expect(await kv.get('draftLock:test-throws')).toBeNull()
  })

  it('passes eval through to ioredis as Upstash takes it (script, keys, args)', async () => {
    const calls = []
    const wrapped = createRedisKv({ eval: async (...args) => calls.push(args) })
    await wrapped.eval('return 1', ['k1'], ['a', 'b'])
    expect(calls).toEqual([['return 1', 1, 'k1', 'a', 'b']])
  })
})
