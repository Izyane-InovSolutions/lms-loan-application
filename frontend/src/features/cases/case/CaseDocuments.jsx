import React, { useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { AlertTriangle, CheckCircle2, ExternalLink, FileText, Loader2, Paperclip, ShieldAlert, Sparkles } from 'lucide-react'
import { Button } from '@/shared/ui/button'
import { Select } from '@/shared/ui/select'
import { cn } from '@/shared/lib/utils'
import { requestableSlots } from '@/domain/applications'
import { findFormMismatches } from '@/domain/documentChecks'
import { expectedForSlot } from './CaseSummary'

export const uploadStaffDocument = async (id, form, setState, notify) => {
  const response = await fetch(`/api/v1/applications/${id}/documents`, { method: 'POST', body: form, credentials: 'same-origin' })
  const body = await response.json().catch(() => ({}))
  if (!response.ok) throw new Error(body.message || 'The upload failed.')
  setState({ status: 'ready', ...body })
  notify('Document added')
}

/** Document list beside a viewer, with the AI findings for the one on screen. */
export function Documents({ application, product, documents, selectedId, onSelect: setSelectedId, onUpload }) {
  const [uploading, setUploading] = useState(false)
  const [error, setError] = useState('')
  // Which document the next upload is: a known one replaces the earlier copy and is checked by the AI.
  const [slot, setSlot] = useState('')
  const input = useRef(null)
  const selected = documents.find((document) => document.id === selectedId) || documents[0]
  const src = selected ? `/api/v1/applications/${application.id}/documents/${selected.id}` : null
  const isImage = selected?.contentType?.startsWith('image/')

  const upload = async (event) => {
    const file = event.target.files?.[0]
    event.target.value = ''
    if (!file) return
    setUploading(true)
    setError('')
    try {
      const form = new FormData()
      form.append('label', file.name)
      if (slot) form.append('slot', slot)
      form.append('file', file)
      await onUpload(form)
      setSlot('')
    } catch (uploadError) {
      setError(uploadError.message)
    } finally {
      setUploading(false)
    }
  }

  return (
    <div className="grid gap-4 lg:grid-cols-[240px_minmax(0,1fr)]">
      <div className="space-y-2">
        <ul className="space-y-1">
          {documents.map((document) => {
            const flagged = !document.supersededBy && document.aiAnalysis && (document.aiAnalysis.matchesExpectedType === false || document.aiAnalysis.authenticityConcerns?.length || document.aiAnalysis.issues?.length)
            return (
              <li key={document.id}>
                <button
                  type="button"
                  onClick={() => setSelectedId(document.id)}
                  className={cn(
                    'flex w-full items-start gap-2 rounded-md px-3 py-2 text-left text-sm transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring',
                    selected?.id === document.id ? 'bg-card shadow-sm ring-1 ring-border' : 'hover:bg-card/60',
                    document.supersededBy && 'opacity-60'
                  )}
                >
                  <FileText className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-foreground">{document.label}</span>
                    <span className="block text-xs text-muted-foreground">{document.source === 'applicant' ? 'From the application' : document.source === 'info_response' ? 'Sent after a request' : document.source === 'signed_copy' ? 'Signed copy from the applicant' : document.source === 'system' ? (document.meta?.signed ? 'Signed by the customer' : `Generated, template version ${document.meta?.templateVersion ?? '?'}`) : 'Added by staff'}</span>
                    {document.supersededBy ? <span className="block text-xs text-muted-foreground">Replaced by a newer copy</span> : null}
                  </span>
                  {flagged ? <AlertTriangle className="mt-0.5 size-4 shrink-0 text-warning" aria-label="Has findings" /> : null}
                </button>
              </li>
            )
          })}
        </ul>
        {onUpload ? (
          <>
            <Select value={slot} onChange={(event) => setSlot(event.target.value)} aria-label="What the document is" className="h-9 text-sm">
              <option value="">Something else</option>
              {requestableSlots(product || application.loanType, application.data).map((entry) => (
                <option key={entry.slot} value={entry.slot}>
                  New copy of: {entry.label}
                </option>
              ))}
            </Select>
            <input ref={input} type="file" accept=".pdf,image/*" className="sr-only" onChange={upload} aria-label="Add a document" />
            <Button variant="outline" size="sm" className="w-full" onClick={() => input.current?.click()} disabled={uploading}>
              {uploading ? <Loader2 className="animate-spin" /> : <Paperclip />}
              {slot ? 'Upload and check' : 'Add a document'}
            </Button>
            {error ? <p className="text-xs text-destructive">{error}</p> : null}
          </>
        ) : null}
      </div>

      {selected ? (
        <div className="min-w-0 space-y-3">
          {selected.supersededBy ? (
            <p className="rounded-md border bg-muted/40 px-3 py-2 text-xs text-muted-foreground">
              A newer copy replaced this one. The rules, the AI review and the summary use the newer copy.{' '}
              <button type="button" className="font-medium text-primary hover:underline" onClick={() => setSelectedId(selected.supersededBy)}>
                Open it
              </button>
            </p>
          ) : null}
          <DocumentFindings application={application} document={selected} />
          <div className="overflow-hidden rounded-xl border bg-muted/40">
            <div className="flex items-center justify-between border-b bg-card px-4 py-2 text-sm">
              <span className="truncate font-medium text-foreground">{selected.filename}</span>
              <a href={src} target="_blank" rel="noreferrer" className="inline-flex shrink-0 items-center gap-1 text-primary hover:underline">
                Open
                <ExternalLink className="size-3.5" aria-hidden="true" />
              </a>
            </div>
            {isImage ? (
              <img src={src} alt={selected.label} className="mx-auto max-h-[70vh] object-contain p-4" />
            ) : (
              <iframe key={selected.id} src={src} title={selected.label} className="h-[70vh] w-full border-0 bg-white" />
            )}
          </div>
        </div>
      ) : (
        <p className="text-sm text-muted-foreground">No documents.</p>
      )}
    </div>
  )
}

function DocumentFindings({ application, document }) {
  const analysis = document.aiAnalysis
  if (!analysis) {
    return <p className="text-xs text-muted-foreground">No automatic check for this document.</p>
  }
  const mismatches = findFormMismatches(analysis, expectedForSlot(application, document.slot))
  const extracted = Object.entries(analysis.extracted || {}).filter(([, value]) => value)
  const problems = [
    ...(analysis.matchesExpectedType === false ? [`Looks like a ${analysis.detectedType || 'different document'}, not the one asked for.`] : []),
    ...(analysis.issues || []).map((issue) => issue.message),
    ...mismatches,
  ]
  return (
    <div className="space-y-3 rounded-xl border bg-card p-4 text-sm">
      <p className="flex items-center gap-2 text-xs font-medium text-muted-foreground">
        <Sparkles className="size-3.5 text-primary" aria-hidden="true" />
        Automatic check{analysis.sample ? ' (sample data)' : ''}: {analysis.detectedType}, {analysis.legibility === 'clear' ? 'clear' : analysis.legibility === 'partly_legible' ? 'partly legible' : 'hard to read'}
      </p>
      {analysis.authenticityConcerns?.length ? (
        <div className="flex gap-2 rounded-md bg-destructive/10 p-3 text-destructive">
          <ShieldAlert className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
          <div>
            <p className="font-medium">Possible tampering</p>
            <ul className="mt-1 list-disc pl-4 text-xs">
              {analysis.authenticityConcerns.map((concern) => (
                <li key={concern}>{concern}</li>
              ))}
            </ul>
          </div>
        </div>
      ) : null}
      {problems.length ? (
        <ul className="space-y-1">
          {problems.map((problem) => (
            <li key={problem} className="flex gap-2 text-foreground">
              <AlertTriangle className="mt-0.5 size-3.5 shrink-0 text-warning" aria-hidden="true" />
              {problem}
            </li>
          ))}
        </ul>
      ) : (
        <p className="flex items-center gap-2 text-success">
          <CheckCircle2 className="size-4" aria-hidden="true" />
          Matches what was asked for and agrees with the form.
        </p>
      )}
      {extracted.length ? (
        <dl className="grid grid-cols-2 gap-x-4 gap-y-1 border-t pt-3 text-xs sm:grid-cols-3">
          {extracted.map(([key, value]) => (
            <div key={key}>
              <dt className="text-muted-foreground">{key.replace(/([A-Z])/g, ' $1').toLowerCase()}</dt>
              <dd className="font-medium text-foreground">{value}</dd>
            </div>
          ))}
        </dl>
      ) : null}
    </div>
  )
}

/**
 * The ID and contact check at submission (api/_lib/identityFlags.js): earlier applications
 * with this ID and other contact details, or these details and another ID. A warning only.
 */
export function IdentityFlags({ flags }) {
  return (
    <section aria-labelledby="identity-flags-title" className="flex items-start gap-3 rounded-lg border border-warning/40 bg-warning/10 p-4 text-sm">
      <AlertTriangle className="mt-0.5 size-4 shrink-0 text-warning" aria-hidden="true" />
      <div className="space-y-1">
        <h2 id="identity-flags-title" className="font-medium text-foreground">
          Check this applicant is who they say they are
        </h2>
        <ul className="space-y-0.5 text-muted-foreground">
          {flags.map((flag) => (
            <li key={`${flag.kind}-${flag.applicationId}`}>
              {flag.kind === 'id_other_contact'
                ? `This ID was used on `
                : `This ${flag.channel === 'email' ? 'email address' : 'phone number'} was used on `}
              <Link to={`/admin/applications/${flag.applicationId}`} className="font-medium text-foreground underline underline-offset-2">
                {flag.reference}
              </Link>
              {flag.kind === 'id_other_contact'
                ? ` with a different ${flag.channel === 'email' ? 'email' : 'phone'}, ${flag.contact}`
                : ` with a different ID, ${flag.id}`}
              {flag.verified ? ' (confirmed with a code there)' : ''}.
            </li>
          ))}
        </ul>
        <p className="text-xs text-muted-foreground">It may be the same person with new details. Check their ID document and live photo, and call them on a number you trust.</p>
      </div>
    </section>
  )
}
