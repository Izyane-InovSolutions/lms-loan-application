/* eslint-disable react/prop-types */
import React, { useCallback, useEffect, useState } from 'react'
import { Check, CircleAlert, Loader2, RotateCw, Upload } from 'lucide-react'

import { api } from '@/admin/api'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { DateField } from '@/components/form/DateField'
import { FileUploadField } from '@/components/form/FileUploadField'
import { FormField } from '@/components/form/FormField'
import { KIND_LABELS, VERIFICATION, chargesToCome, customerPayment, customerStages, dayLabel, exactMoney, hasObligations } from '@/config/obligations'
import { cn } from '@/lib/utils'

const CLOSED = ['declined', 'withdrawn', 'expired', 'disbursed']
const today = () => new Date().toLocaleDateString('en-CA')
const FILES = 'application/pdf,image/jpeg,image/png'
const TONES = { success: 'bg-success/10 text-success', warning: 'bg-warning/10 text-warning', danger: 'bg-destructive/10 text-destructive', neutral: 'bg-muted text-muted-foreground' }

/**
 * An application's loans to settle and reported accounts, on the applicant's own page: where
 * each stands, what we still need from them, where the money goes, and, when a settlement
 * turned out higher, the question whether to go on. An ordinary loan shows nothing here.
 *
 * `events` changes when something happened on the case, so this is read again with it.
 */
export function MyObligations({ application, events, onDone }) {
  const [state, setState] = useState({ status: 'loading' })
  const load = useCallback(() => {
    api(`/me/applications/${application.id}/obligations`)
      .then((view) => setState({ status: 'ready', view }))
      // A server without this feature has nothing to say about it.
      .catch((error) => setState(error.status === 404 ? { status: 'none' } : { status: 'error', message: error.message }))
  }, [application.id])
  useEffect(() => {
    load()
  }, [load, events, application.status])

  if (state.status === 'error')
    return (
      <div role="alert" className="mt-8 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-warning/50 bg-warning/5 p-4 text-sm">
        <span>We couldn’t load the loans this application settles. {state.message}</span>
        <Button type="button" variant="outline" size="sm" onClick={load}>
          <RotateCw />
          Try again
        </Button>
      </div>
    )
  if (state.status !== 'ready' || !hasObligations(state.view)) return null

  const { view } = state
  const open = !CLOSED.includes(application.status)
  // Each answer is the new view; the rest of the page (events, documents) is read again too.
  const changed = (next) => {
    setState({ status: 'ready', view: next })
    onDone()
  }
  const neededFor = (subject, id) => view.needed.find((need) => need.subject === subject && need.subjectId === id)

  return (
    <section aria-labelledby="obligations-title" className="mt-10 space-y-6">
      <div>
        <h2 id="obligations-title" className="text-base font-semibold">
          {view.purpose === 'NORMAL_LOAN' ? 'Accounts on your credit report' : view.purposeLabel}
        </h2>
        <Stages stages={customerStages(view.stages)} />
      </div>

      {view.question ? <ChangedAmount application={application} question={view.question} onAnswered={changed} /> : null}

      {view.loans.length ? (
        <div>
          <h3 className="text-sm font-semibold">Loans this one settles</h3>
          <ul className="mt-3 space-y-3">
            {view.loans.map((loan) => (
              <Loan key={loan.id} loan={loan} need={open ? neededFor('buyout', loan.id) : null} applicationId={application.id} onDone={changed} />
            ))}
          </ul>
        </div>
      ) : null}

      {view.accounts.length ? (
        <div>
          <h3 className="text-sm font-semibold">Reported accounts</h3>
          <p className="mt-1 text-sm text-muted-foreground">A clearance letter helps us decide, but it doesn’t change your credit report or approve the loan by itself.</p>
          <ul className="mt-3 space-y-3">
            {view.accounts.map((account) => (
              <Account key={account.id} account={account} need={open ? neededFor('account', account.id) : null} rules={view.letterRules} applicationId={application.id} onDone={changed} />
            ))}
          </ul>
        </div>
      ) : null}

      {view.split ? <Split split={view.split} topUp={view.topUp} /> : view.loans.length ? <p className="text-sm text-muted-foreground">We’ll show how the loan is used once every settlement amount is confirmed.</p> : null}
    </section>
  )
}

