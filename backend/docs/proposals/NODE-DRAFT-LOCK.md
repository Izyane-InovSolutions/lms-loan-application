# The same draft-write fix for Node (owner-approved, applied, not deployed)

**Status: applied on `feat/django-backend` with the owner's approval (14 December 2026); NOT
deployed.** Production keeps running the previous Node code until a deployment is decided
separately. The diff below is what was applied (`node-draft-lock.patch`). Tests:
`tests/draftConcurrency.test.js` (vitest, 14).

## The defect (in production until the fix is deployed)

Every draft writer in Node reads the whole `draft:<email>` JSON record, changes it and writes all
of it back, with no lock: `POST /api/draft/documents` (upload), `PUT /api/draft` (autosave),
`POST /api/draft` on an existing draft, and the alias copy in `POST /api/otp/verify`. Two at once
lose one of the changes. Simultaneous uploads keep only some documents; their files stay in blob
storage with nothing pointing at them; an autosave during an upload writes back the documents it
read before the upload finished. On Vercel (Upstash REST) every request is its own invocation, so
this happens whenever an applicant attaches several files together.

Measured on a local Node stack (Redis, local blob store), with N uploads released together:

| N | kept, Node as on this branch | kept, with this patch |
|---|---|---|
| 2 | 1 | 2 |
| 5 | 2 | 5 |
| 10 | 4 | 10 |
| 20 | 11 (7 with autosaves running) | 20 (20 with autosaves) |

The repo's browser suite, run on the production bundle against Node, failed 1 of 2 runs on this:
"These documents haven't finished uploading: Latest three payslips, NRC copy, Passport-sized photo".
With the patch: 14/14. The Node unit suite (vitest) passes with the patch: 588/588 (the 574 existing tests and the 14
in `tests/draftConcurrency.test.js`).

Node's own e2e mode hides the defect: its file store (`memoryKv.js`) hands every caller the same
object, so a mutation in one request is seen by the others.

## The change

- `api/_lib/draftLock.js` (new): `withDraftLock(email, fn)` takes `draftLock:<email>` with
  `SET NX PX` (10 s) and a random token, waits up to 20 s with backoff, and releases with a Lua
  compare-and-delete, so only the holder can release it. Upstash's REST API has no WATCH, hence a
  lock. `withSlotLock` serializes uploads to one document slot. A wait that runs out answers
  **503 `busy`** ("We're still saving your application. Wait a moment and try again."), and
  nothing is changed.
- `api/draft/documents.js`: the file is stored, then registered against the record **as it is
  now**, under the lock. If registration fails (draft cleared meanwhile, store error), the new
  file is removed or the slot's previous file restored. Response unchanged.
- `api/draft/index.js`: `POST` and `PUT` run under the lock. Their bodies are unchanged; they
  move into `startDraft`/`saveDraft`. Saves already ignore the client's `documents`, so the lock
  is all they need.
- `api/otp/verify.js`: the verified-flag copy re-reads the record under the lock.
- `api/_lib/redisKv.js`: `eval(script, keys, args)` (the ioredis wrapper lacked it).
  `api/_lib/memoryKv.js`: `px` expiry on `set`.

