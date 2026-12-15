import React, { useState } from 'react'
import { Check, Loader2, Send } from 'lucide-react'
import { Button } from '@/shared/ui/button'
import { Input } from '@/shared/ui/input'
import { cn } from '@/shared/lib/utils'
import { consentText } from '@/domain/consent'
import { useBranding } from '@/shared/brand/BrandingProvider'
import { Panel, dateTime } from '@/shared/ui/workspace'

/**
 * The customer's signatures on their offer: who, when, how it was confirmed, and each
 * document's fingerprint before and after, with the signed copies.
 */
export function SignaturesPanel({ signatures, applicationId }) {
  if (!signatures?.length) return null
  return (
    <Panel title="Signature" description="Evidence kept with the signed documents.">
      <ul className="space-y-5">
        {signatures.map((signature) => (
          <li key={signature.id} className="space-y-3 text-sm">
            <img src={signature.image} alt={`Signature of ${signature.signerName}`} className="h-16 w-auto rounded border bg-white p-1" />
            <dl className="grid grid-cols-[7.5rem_1fr] gap-x-3 gap-y-1.5 text-xs">
              <dt className="text-muted-foreground">Signed by</dt>
              <dd className="text-foreground">{signature.signerName}</dd>
              <dt className="text-muted-foreground">When</dt>
              <dd className="text-foreground">{dateTime(signature.signedAt)}</dd>
              <dt className="text-muted-foreground">How</dt>
              <dd className="text-foreground">
                {signature.method === 'typed' ? 'Typed name' : 'Drawn'}
                {signature.codeVerified ? `, confirmed by a code emailed to ${signature.signerEmail}` : ''}
                {signature.capturedBy ? ', in person with staff' : ''}
              </dd>
              <dt className="text-muted-foreground">From</dt>
              <dd className="text-foreground [overflow-wrap:anywhere]">{signature.ip || 'unknown'}</dd>
              <dt className="text-muted-foreground">Record</dt>
              <dd className={signature.sealValid === false ? 'font-medium text-destructive' : 'text-foreground'}>
                {signature.sealValid === true ? 'Sealed, unchanged since signing' : signature.sealValid === false ? 'Doesn’t match its seal: changed after signing' : 'Not sealed'}
              </dd>
            </dl>
            <ul className="space-y-2">
              {signature.documents.map((entry) => (
                <li key={entry.signedDocumentId} className="rounded-md border p-2 text-xs">
                  <a className="font-medium text-primary hover:underline" href={`/api/v1/applications/${applicationId}/documents/${entry.signedDocumentId}`} target="_blank" rel="noreferrer">
                    {entry.label} (signed)
                  </a>
                  <p className="mt-1 font-mono text-[10px] text-muted-foreground [overflow-wrap:anywhere]">Before: {entry.sha256}</p>
                  <p className="font-mono text-[10px] text-muted-foreground [overflow-wrap:anywhere]">Signed: {entry.signedSha256}</p>
                </li>
              ))}
            </ul>
          </li>
        ))}
      </ul>
    </Panel>
  )
}

const DOCUMENT_STATUS = {
  ready: { label: 'Not sent yet', tone: 'bg-muted text-muted-foreground' },
  sent: { label: 'Sent', tone: 'bg-accent text-accent-foreground' },
  viewed: { label: 'Opened by the applicant', tone: 'bg-accent text-accent-foreground' },
  uploaded: { label: 'Uploaded: awaiting check', tone: 'bg-warning/15 text-warning' },
  signed: { label: 'Signed online', tone: 'bg-success/15 text-success' },
  received: { label: 'Received', tone: 'bg-success/15 text-success' },
}

/**
 * Documents sent to the applicant at workflow stages: where each stands, its files, and
 * marking one received once a signed copy is checked or a paper one handed in.
 */