function Stages({ stages }) {
  const current = stages.findIndex((entry) => !entry.done)
  return (
    <ol className="mt-3 grid gap-x-6 gap-y-2 sm:grid-cols-2" aria-label="Where it stands">
      {stages.map((entry, index) => (
        <li key={entry.stage} className={cn('flex items-center gap-2 text-sm', entry.done ? 'text-foreground' : index === current ? 'font-medium text-foreground' : 'text-muted-foreground')}>
          <span className={cn('grid size-5 shrink-0 place-items-center rounded-full border', entry.done && 'border-success bg-success/10 text-success', !entry.done && index === current && 'border-primary')}>{entry.done ? <Check className="size-3" aria-hidden="true" /> : null}</span>
          {entry.label}
          <span className="sr-only">{entry.done ? ' (done)' : index === current ? ' (now)' : ' (later)'}</span>
        </li>
      ))}
    </ol>
  )
}

function Status({ status }) {
  const shown = VERIFICATION[status]
  return shown ? <span className={cn('rounded-full px-2.5 py-0.5 text-xs font-medium', TONES[shown.tone])}>{shown.customer}</span> : null
}

function Needed({ message }) {
  return (
    <p className="mt-3 flex items-start gap-2 rounded-md border border-warning/50 bg-warning/5 p-3 text-sm">
      <CircleAlert className="mt-0.5 size-4 shrink-0 text-warning" aria-hidden="true" />
      {message}
    </p>
  )
}

function Loan({ loan, need, applicationId, onDone }) {
  return (
    <li className="rounded-xl border bg-card p-4 text-sm">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <p className="font-medium">{loan.kind === 'internal' ? `Your loan with us, ${loan.accountReference}` : loan.institution}</p>
          <p className="text-muted-foreground">{loan.kind === 'internal' ? KIND_LABELS.internal : loan.accountReference}</p>
        </div>
        <Status status={loan.verification} />
      </div>
      <dl className="mt-3 grid gap-3 sm:grid-cols-3">
        <div>
          <dt className="text-xs text-muted-foreground">{loan.verifiedSettlement === null ? 'Settlement amount, not confirmed yet' : 'Settlement amount'}</dt>
          <dd className="font-medium tabular-nums">{exactMoney(loan.verifiedSettlement ?? loan.statedSettlement)}</dd>
        </div>
        <div>
          <dt className="text-xs text-muted-foreground">Payment</dt>
          <dd className="font-medium">
            {customerPayment(loan)}
            {Number(loan.paid) > 0 && loan.payment === 'not_started' ? ` (${exactMoney(loan.paid)} so far)` : ''}
          </dd>
        </div>
        {loan.quotationExpiresOn && ['not_started', 'started'].includes(loan.payment) ? (
          <div>
            <dt className="text-xs text-muted-foreground">Quotation valid until</dt>
            <dd className="font-medium">{dayLabel(loan.quotationExpiresOn)}</dd>
          </div>
        ) : null}
      </dl>
      {need ? (
        <>
          <Needed message={need.message} />
          <QuotationForm loan={loan} applicationId={applicationId} onDone={onDone} />
        </>
      ) : null}
    </li>
  )
}

function Account({ account, need, rules, applicationId, onDone }) {
  return (
    <li className="rounded-xl border bg-card p-4 text-sm">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <p className="font-medium">{account.institution || account.name}</p>
          <p className="text-muted-foreground">
            {[account.accountReference, account.balance === null ? null : `${exactMoney(account.balance)} reported`, account.fromCreditReport ? 'from your credit report' : null].filter(Boolean).join(' · ')}
          </p>
        </div>
        {account.letter ? <Status status={account.letter.status} /> : null}
      </div>
      {account.letter ? (
        <p className="mt-2 text-muted-foreground">
          Clearance letter {account.letter.referenceNo}, dated {dayLabel(account.letter.issuedOn)}
        </p>
      ) : null}
      {need ? (
        <>
          <Needed message={need.message} />
          <LetterForm account={account} rules={rules} applicationId={applicationId} onDone={onDone} />
        </>
      ) : null}
    </li>
  )
}

