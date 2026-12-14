import formidable from 'formidable'
import fs from 'node:fs/promises'
import kv from '../_lib/kv.js'
import { indexDraft } from '../_lib/drafts.js'
import { blobPathname, deleteBlobs, putBlob, readBlob, sanitizePathname } from '../_lib/blob.js'
import { DraftBusyError, busyResponse, withDraftLock, withSlotLock } from '../_lib/draftLock.js'
import { checkUpload } from '../_lib/fileChecks.js'
import { slotFromDraftPath } from '../../src/config/applications.js'
import { acceptsPhotos } from '../../src/utils/documentSlots.js'

const DRAFT_TTL_SECONDS = 7 * 24 * 60 * 60
// Vercel caps a function's request body at 4.5 MB and rejects anything larger before
// this handler runs, so a higher limit here would be fiction. Clients validate at 4 MB
// (see DashboardPage) — this is the backstop for anything that skips that check.
const MAX_FILE_SIZE = 4.5 * 1024 * 1024

const resolveEmailFromToken = async (req) => {
  const auth = req.headers.authorization || ''
  const token = auth.startsWith('Bearer ') ? auth.slice(7).trim() : null
  if (!token) return null
  return kv.get(`draftToken:${token}`)
}

export default async function handler(req, res) {
  if (req.method !== 'POST') {
    res.setHeader('Allow', 'POST')
    return res.status(405).json({ message: 'Method not allowed' })
  }

  const email = await resolveEmailFromToken(req)
  if (!email) {
    return res.status(401).json({ code: 'invalid_token', message: 'Missing or invalid draft token.' })
  }

  const form = formidable({ maxFileSize: MAX_FILE_SIZE })
  let fields
  let files
  try {
    ;[fields, files] = await form.parse(req)
  } catch (error) {
    // formidable throws on an oversized or malformed upload; without this the throw
    // surfaces as a bare 500 with no JSON body for the client to read a message from.
    const tooLarge = error?.code === 1009 || /maxFileSize/i.test(String(error?.message))
    return res
      .status(tooLarge ? 413 : 400)
      .json({ message: tooLarge ? 'That file is too large. Upload a file of 4 MB or less.' : 'Could not read the uploaded file.' })
  }
  const fieldKey = fields.fieldKey?.[0]
  const file = files.file?.[0]

  if (!fieldKey || !file) {
    return res.status(400).json({ message: 'fieldKey and file are required.' })
  }

  const draft = await kv.get(`draft:${email}`)
  if (!draft) {
    return res.status(404).json({ message: 'Draft not found.' })
  }

  const buffer = await fs.readFile(file.filepath)
  await fs.unlink(file.filepath).catch(() => {})

  // The contents decide what the file is: photos are allowed only where the form offers
  // them (passport photos, collateral proofs and a product's own documents, documentSlots.js).
  const slot = slotFromDraftPath(fieldKey) || ''
  const photosAllowed = /passportPhoto$/.test(fieldKey) || acceptsPhotos(slot)
  let contentType
  try {
    contentType = await checkUpload(buffer, { allowed: photosAllowed ? undefined : ['application/pdf'] })
  } catch (error) {
    return res.status(error.status || 400).json({ code: error.code, message: error.message })
  }

  const pathname = `drafts/${email}/${fieldKey}-${file.originalFilename}`
  let documentRef
  try {
    // One upload to this slot at a time, from the file write to its registration: a local
    // store overwrites a file of the same name in place, so two at once could leave the
    // record describing the other's file.
    await withSlotLock(email, fieldKey, async () => {
      const previous = (await kv.get(`draft:${email}`))?.documents?.[fieldKey]
      const replaced = Boolean(previous) && blobPathname(previous) === sanitizePathname(pathname)
      const backup = replaced ? await readBlob(previous) : null
      const blob = await putBlob(pathname, buffer, { contentType })
      documentRef = {
        url: blob.url,
        pathname: blob.pathname,
        filename: file.originalFilename,
        contentType,
        size: file.size,
        uploadedAt: Date.now(),
      }
      try {
        // Registered against the record as it is now, not as it was read before the file
        // was stored, so documents uploaded meanwhile are kept.
        await withDraftLock(email, async () => {
          const current = await kv.get(`draft:${email}`)
          if (!current) throw Object.assign(new Error('Draft not found.'), { status: 404 })
          current.documents = { ...(current.documents || {}), [fieldKey]: documentRef }
          current.savedAt = Date.now()
          await kv.set(`draft:${email}`, current, { ex: DRAFT_TTL_SECONDS })
          // The pipeline shows how many documents are in.
          await indexDraft(current, email)
        })
      } catch (error) {
        // Nothing records the new file: put back the one it overwrote, or remove it.
        try {
          if (backup) await putBlob(pathname, backup.data, { contentType: backup.contentType })
          else if (!replaced) await deleteBlobs([blob])
        } catch (cleanup) {
          console.warn(`[draft/documents] could not tidy up an unrecorded upload: ${cleanup.message}`)
        }
        throw error
      }
    })
  } catch (error) {
    if (error instanceof DraftBusyError) return busyResponse(res)
    if (error.status === 404) return res.status(404).json({ message: 'Draft not found.' })
    throw error
  }

  return res.status(200).json({ fieldKey, ...documentRef })
}
