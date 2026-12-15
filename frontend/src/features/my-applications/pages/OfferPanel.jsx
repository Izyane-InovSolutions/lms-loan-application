import React, { useState } from 'react'
import { Check, FileText, Loader2 } from 'lucide-react'

import { Button } from '@/shared/ui/button'
import { Input } from '@/shared/ui/input'
import { Label } from '@/shared/ui/label'
import { formatKwacha } from '@/domain/loanProducts'
import { FREQUENCIES } from '@/domain/loanTerms'
import { api } from '@/shared/api/client'
import { SignaturePad } from '@/shared/ui/SignaturePad'
import { dateLabel } from './dateLabel'
import { viewLabel } from './ApplicationDetail'

/** The offer letter and agreement (and, once signed, the signed copies), to open and keep. */
export function OfferDocuments({ documents, applicationId, title, opened = {}, onOpen }) {
  return (
    <section className="mt-6">
      <h3 className="text-sm font-semibold">{title}</h3>
      <ul className="mt-2 divide-y rounded-xl border bg-card">
        {documents.map((document) => (
          <li key={document.id} className="flex items-center gap-3 px-4 py-3 text-sm">
            <FileText className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
            <span className="min-w-0 flex-1 truncate">{document.label}</span>
            {opened[document.id] ? <Check className="size-4 shrink-0 text-success" aria-label="Opened" /> : null}
            <a
              href={`/api/v1/applications/${applicationId}/documents/${document.id}`}
              target="_blank"
              rel="noreferrer"
              onClick={() => onOpen?.(document.id)}
              className="shrink-0 font-medium text-primary underline-offset-4 hover:underline"
            >
              {document.signed ? 'Download' : viewLabel(document)}
            </a>
          </li>
        ))}
      </ul>
    </section>
  )
}

/**
 * The approved offer: its terms, its documents, and accepting (by signing, where the
 * lender requires it) or turning it down.
 */
