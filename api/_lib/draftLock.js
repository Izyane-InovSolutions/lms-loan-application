import crypto from 'node:crypto'
import kv from './kv.js'

/*
 * Serializes the writes to one draft record (draft:<email> and its aliases).
 *
 * Every draft writer reads the whole JSON record, changes it and writes all of it back. Two
 * at once lose one of the changes: of several documents uploaded together only the last
 * stayed on the draft (its file left behind with nothing pointing at it), and an autosave
 * running during an upload wrote back the documents it read before the upload finished.
 *
 * Upstash's REST API has no WATCH, so this is a lock: SET NX PX with a random token, released
 * only by its holder (compare-and-delete in Lua). Django takes the same key, draftLock:<email>,
 * so while both backends serve traffic they also wait for each other.
 *
 * The release compares both the raw token and its JSON form, because the ioredis wrapper
 * (redisKv.js) JSON-encodes values and Upstash does not.
 */
const RELEASE =
  "local v = redis.call('get', KEYS[1]) if v == ARGV[1] or v == ARGV[2] then return redis.call('del', KEYS[1]) end return 0"

export const DRAFT_LOCK_MS = 10_000
export const DRAFT_LOCK_WAIT_MS = 20_000
const SLOT_LOCK_MS = 60_000
const SLOT_LOCK_WAIT_MS = 60_000

export class DraftBusyError extends Error {
  constructor(key) {
    super(`Gave up waiting for ${key}`)
    this.status = 503
    this.code = 'busy'
  }
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

export async function withLock(key, fn, { ttlMs = DRAFT_LOCK_MS, waitMs = DRAFT_LOCK_WAIT_MS } = {}) {
  const token = crypto.randomBytes(16).toString('hex')
  const deadline = Date.now() + waitMs
  let delay = 5
  while ((await kv.set(key, token, { px: ttlMs, nx: true })) === null) {
    if (Date.now() >= deadline) throw new DraftBusyError(key)
    await sleep(delay * (0.5 + Math.random()))
    delay = Math.min(delay * 2, 100)
  }
  try {
    return await fn()
  } finally {
    try {
      if (typeof kv.eval === 'function') await kv.eval(RELEASE, [key], [token, JSON.stringify(token)])
      else if ((await kv.get(key)) === token) await kv.del(key) // memoryKv: one process, nothing interleaves
    } catch (error) {
      // It expires by itself after ttlMs.
      console.warn(`[draftLock] could not release ${key}: ${error.message}`)
    }
  }
}

/** Every read-modify-write of draft:<email> (and the aliases written with it). */
export const withDraftLock = (email, fn) => withLock(`draftLock:${email}`, fn)

/** One upload at a time to a document slot: its file write and its registration. */
export const withSlotLock = (email, fieldKey, fn) =>
  withLock(`draftLock:${email}:${fieldKey}`, fn, { ttlMs: SLOT_LOCK_MS, waitMs: SLOT_LOCK_WAIT_MS })

/** The answer when the lock could not be had in time: nothing was changed, try again. */
export const busyResponse = (res) =>
  res.status(503).json({ code: 'busy', message: 'We’re still saving your application. Wait a moment and try again.' })