export function StageDocumentsPanel({ documents, applicationId, canWork, onResend, onReceived }) {
  const [receiving, setReceiving] = useState(null)
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(null)
  const [error, setError] = useState('')
  if (!documents?.length) return null

  const run = (key, task) => async () => {
    setBusy(key)
    setError('')
    try {
      await task()
      setReceiving(null)
      setNote('')
    } catch (runError) {
      setError(runError.message)
    } finally {
      setBusy(null)
    }
  }
  const file = (id, label) => (
    <a className="font-medium text-primary hover:underline" href={`/api/v1/applications/${applicationId}/documents/${id}`} target="_blank" rel="noreferrer">
      {label}
    </a>
  )
  const waiting = documents.some((document) => !document.done && !document.offer)

  return (
    <Panel
      title="Documents to sign"
      description="Sent to the applicant at workflow stages."
      action={
        canWork && waiting ? (
          <Button variant="ghost" size="sm" onClick={run('resend', onResend)} disabled={Boolean(busy)}>
            {busy === 'resend' ? <Loader2 className="animate-spin" /> : <Send />}
            Resend email
          </Button>
        ) : null
      }
    >
      <ul className="space-y-3">
        {documents.map((document) => {
          const status = DOCUMENT_STATUS[document.status] || DOCUMENT_STATUS.ready
          return (
            <li key={document.id} className="space-y-2 rounded-md border p-3 text-sm">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <span className="min-w-0">
                  <span className="block font-medium text-foreground">{document.label}</span>
                  <span className="block text-xs text-muted-foreground">
                    {document.stageLabel ? `${document.stageLabel}` : 'With the offer'}
                    {document.required ? ', required to move on' : ''}
                    {!document.requiresSignature ? ', no signature needed' : ''}
                  </span>
                </span>
                <span className={cn('shrink-0 rounded-full px-2 py-0.5 text-xs font-medium', status.tone)}>{status.label}</span>
              </div>
              <div className="flex flex-wrap gap-x-3 gap-y-1 text-xs">
                {file(document.id, 'As sent')}
                {document.signedDocumentId ? file(document.signedDocumentId, 'Signed copy') : null}
                {document.uploadedDocumentId ? file(document.uploadedDocumentId, 'Uploaded copy') : null}
              </div>
              <p className="text-xs text-muted-foreground">
                {document.sentAt ? `Sent ${dateTime(document.sentAt)}` : 'Not emailed yet'}
                {document.viewedAt ? `; opened ${dateTime(document.viewedAt)}` : ''}
                {document.signedAt ? `; signed ${dateTime(document.signedAt)}` : ''}
                {document.uploadedAt ? `; copy uploaded ${dateTime(document.uploadedAt)}` : ''}
                {document.receivedAt ? `; received by ${document.receivedByName}, ${dateTime(document.receivedAt)}${document.receivedNote ? ` (${document.receivedNote})` : ''}` : ''}
              </p>
              {canWork && !document.done ? (
                receiving === document.id ? (
                  <div className="space-y-2">
                    <Input aria-label="Note" placeholder={document.uploadedDocumentId ? 'What you checked (optional)' : 'e.g. Paper copy handed in at the branch'} value={note} maxLength={300} onChange={(event) => setNote(event.target.value)} />
                    <div className="flex gap-2">
                      <Button size="sm" onClick={run(document.id, () => onReceived(document, note.trim()))} disabled={Boolean(busy)}>
                        {busy === document.id ? <Loader2 className="animate-spin" /> : <Check />}
                        Mark received
                      </Button>
                      <Button size="sm" variant="ghost" onClick={() => setReceiving(null)}>
                        Cancel
                      </Button>
                    </div>
                  </div>
                ) : (
                  <Button size="sm" variant="outline" onClick={() => setReceiving(document.id)}>
                    {document.uploadedDocumentId ? 'Checked: mark received' : 'Mark received'}
                  </Button>
                )
              ) : null}
            </li>
          )
        })}
      </ul>
      {error ? <p className="mt-2 text-sm text-destructive">{error}</p> : null}
    </Panel>
  )
}

const CONSENT_LABELS = { data_processing: 'Terms and privacy notice', draft_contact: 'Contact about the unfinished application', location: 'Location sharing', crb: 'Credit bureau check', crb_notice: 'Credit bureau check (told, not asked)', offer: 'Loan offer accepted', partner_notice: 'Details shared with the partner (told, not asked)' }

const METHOD_LABELS = { applicant_checkbox: 'by the applicant online', customer_code: 'by the customer’s emailed code, with an agent', agent_confirmed: 'confirmed by the agent for the customer (no code)' }

export function ConsentPanel({ consents }) {
  const { name: brand } = useBranding()
  if (!consents.length) return null
  return (
    <Panel title="Consent">
      <ul className="space-y-2 text-sm">
        {consents.map((consent) => (
          <li key={consent.id} className="flex items-start gap-2">
            {consent.granted ? <Check className="mt-0.5 size-4 shrink-0 text-success" aria-hidden="true" /> : <span className="mt-0.5 size-4 shrink-0 text-center text-muted-foreground">–</span>}
            <span>
              <span className="text-foreground">{CONSENT_LABELS[consent.type]}</span>
              <span className="block text-xs text-muted-foreground" title={consentText(consent.type, brand)}>
                {consent.type === 'crb_notice' ? 'Notice shown at submission' : consent.granted ? `Given ${METHOD_LABELS[consent.method] || ''}` : 'Not given'}, notice {consent.noticeVersion}
              </span>
            </span>
          </li>
        ))}
      </ul>
    </Panel>
  )
}