/** Where the approved (or asked-for) amount goes. The server's figures, as they stand now. */
function Split({ split, topUp }) {
  const charges = chargesToCome(split)
  return (
    <div className="rounded-xl border bg-card p-4 text-sm">
      <h3 className="font-semibold">How your loan is used</h3>
      <dl className="mt-3 divide-y">
        {[['Loan amount', exactMoney(split.amount)], ['Paid to settle your loans', `− ${exactMoney(split.settlements)}`], ...split.deductions.map((charge) => [charge.name, `− ${exactMoney(charge.amount)}`]), [split.approved ? 'Paid to you' : charges ? 'Left before charges' : 'Estimated amount paid to you', exactMoney(split.youReceive)]].map(([label, value], index, all) => (
          <div key={`${label}-${index}`} className={cn('flex justify-between gap-4 py-2', index === all.length - 1 && 'font-semibold')}>
            <dt>{label}</dt>
            <dd className="tabular-nums">{value}</dd>
          </div>
        ))}
      </dl>
      {split.approved ? null : <p className="mt-2 text-xs text-muted-foreground">{charges ? `Charges still come off, usually about ${exactMoney(charges)}. ` : ''}These figures can change until the loan is approved.</p>}
      {topUp ? (
        <p className="mt-3 flex items-center gap-2 font-medium text-success">
          <Check className="size-4" aria-hidden="true" />
          {exactMoney(topUp.amount)} was paid to you on {dayLabel(topUp.paidOn)}.
        </p>
      ) : Number(split.youReceive) > 0 && split.approved ? (
        <p className="mt-2 text-xs text-muted-foreground">We pay you once every loan above is confirmed as paid.</p>
      ) : null}
    </div>
  )
}

/** A settlement turned out different and leaves them less: nothing more is paid until they say yes or no. */
function ChangedAmount({ application, question, onAnswered }) {
  const [busy, setBusy] = useState('')
  const [refusing, setRefusing] = useState(false)
  const [error, setError] = useState('')
  const answer = async (accept) => {
    setBusy(accept ? 'yes' : 'no')
    setError('')
    try {
      onAnswered(await api(`/me/applications/${application.id}/reapprovals/${question.id}/answer`, { method: 'POST', body: { accept } }))
    } catch (answerError) {
      setError(answerError.message)
      setBusy('')
    }
  }
  return (
    <div role="group" aria-labelledby="changed-title" className="rounded-xl border border-warning/50 bg-warning/5 p-5 text-sm">
      <h3 id="changed-title" className="flex items-center gap-2 text-base font-semibold">
        <CircleAlert className="size-4 text-warning" aria-hidden="true" />
        The amount you receive has changed
      </h3>
      <p className="mt-2">
        Settling your loans now takes {exactMoney(question.settlements)}. You would receive <span className="font-semibold">{exactMoney(question.youReceive)}</span> instead of {exactMoney(question.insteadOf)}. Your loan amount and repayments stay the same.
      </p>
      {error ? (
        <p role="alert" className="mt-3 font-medium text-destructive">
          {error}
        </p>
      ) : null}
      {refusing ? (
        <div className="mt-4">
          <p>If you refuse, nothing more is paid and an officer will contact you about what to do next.</p>
          <div className="mt-3 flex flex-wrap gap-2">
            <Button type="button" variant="outline" onClick={() => answer(false)} disabled={Boolean(busy)}>
              {busy === 'no' ? <Loader2 className="animate-spin" /> : null}
              Refuse the new amount
            </Button>
            <Button type="button" variant="ghost" onClick={() => setRefusing(false)} disabled={Boolean(busy)}>
              Go back
            </Button>
          </div>
        </div>
      ) : (
        <div className="mt-4 flex flex-wrap gap-2">
          <Button type="button" onClick={() => answer(true)} disabled={Boolean(busy)}>
            {busy === 'yes' ? <Loader2 className="animate-spin" /> : <Check />}
            Accept {exactMoney(question.youReceive)}
          </Button>
          <Button type="button" variant="outline" onClick={() => setRefusing(true)} disabled={Boolean(busy)}>
            I don’t accept
          </Button>
        </div>
      )}
    </div>
  )
}

/** Sends one file with what it says; the server's refusals are shown as they are. */
function usePaper(path, { limitKb, onDone }) {
  const [file, setFile] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const choose = (event) => {
    const picked = event.target.files?.[0] ?? null
    event.target.value = ''
    setError(picked && picked.size > limitKb * 1024 ? `That file is too large. Upload one of ${limitKb} KB or less.` : '')
    setFile(picked && picked.size > limitKb * 1024 ? null : picked)
  }
  const send = async (fields) => {
    setBusy(true)
    setError('')
    try {
      const form = new FormData()
      Object.entries(fields).forEach(([key, value]) => String(value || '').trim() && form.append(key, String(value).trim()))
      form.append('file', file)
      onDone(await api(path, { method: 'POST', body: form }))
    } catch (sendError) {
      setError(sendError.message)
      setBusy(false)
    }
  }
  return { file, choose, busy, error, send }
}