Django (fix #18) takes the same key, so during a mixed rollout both backends wait for each other.
Django also re-checks with WATCH/MULTI, so it never overwrites a Node write either way.

## The applied diff

The same diff as `node-draft-lock.patch` (already applied; do not apply it again).

```diff
diff --git a/api/_lib/draftLock.js b/api/_lib/draftLock.js
new file mode 100644
index 0000000..714ddf7
--- /dev/null
+++ b/api/_lib/draftLock.js
@@ -0,0 +1,68 @@
+import crypto from 'node:crypto'
+import kv from './kv.js'
+
+/*
+ * Serializes the writes to one draft record (draft:<email> and its aliases).
+ *
+ * Every draft writer reads the whole JSON record, changes it and writes all of it back. Two
+ * at once lose one of the changes: of several documents uploaded together only the last
+ * stayed on the draft (its file left behind with nothing pointing at it), and an autosave
+ * running during an upload wrote back the documents it read before the upload finished.
+ *
+ * Upstash's REST API has no WATCH, so this is a lock: SET NX PX with a random token, released
+ * only by its holder (compare-and-delete in Lua). Django takes the same key, draftLock:<email>,
+ * so while both backends serve traffic they also wait for each other.
+ *
+ * The release compares both the raw token and its JSON form, because the ioredis wrapper
+ * (redisKv.js) JSON-encodes values and Upstash does not.
+ */
+const RELEASE =
+  "local v = redis.call('get', KEYS[1]) if v == ARGV[1] or v == ARGV[2] then return redis.call('del', KEYS[1]) end return 0"
+
+export const DRAFT_LOCK_MS = 10_000
+export const DRAFT_LOCK_WAIT_MS = 20_000
+const SLOT_LOCK_MS = 60_000
+const SLOT_LOCK_WAIT_MS = 60_000
+
+export class DraftBusyError extends Error {
+  constructor(key) {
+    super(`Gave up waiting for ${key}`)
+    this.status = 503
+    this.code = 'busy'
+  }
+}
+
+const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms))
+
+export async function withLock(key, fn, { ttlMs = DRAFT_LOCK_MS, waitMs = DRAFT_LOCK_WAIT_MS } = {}) {
+  const token = crypto.randomBytes(16).toString('hex')
+  const deadline = Date.now() + waitMs
+  let delay = 5
+  while ((await kv.set(key, token, { px: ttlMs, nx: true })) === null) {
+    if (Date.now() >= deadline) throw new DraftBusyError(key)
+    await sleep(delay * (0.5 + Math.random()))
+    delay = Math.min(delay * 2, 100)
+  }
+  try {
+    return await fn()
+  } finally {
+    try {
+      if (typeof kv.eval === 'function') await kv.eval(RELEASE, [key], [token, JSON.stringify(token)])
+      else if ((await kv.get(key)) === token) await kv.del(key) // memoryKv: one process, nothing interleaves
+    } catch (error) {
+      // It expires by itself after ttlMs.
+      console.warn(`[draftLock] could not release ${key}: ${error.message}`)
+    }
+  }
+}
+
+/** Every read-modify-write of draft:<email> (and the aliases written with it). */
+export const withDraftLock = (email, fn) => withLock(`draftLock:${email}`, fn)
+
+/** One upload at a time to a document slot: its file write and its registration. */
+export const withSlotLock = (email, fieldKey, fn) =>
+  withLock(`draftLock:${email}:${fieldKey}`, fn, { ttlMs: SLOT_LOCK_MS, waitMs: SLOT_LOCK_WAIT_MS })
+
+/** The answer when the lock could not be had in time: nothing was changed, try again. */
+export const busyResponse = (res) =>
+  res.status(503).json({ code: 'busy', message: 'We’re still saving your application. Wait a moment and try again.' })
diff --git a/api/_lib/memoryKv.js b/api/_lib/memoryKv.js
index 32f25ee..baead80 100644
--- a/api/_lib/memoryKv.js
+++ b/api/_lib/memoryKv.js
@@ -70,6 +70,8 @@ export function createMemoryKv() {
         expiresAt = existing.expiresAt
       } else if (options.ex) {
         expiresAt = Date.now() + options.ex * 1000
+      } else if (options.px) {
+        expiresAt = Date.now() + options.px
       }
       entries.set(key, { value, expiresAt })
       persist()
diff --git a/api/_lib/redisKv.js b/api/_lib/redisKv.js
index dc304a8..97d61c2 100644
--- a/api/_lib/redisKv.js
+++ b/api/_lib/redisKv.js
@@ -47,6 +47,10 @@ export const createRedisKv = (client) => ({
   async exists(...keys) {
     return client.exists(...keys)
   },
+  // As @upstash/redis takes it: eval(script, keys, args).
+  async eval(script, keys = [], args = []) {
+    return client.eval(script, keys.length, ...keys, ...args)
+  },
 })
 
 export const connectRedis = (url) => {
diff --git a/api/draft/documents.js b/api/draft/documents.js
index c38b3aa..0adeaeb 100644
--- a/api/draft/documents.js
+++ b/api/draft/documents.js
@@ -2,7 +2,8 @@ import formidable from 'formidable'
 import fs from 'node:fs/promises'
 import kv from '../_lib/kv.js'
 import { indexDraft } from '../_lib/drafts.js'
-import { putBlob } from '../_lib/blob.js'
+import { blobPathname, deleteBlobs, putBlob, readBlob, sanitizePathname } from '../_lib/blob.js'
+import { DraftBusyError, busyResponse, withDraftLock, withSlotLock } from '../_lib/draftLock.js'
 import { checkUpload } from '../_lib/fileChecks.js'
 import { slotFromDraftPath } from '../../src/config/applications.js'
 import { acceptsPhotos } from '../../src/utils/documentSlots.js'
@@ -70,22 +71,53 @@ export default async function handler(req, res) {
     return res.status(error.status || 400).json({ code: error.code, message: error.message })
   }
 
-  const blob = await putBlob(`drafts/${email}/${fieldKey}-${file.originalFilename}`, buffer, { contentType })
-
-  const documentRef = {
-    url: blob.url,
-    pathname: blob.pathname,
-    filename: file.originalFilename,
-    contentType,
-    size: file.size,
-    uploadedAt: Date.now(),
+  const pathname = `drafts/${email}/${fieldKey}-${file.originalFilename}`
+  let documentRef
+  try {
+    // One upload to this slot at a time, from the file write to its registration: a local
+    // store overwrites a file of the same name in place, so two at once could leave the
+    // record describing the other's file.
+    await withSlotLock(email, fieldKey, async () => {
+      const previous = (await kv.get(`draft:${email}`))?.documents?.[fieldKey]
+      const replaced = Boolean(previous) && blobPathname(previous) === sanitizePathname(pathname)
+      const backup = replaced ? await readBlob(previous) : null
+      const blob = await putBlob(pathname, buffer, { contentType })
+      documentRef = {
+        url: blob.url,
+        pathname: blob.pathname,
+        filename: file.originalFilename,
+        contentType,
+        size: file.size,
+        uploadedAt: Date.now(),
+      }
+      try {
+        // Registered against the record as it is now, not as it was read before the file
+        // was stored, so documents uploaded meanwhile are kept.
+        await withDraftLock(email, async () => {
+          const current = await kv.get(`draft:${email}`)
+          if (!current) throw Object.assign(new Error('Draft not found.'), { status: 404 })
+          current.documents = { ...(current.documents || {}), [fieldKey]: documentRef }
+          current.savedAt = Date.now()
+          await kv.set(`draft:${email}`, current, { ex: DRAFT_TTL_SECONDS })
+          // The pipeline shows how many documents are in.
+          await indexDraft(current, email)
+        })
+      } catch (error) {
+        // Nothing records the new file: put back the one it overwrote, or remove it.
+        try {
+          if (backup) await putBlob(pathname, backup.data, { contentType: backup.contentType })
+          else if (!replaced) await deleteBlobs([blob])
+        } catch (cleanup) {
+          console.warn(`[draft/documents] could not tidy up an unrecorded upload: ${cleanup.message}`)
+        }
+        throw error
+      }
+    })
+  } catch (error) {
+    if (error instanceof DraftBusyError) return busyResponse(res)
+    if (error.status === 404) return res.status(404).json({ message: 'Draft not found.' })
+    throw error
   }
 
-  draft.documents = { ...(draft.documents || {}), [fieldKey]: documentRef }
-  draft.savedAt = Date.now()
-  await kv.set(`draft:${email}`, draft, { ex: DRAFT_TTL_SECONDS })
-  // The pipeline shows how many documents are in.
-  await indexDraft(draft, email)
-
   return res.status(200).json({ fieldKey, ...documentRef })
 }
diff --git a/api/draft/index.js b/api/draft/index.js
index 3502ca2..8c9484b 100644
--- a/api/draft/index.js
+++ b/api/draft/index.js
@@ -1,4 +1,5 @@
 import kv from '../_lib/kv.js'
+import { DraftBusyError, busyResponse, withDraftLock } from '../_lib/draftLock.js'
 import { deleteBlobsForDraft } from '../_lib/blob.js'
 import { normalizeEmail, generateToken } from '../_lib/token.js'
 import { staffWith } from '../_lib/rbac.js'
@@ -109,6 +110,17 @@ const resolveTokenAuth = async (req) => {
   return email ? { email, token } : null
 }
 
+// Every write of a draft record holds its lock (draftLock.js): without it, simultaneous
+// uploads and autosaves wrote back stale copies and lost one another's documents.
+const locked = async (res, email, fn) => {
+  try {
+    return await withDraftLock(email, fn)
+  } catch (error) {
+    if (error instanceof DraftBusyError) return busyResponse(res)
+    throw error
+  }
+}
+
 export default async function handler(req, res) {
   const tokenAuth = await resolveTokenAuth(req)
 
@@ -117,6 +129,46 @@ export default async function handler(req, res) {
     if (!email) {
       return res.status(400).json({ message: 'A valid email address is required.' })
     }
+    return locked(res, email, () => startDraft(req, res, email, tokenAuth))
+  }
+
+  if (!tokenAuth) {
+    return res.status(401).json({ code: 'invalid_token', message: 'Missing or invalid draft token.' })
+  }
+
+  if (req.method === 'PUT') {
+    return locked(res, tokenAuth.email, () => saveDraft(req, res, tokenAuth))
+  }
+
+  if (req.method === 'GET') {
+    const draft = await kv.get(`draft:${tokenAuth.email}`)
+    if (!draft) {
+      return res.status(404).json({ message: 'Draft not found.' })
+    }
+    return res.status(200).json({ draft, filingBranch: await filingBranchOf(draft) })
+  }
+
+  if (req.method === 'DELETE') {
+    const draft = await kv.get(`draft:${tokenAuth.email}`)
+    if (draft) {
+      await deleteBlobsForDraft(draft)
+      await forgetDraftLookup(draft.id)
+    }
+    // Clearing has to reach every address the record was written under, or a leftover
+    // copy would let a submitted or discarded application resume from the dead.
+    const keys = [...new Set([...(draft?.aliases || []), tokenAuth.email])]
+    await Promise.all(keys.map((key) => kv.del(`draft:${key}`)))
+    await kv.del(`draftToken:${tokenAuth.token}`)
+    await unindexDraft(draft?.id)
+    return res.status(200).json({ message: 'Draft cleared.' })
+  }
+
+  res.setHeader('Allow', 'POST, PUT, GET, DELETE')
+  return res.status(405).json({ message: 'Method not allowed' })
+}
+
+async function startDraft(req, res, email, tokenAuth) {
+  {
 
     // Starting a draft proves nothing about who you are, so it may only claim an address
     // with nothing in progress. An existing draft is continued with the emailed code
@@ -157,12 +209,10 @@ export default async function handler(req, res) {
 
     return res.status(200).json({ draftToken: token, draft, filingBranch: await filingBranchOf(draft) })
   }
+}
 
-  if (!tokenAuth) {
-    return res.status(401).json({ code: 'invalid_token', message: 'Missing or invalid draft token.' })
-  }
-
-  if (req.method === 'PUT') {
+async function saveDraft(req, res, tokenAuth) {
+  {
     // The token outlived its draft: the application was submitted (which deletes the
     // draft), or the draft was replaced from another tab or device. The token still
     // proves whose email this is, so start the draft again rather than refusing the save
@@ -207,30 +257,4 @@ export default async function handler(req, res) {
 
     return res.status(200).json({ draft, filingBranch: await filingBranchOf(draft) })
   }
-
-  if (req.method === 'GET') {
-    const draft = await kv.get(`draft:${tokenAuth.email}`)
-    if (!draft) {
-      return res.status(404).json({ message: 'Draft not found.' })
-    }
-    return res.status(200).json({ draft, filingBranch: await filingBranchOf(draft) })
-  }
-
-  if (req.method === 'DELETE') {
-    const draft = await kv.get(`draft:${tokenAuth.email}`)
-    if (draft) {
-      await deleteBlobsForDraft(draft)
-      await forgetDraftLookup(draft.id)
-    }
-    // Clearing has to reach every address the record was written under, or a leftover
-    // copy would let a submitted or discarded application resume from the dead.
-    const keys = [...new Set([...(draft?.aliases || []), tokenAuth.email])]
-    await Promise.all(keys.map((key) => kv.del(`draft:${key}`)))
-    await kv.del(`draftToken:${tokenAuth.token}`)
-    await unindexDraft(draft?.id)
-    return res.status(200).json({ message: 'Draft cleared.' })
-  }
-
-  res.setHeader('Allow', 'POST, PUT, GET, DELETE')
-  return res.status(405).json({ message: 'Method not allowed' })
 }
diff --git a/api/otp/verify.js b/api/otp/verify.js
index 29ba95d..99992a7 100644
--- a/api/otp/verify.js
+++ b/api/otp/verify.js
@@ -1,4 +1,5 @@
 import kv from '../_lib/kv.js'
+import { DraftBusyError, busyResponse, withDraftLock } from '../_lib/draftLock.js'
 import { checkOtp, consumeOtp } from '../_lib/otp.js'
 import { normalizeEmail, generateToken } from '../_lib/token.js'
 import { filingBranchOf } from '../_lib/branches.js'
@@ -22,7 +23,7 @@ export default async function handler(req, res) {
     return res.status(otpError.status).json({ message: otpError.message })
   }
 
-  const draft = await kv.get(`draft:${email}`)
+  let draft = await kv.get(`draft:${email}`)
   if (!draft) {
     return res.status(404).json({ message: 'No in-progress application found for this email.' })
   }
@@ -35,9 +36,20 @@ export default async function handler(req, res) {
 
   // The code proved the email: a draft started before codes were asked for counts as confirmed by it.
   if (!draft.verified && draft.id) {
-    draft.verified = { channel: 'email', value: email, at: Date.now() }
-    const keys = [...new Set([...(draft.aliases || []), email])]
-    await Promise.all(keys.map((key) => kv.set(`draft:${key}`, draft, { ex: DRAFT_TTL_SECONDS })))
+    try {
+      // Re-read under the lock: the copy read above may lack documents uploaded since.
+      draft = await withDraftLock(email, async () => {
+        const current = (await kv.get(`draft:${email}`)) || draft
+        if (current.verified) return current
+        current.verified = { channel: 'email', value: email, at: Date.now() }
+        const keys = [...new Set([...(current.aliases || []), email])]
+        await Promise.all(keys.map((key) => kv.set(`draft:${key}`, current, { ex: DRAFT_TTL_SECONDS })))
+        return current
+      })
+    } catch (error) {
+      if (error instanceof DraftBusyError) return busyResponse(res)
+      throw error
+    }
   }
 
   const token = generateToken()
```
