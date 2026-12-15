import React, { useRef, useState } from 'react'
import { Check, CircleAlert, FileText, Loader2, Paperclip, Send, Upload } from 'lucide-react'

import { Button } from '@/shared/ui/button'
import { Input } from '@/shared/ui/input'
import { Label } from '@/shared/ui/label'
import { api } from '@/shared/api/client'

export function WithdrawLink({ application, onDone }) {
  const [open, setOpen] = useState(false)
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const withdraw = async () => {
    setBusy(true)
    setError('')
    try {
      await api(`/me/applications/${application.id}/withdraw`, { method: 'POST', body: { reason } })
      onDone()
    } catch (withdrawError) {
      setError(withdrawError.message)
      setBusy(false)
    }
  }
  if (!open) {
    return (
      <button type="button" onClick={() => setOpen(true)} className="mt-6 text-sm font-medium text-muted-foreground underline-offset-4 hover:text-foreground hover:underline">
        Withdraw this application
      </button>
    )
  }
  return (
    <div className="mt-6 space-y-3 rounded-xl border p-4">
      <Label htmlFor="withdraw-reason" className="text-sm">
        Why are you withdrawing? (optional)
      </Label>
      <Input id="withdraw-reason" value={reason} onChange={(event) => setReason(event.target.value)} />
      {error ? <p className="text-sm text-destructive">{error}</p> : null}
      <div className="flex gap-2">
        <Button variant="outline" size="sm" onClick={() => setOpen(false)}>
          Keep it
        </Button>
        <Button variant="destructive" size="sm" onClick={withdraw} disabled={busy}>
          {busy ? <Loader2 className="animate-spin" /> : null}
          Withdraw
        </Button>
      </div>
    </div>
  )
}

/**
 * Answering "we need something from you": a row for each document the officer asked for
 * again (checked as it arrives, so problems can be fixed before sending), any other files,
 * and a note.
 */
export function RespondToRequest({ application, onDone }) {
  const requested = application.infoRequest.documents || []
  const [message, setMessage] = useState('')
  const [attached, setAttached] = useState([])
  // The slot being uploaded ('' for "something else"), or null.
  const [uploading, setUploading] = useState(null)
  const [sending, setSending] = useState(false)
  const [error, setError] = useState('')
  const fileInput = useRef(null)
  const target = useRef('')

  const pick = (slot) => {
    target.current = slot
    fileInput.current?.click()
  }

  const upload = async (event) => {
    const file = event.target.files?.[0]
    event.target.value = ''
    if (!file) return
    if (file.size > 4 * 1024 * 1024) {
      setError('That file is larger than 4 MB. Upload a smaller scan or photo.')
      return
    }
    const slot = target.current
    setUploading(slot)
    setError('')
    try {
      const form = new FormData()
      form.append('label', file.name)
      if (slot) form.append('slot', slot)
      form.append('file', file)
      const response = await fetch(`/api/v1/me/applications/${application.id}/documents`, { method: 'POST', body: form, credentials: 'same-origin' })
      const body = await response.json().catch(() => ({}))
      if (!response.ok) throw new Error(body.message || 'The upload failed. Try again.')
      // A new copy of a requested document replaces the one sent a moment ago.
      setAttached((current) => [...current.filter((document) => !slot || document.slot !== slot), body.document])
    } catch (uploadError) {
      setError(uploadError.message)
    } finally {
      setUploading(null)
    }
  }

  const send = async () => {
    setSending(true)
    setError('')
    try {
      await api(`/me/applications/${application.id}/respond`, { method: 'POST', body: { message } })
      onDone()
    } catch (sendError) {
      setError(sendError.message)
      setSending(false)
    }
  }

  const requestedSlots = new Set(requested.map((entry) => entry.slot))
  const others = attached.filter((document) => !requestedSlots.has(document.slot))
  const busy = uploading !== null

  return (
    <section aria-labelledby="request-title" className="mt-8 rounded-xl border border-warning/50 bg-warning/5 p-5">
      <h2 id="request-title" className="flex items-center gap-2 font-semibold">
        <CircleAlert className="size-4 text-warning" aria-hidden="true" />
        We need something from you
      </h2>
      <p className="mt-2 text-sm">{application.infoRequest.message}</p>
      <input ref={fileInput} type="file" accept=".pdf,image/*" className="sr-only" onChange={upload} aria-label="Choose a file to upload" />
      {requested.length ? (
        <ul className="mt-4 divide-y rounded-lg border bg-background">
          {requested.map((entry) => {
            const sent = attached.find((document) => document.slot === entry.slot)
            const problems = sent?.check?.checked ? [...(sent.check.matchesExpectedType === false ? [`This looks like ${sent.check.detectedType ? `a ${sent.check.detectedType}` : 'a different document'}, not your ${entry.label.toLowerCase()}.`] : []), ...sent.check.issues] : []
            return (
              <li key={entry.slot} className="flex flex-wrap items-start gap-3 px-4 py-3 text-sm">
                {sent ? (
                  problems.length ? <CircleAlert className="mt-0.5 size-4 shrink-0 text-warning" aria-hidden="true" /> : <Check className="mt-0.5 size-4 shrink-0 text-success" aria-hidden="true" />
                ) : (
                  <FileText className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                )}
                <div className="min-w-0 flex-1">
                  <p className="font-medium">{entry.label}</p>
                  {sent ? <p className="truncate text-xs text-muted-foreground">{sent.filename}</p> : null}
                  {problems.map((problem) => (
                    <p key={problem} className="mt-1 text-xs text-foreground">
                      {problem}
                    </p>
                  ))}
                  {sent && sent.check?.checked && !problems.length ? <p className="mt-1 text-xs text-success">Looks right.</p> : null}
                </div>
                <Button type="button" size="sm" variant={sent && !problems.length ? 'ghost' : 'outline'} onClick={() => pick(entry.slot)} disabled={busy}>
                  {uploading === entry.slot ? <Loader2 className="animate-spin" /> : <Upload />}
                  {uploading === entry.slot ? 'Checking…' : sent ? 'Replace' : 'Upload'}
                </Button>
              </li>
            )
          })}
        </ul>
      ) : null}
      <div className="mt-4 space-y-3">
        <Label htmlFor="reply" className="text-sm">
          Your reply (optional)
        </Label>
        <textarea
          id="reply"
          rows={3}
          value={message}
          onChange={(event) => setMessage(event.target.value)}
          className="w-full rounded-md border border-input bg-background px-3 py-2 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        />
        {others.length ? (
          <ul className="space-y-1 text-sm">
            {others.map((document) => (
              <li key={document.id} className="flex items-center gap-2">
                <Check className="size-4 text-success" aria-hidden="true" />
                {document.filename}
              </li>
            ))}
          </ul>
        ) : null}
        {error ? (
          <p role="alert" className="text-sm font-medium text-destructive">
            {error}
          </p>
        ) : null}
        <div className="flex flex-wrap gap-2">
          <Button type="button" variant="outline" onClick={() => pick('')} disabled={busy}>
            {uploading === '' ? <Loader2 className="animate-spin" /> : others.length ? <Paperclip /> : <Upload />}
            {requested.length ? 'Attach something else' : others.length ? 'Attach another' : 'Attach a document'}
          </Button>
          <Button type="button" onClick={send} disabled={sending || busy || (!message.trim() && !attached.length)}>
            {sending ? <Loader2 className="animate-spin" /> : <Send />}
            Send reply
          </Button>
        </div>
      </div>
    </section>
  )
}