function PaperForm({ paper, ready, label, children, onSubmit }) {
  return (
    <form
      noValidate
      className="mt-4 space-y-4 rounded-lg border bg-background p-4"
      onSubmit={(event) => {
        event.preventDefault()
        onSubmit()
      }}
    >
      {children}
      {paper.error ? (
        <p role="alert" className="font-medium text-destructive">
          {paper.error}
        </p>
      ) : null}
      <Button type="submit" disabled={!ready || !paper.file || paper.busy}>
        {paper.busy ? <Loader2 className="animate-spin" /> : <Upload />}
        {label}
      </Button>
    </form>
  )
}

const decimals = (value) => value.replace(/[^0-9.]/g, '')

function QuotationForm({ loan, applicationId, onDone }) {
  const paper = usePaper(`/me/applications/${applicationId}/buyouts/${loan.id}/quotation`, { limitKb: 4096, onDone })
  const [values, setValues] = useState({ settlementAmount: '', quotationIssuedOn: '', quotationExpiresOn: '' })
  const set = (field) => (value) => setValues((before) => ({ ...before, [field]: value }))
  return (
    <PaperForm paper={paper} ready={values.quotationIssuedOn && values.settlementAmount} label="Send the quotation" onSubmit={() => paper.send(values)}>
      <FileUploadField name={`quotation-${loan.id}`} label="Settlement quotation" required file={paper.file} accept={FILES} onChange={paper.choose} />
      <div className="grid gap-4 sm:grid-cols-3">
        <FormField name={`settlement-${loan.id}`} label="Settlement amount (K)" required>
          {(field) => <Input {...field} inputMode="decimal" value={values.settlementAmount} onChange={(event) => set('settlementAmount')(decimals(event.target.value))} />}
        </FormField>
        <DateField name={`issued-${loan.id}`} label="Date on the quotation" required max={today()} value={values.quotationIssuedOn} onChange={set('quotationIssuedOn')} />
        <DateField name={`expires-${loan.id}`} label="Valid until" hint="Leave blank if it doesn’t say." value={values.quotationExpiresOn} onChange={set('quotationExpiresOn')} />
      </div>
    </PaperForm>
  )
}

function LetterForm({ account, rules, applicationId, onDone }) {
  const paper = usePaper(`/me/applications/${applicationId}/non-performing-accounts/${account.id}/letters`, { limitKb: rules.maximumFileKb, onDone })
  const [values, setValues] = useState({ institution: '', referenceNo: '', issuedOn: '', clearedOn: '' })
  const set = (field) => (value) => setValues((before) => ({ ...before, [field]: value }))
  const ready = values.referenceNo.trim() && values.issuedOn && values.clearedOn && (account.institution || values.institution.trim())
  return (
    <PaperForm paper={paper} ready={ready} label="Send the letter" onSubmit={() => paper.send({ ...values, issuer: values.institution })}>
      <FileUploadField name={`letter-${account.id}`} label="Clearance letter" required file={paper.file} accept={rules.fileTypes.join(',')} onChange={paper.choose} />
      <div className="grid gap-4 sm:grid-cols-2">
        {account.institution ? null : (
          <FormField name={`institution-${account.id}`} label="Institution that issued it" required>
            {(field) => <Input {...field} maxLength={160} value={values.institution} onChange={(event) => set('institution')(event.target.value)} />}
          </FormField>
        )}
        <FormField name={`reference-${account.id}`} label="Letter’s reference number" required hint="Enter “none” if it has none.">
          {(field) => <Input {...field} maxLength={120} value={values.referenceNo} onChange={(event) => set('referenceNo')(event.target.value)} />}
        </FormField>
        <DateField name={`letter-issued-${account.id}`} label="Date on the letter" required max={today()} value={values.issuedOn} onChange={set('issuedOn')} />
        <DateField name={`letter-cleared-${account.id}`} label="Date the account was cleared" required max={today()} value={values.clearedOn} onChange={set('clearedOn')} />
      </div>
      {rules.validityDays ? <p className="text-xs text-muted-foreground">The letter must be dated within the last {rules.validityDays} days.</p> : null}
    </PaperForm>
  )
}