export function OfferPanel({ application, documents, onDone }) {
  const offer = application.offer
  const signing = offer.requireSignature
  const [agreed, setAgreed] = useState(false)
  const [opened, setOpened] = useState({})
  const [name, setName] = useState('')
  const [signature, setSignature] = useState(null)
  const [busy, setBusy] = useState(null)
  const [error, setError] = useState('')
  const [confirmDecline, setConfirmDecline] = useState(false)

  const run = async (key, path, body) => {
    setBusy(key)
    setError('')
    try {
      await api(path, { method: 'POST', body })
      onDone()
    } catch (runError) {
      setError(runError.message)
      setBusy(null)
    }
  }

  const instalmentWord = (FREQUENCIES[offer.frequency]?.label || 'Monthly').toLowerCase()
  const allRead = documents.length > 0 && documents.every((document) => opened[document.id])
  const ready = signing ? agreed && name.trim().length >= 3 && signature : agreed

  const accept = () =>
    run('accept', `/me/applications/${application.id}/accept`, signing ? { agreed: true, signature: { name: name.trim(), ...signature } } : { agreed: true })

  return (
    <section aria-labelledby="offer-title" className="mt-8 rounded-xl border border-success/40 bg-success/5 p-5">
      <h2 id="offer-title" className="flex items-center gap-2 font-semibold">
        <Check className="size-4 text-success" aria-hidden="true" />
        Your loan offer
      </h2>
      <dl className="mt-4 grid grid-cols-2 gap-4 sm:grid-cols-4">
        {[
          ['Amount', formatKwacha(offer.amount)],
          ['Tenure', `${offer.tenure} months`],
          [`${FREQUENCIES[offer.frequency]?.label || 'Monthly'} instalment`, formatKwacha(Math.round(offer.monthlyInstalment))],
          ['Total repayable', formatKwacha(Math.round(offer.totalRepayable))],
          ...(offer.netDisbursed != null ? [['Paid out to you', formatKwacha(offer.netDisbursed)]] : []),
        ].map(([label, value]) => (
          <div key={label}>
            <dt className="text-xs text-muted-foreground">{label}</dt>
            <dd className="text-lg font-semibold tabular-nums">{value}</dd>
          </div>
        ))}
      </dl>
      {offer.netDisbursed != null && offer.totalCharges ? (
        <p className="mt-3 text-sm text-muted-foreground">Paid out to you is the amount less {formatKwacha(offer.totalCharges)} in charges, taken off before it is paid.</p>
      ) : null}
      {offer.amount !== application.amount ? (
        <p className="mt-3 text-sm text-muted-foreground">This is different from the {formatKwacha(application.amount)} you asked for.</p>
      ) : null}
      {offer.conditions ? <p className="mt-3 text-sm"><span className="font-medium">Conditions: </span>{offer.conditions}</p> : null}
      {offer.byStaff ? (
        <p className="mt-3 text-sm text-muted-foreground">We’re finalising your loan. You don’t need to do anything; we’ll let you know when it moves on.</p>
      ) : (
        <p className="mt-3 text-sm text-muted-foreground">Accept by {dateLabel(offer.expiresAt)}, or the offer lapses.</p>
      )}

      {/* Where staff approve the offer (no offer letter at this stage), there's nothing to accept here. */}
      {offer.byStaff ? null : (
        <>
        {documents.length ? (
          <OfferDocuments documents={documents} applicationId={application.id} title="Read before you accept" opened={opened} onOpen={(id) => setOpened((prev) => ({ ...prev, [id]: true }))} />
        ) : signing ? (
          <p className="mt-6 text-sm text-muted-foreground">Your offer letter is being prepared. Refresh in a minute.</p>
        ) : null}
  
        <label className="mt-5 flex cursor-pointer items-start gap-3 text-sm">
          <input type="checkbox" checked={agreed} onChange={(event) => setAgreed(event.target.checked)} className="mt-0.5 size-4 accent-[hsl(var(--primary))]" />
          <span>
            {signing
              ? `I have read the offer letter. I accept this loan on these terms, and agree to repay it in the ${instalmentWord} instalments shown.`
              : `I accept this loan on these terms, and agree to repay it in the ${instalmentWord} instalments shown.`}
          </span>
        </label>
        {signing && documents.length && !allRead ? <p className="ml-7 mt-1 text-xs text-muted-foreground">Open each document above to read it.</p> : null}
  
        {signing ? (
          <div className="mt-5 space-y-4 rounded-lg border bg-card p-4">
            <div className="space-y-1.5">
              <Label htmlFor="sign-name">Your full name</Label>
              <Input id="sign-name" value={name} maxLength={100} autoComplete="name" onChange={(event) => setName(event.target.value)} />
            </div>
            <div className="space-y-1.5">
              <p className="text-sm font-medium">Your signature</p>
              <SignaturePad name={name} onChange={setSignature} />
            </div>
            <p className="text-xs text-muted-foreground">
              Signing adds your signature, the time and a record of this device to signed copies of both documents, which you can download afterwards.
            </p>
          </div>
        ) : null}
  
        {error ? (
          <p role="alert" className="mt-3 text-sm font-medium text-destructive">
            {error}
          </p>
        ) : null}
        <div className="mt-4 flex flex-wrap gap-2">
          <Button onClick={accept} disabled={!ready || Boolean(busy)}>
            {busy === 'accept' ? <Loader2 className="animate-spin" /> : <Check />}
            {signing ? 'Sign and accept' : 'Accept the offer'}
          </Button>
          {confirmDecline ? (
            <Button variant="destructive" onClick={() => run('decline', `/me/applications/${application.id}/withdraw`, { reason: 'Turned down the offer' })} disabled={Boolean(busy)}>
              {busy === 'decline' ? <Loader2 className="animate-spin" /> : null}
              Yes, turn it down
            </Button>
          ) : (
            <Button variant="ghost" onClick={() => setConfirmDecline(true)} disabled={Boolean(busy)}>
              Turn it down
            </Button>
          )}
        </div>
        </>
      )}
    </section>
  )
}

