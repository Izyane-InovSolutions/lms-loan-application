import React, { useEffect, useMemo, useState } from 'react'
import { AlertTriangle, Check, CircleAlert, Loader2, X } from 'lucide-react'

import { Button } from '@/shared/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/shared/ui/dialog'
import { VERSION_STATUS, bodyOf, changeLabel, formOf } from '@/domain/loanPolicy'
import { registeredRoles, roleLabel } from '@/domain/roles'
import { useProductCatalog } from '@/shared/hooks/useProducts'
import { cn } from '@/shared/lib/utils'
import { useAuth } from '@/features/auth'
import { Field, FormError, Panel, dateTime } from '@/shared/ui/workspace'
import { useLoanPolicyChange, useLoanPolicyReadiness } from '../api'
import { LoanPolicyForm } from './LoanPolicyForm'

const textareaClass =
  'w-full rounded-md border border-input bg-background px-3 py-2 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring'
const ROUTE = '/settings/loanPurposes'

/**
 * Settings → Buyouts and clearance. Saving writes a draft; somebody else approves it; switching
 * the feature on is a third step, which the server allows only once its own checks pass.
 * `overview` is the rules as the server last gave them (useLoanPolicies); each change answers with them anew.
 */
export function LoanPoliciesTab({ overview, notify }) {
  const { user } = useAuth()
  const { products } = useProductCatalog()
  const roles = registeredRoles()
  const { mutateAsync: change } = useLoanPolicyChange()
  const [ask, setAsk] = useState(null)
  const names = useMemo(() => ({ role: roleLabel, product: (id) => products.find((product) => product.id === id)?.name || id }), [products])

  /** Runs one step of the rules' life, after its reason was given, and shows what the server then says. */
  const step = async ({ path, body, message }, note) => {
    await change({ path, body: { ...body, note } })
    notify(message)
  }

  return (
    <div className="space-y-6">
      <Activation overview={overview} onAsk={setAsk} />
      {overview.draft ? <Draft draft={overview.draft} mine={overview.draft.createdBy === user.id} names={names} notices={overview.noticeFields} onAsk={setAsk} /> : null}
      <Rules overview={overview} products={products} roles={roles} notify={notify} />
      <Versions overview={overview} />
      <ReasonDialog ask={ask} onClose={() => setAsk(null)} onSubmit={step} />
    </div>
  )
}

/** Whether applicants can use it, and what has to be true first. */
function Activation({ overview, onAsk }) {
  // Read only once asked for, and afresh each time "Check again" is pressed.
  const [asked, setAsked] = useState(false)
  const readiness = useLoanPolicyReadiness(asked)
  const state = readiness.isFetching
    ? { status: 'loading' }
    : readiness.data
      ? { status: 'ready', ...readiness.data }
      : readiness.isError
        ? { status: 'error', message: readiness.error.message }
        : { status: 'idle' }
  const check = () => (asked ? readiness.refetch() : setAsked(true))
  const { enabled, suspended, current } = overview
  return (
    <Panel
      title={enabled ? 'Switched on' : suspended ? 'Suspended' : 'Switched off'}
      description={enabled ? 'Applicants can ask for the loan purposes offered below.' : 'Applicants see the ordinary application only. Cases already filed under these rules go on.'}
      action={
        enabled ? (
          <Button
            size="sm"
            variant="outline"
            onClick={() =>
              onAsk({
                title: 'Switch loan purposes off',
                description: 'New applications can’t use them from now on. Cases already filed go on as they are.',
                label: 'Why it is switched off',
                submitLabel: 'Switch off',
                tone: 'destructive',
                path: `${ROUTE}/activation`,
                body: { enabled: false },
                message: 'Loan purposes switched off',
              })
            }
          >
            Switch off
          </Button>
        ) : null
      }
    >
      <div className="space-y-4 text-sm">
        {suspended ? (
          <p className="flex items-start gap-2 rounded-lg border border-destructive/30 bg-destructive/10 p-3 text-foreground">
            <AlertTriangle className="mt-0.5 size-4 shrink-0 text-destructive" aria-hidden="true" />
            <span>
              Suspended by the system on {dateTime(suspended.at)}. {suspended.reason} Fix this, then switch it on again.
            </span>
          </p>
        ) : null}
        <p className="text-muted-foreground">
          {current?.decidedByName ? `Version ${current.version} of the rules is in force, approved by ${current.decidedByName} on ${dateTime(current.decidedAt)}.` : 'The starting values below were never approved by anybody. Save them as a draft and have somebody else approve them.'}
        </p>
        {enabled ? null : (
          <div className="space-y-3">
            <div className="flex flex-wrap gap-2">
              <Button size="sm" variant="outline" onClick={check} disabled={state.status === 'loading'}>
                {state.status === 'loading' ? <Loader2 className="animate-spin" aria-hidden="true" /> : null}
                {state.status === 'ready' ? 'Check again' : 'Check if it can be switched on'}
              </Button>
              {state.status === 'ready' && state.ready ? (
                <Button
                  size="sm"
                  onClick={() =>
                    onAsk({
                      title: 'Switch loan purposes on',
                      description: 'Applicants can use them at once. The server runs every check again first.',
                      label: 'Who authorised it',
                      submitLabel: 'Switch on',
                      path: `${ROUTE}/activation`,
                      body: { enabled: true },
                      message: 'Loan purposes switched on',
                    })
                  }
                >
                  Switch on
                </Button>
              ) : null}
            </div>
            <FormError message={state.status === 'error' ? state.message : ''} />
          </div>
        )}
        {state.status === 'ready' && !enabled ? (
          <div aria-live="polite">
            <p className="font-medium text-foreground">{state.ready ? 'It can be switched on.' : 'It can’t be switched on yet.'}</p>
            <ul className="mt-2 divide-y rounded-lg border">
              {state.checks.map((entry) => (
                <li key={entry.key} className="flex items-start gap-3 px-4 py-2.5">
                  {entry.ok ? (
                    <Check className="mt-0.5 size-4 shrink-0 text-success" aria-hidden="true" />
                  ) : entry.blocking ? (
                    <X className="mt-0.5 size-4 shrink-0 text-destructive" aria-hidden="true" />
                  ) : (
                    <CircleAlert className="mt-0.5 size-4 shrink-0 text-warning" aria-hidden="true" />
                  )}
                  <span className="min-w-0">
                    <span className="block text-foreground">
                      {entry.label}
                      <span className="sr-only">{entry.ok ? ': passed' : entry.blocking ? ': failed' : ': to know, doesn’t stop it'}</span>
                    </span>
                    <span className="block break-words text-muted-foreground">{entry.detail}</span>
                  </span>
                </li>
              ))}
            </ul>
          </div>
        ) : null}
      </div>
    </Panel>
  )
}

/** The draft waiting for somebody else's approval, as a list of what it changes. */
function Draft({ draft, mine, names, notices, onAsk }) {
  const changes = Object.entries(draft.changes).map(([path, change]) => ({ path, ...changeLabel(path, change, names, notices) }))
  const decide = (decision) =>
    onAsk({
      title: decision === 'approve' ? `Approve version ${draft.version}` : `Reject version ${draft.version}`,
      description: decision === 'approve' ? 'It comes into force at once for new applications. Say on whose authority.' : 'The rules in force stay as they are.',
      label: decision === 'approve' ? 'Who authorised these rules' : 'Why they are rejected',
      submitLabel: decision === 'approve' ? 'Approve' : 'Reject',
      tone: decision === 'approve' ? undefined : 'destructive',
      path: `${ROUTE}/versions/${draft.version}/decision`,
      body: { decision },
      message: decision === 'approve' ? `Version ${draft.version} is in force` : `Version ${draft.version} rejected`,
    })
  return (
    <Panel
      title={`Version ${draft.version} is waiting for approval`}
      description={`Written by ${draft.createdByName}, ${dateTime(draft.createdAt)}.${draft.note ? ` “${draft.note}”` : ''}`}
      action={
        <div className="flex shrink-0 flex-wrap justify-end gap-2">
          <Button size="sm" variant="outline" onClick={() => decide('reject')}>
            Reject
          </Button>
          {mine ? null : (
            <Button size="sm" onClick={() => decide('approve')}>
              Approve
            </Button>
          )}
        </div>
      }
    >
      <div className="space-y-4 text-sm">
        {mine ? <p className="text-muted-foreground">You wrote this, so somebody else who manages settings has to approve it.</p> : null}
        <div className="overflow-x-auto">
          <table className="w-full min-w-[32rem]">
            <caption className="sr-only">What version {draft.version} changes</caption>
            <thead>
              <tr className="border-b text-left text-xs text-muted-foreground">
                <th scope="col" className="py-2 pr-4 font-medium">
                  Rule
                </th>
                <th scope="col" className="py-2 pr-4 font-medium">
                  In force
                </th>
                <th scope="col" className="py-2 font-medium">
                  In this draft
                </th>
              </tr>
            </thead>
            <tbody>
              {changes.map((change) => (
                <tr key={change.path} className="border-b align-top last:border-0">
                  <th scope="row" className="py-2 pr-4 text-left font-normal text-foreground">
                    {change.label}
                    <span className="block text-xs text-muted-foreground">{change.section}</span>
                  </th>
                  <td className="break-words py-2 pr-4 text-muted-foreground">{change.from}</td>
                  <td className="break-words py-2 font-medium text-foreground">{change.to}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </Panel>
  )
}

/** The rules to change. A draft that is waiting is what the form starts from, as saving replaces it. */
function Rules({ overview, products, roles, notify }) {
  const { mutateAsync: change } = useLoanPolicyChange()
  const start = useMemo(() => formOf(overview.draft?.policy || overview.loanPurposes), [overview])
  const [form, setForm] = useState(start)
  const [note, setNote] = useState('')
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)
  useEffect(() => {
    setForm(start)
    setNote('')
    setError('')
  }, [start])
  const dirty = JSON.stringify(form) !== JSON.stringify(start)
  // Nobody has approved anything yet: the starting values can be put forward as they are.
  const unapproved = !overview.draft && !overview.current?.decidedByName
  const save = async () => {
    setSaving(true)
    setError('')
    try {
      await change({ method: 'PUT', body: bodyOf(form, note) })
      notify('Draft saved. Somebody else has to approve it.')
    } catch (failure) {
      setError(failure.message)
    } finally {
      setSaving(false)
    }
  }
  return (
    <section className="space-y-4" aria-labelledby="policy-rules-title">
      <div>
        <h2 id="policy-rules-title" className="text-base font-semibold text-foreground">
          Rules
        </h2>
        <p className="mt-1 text-sm text-muted-foreground">
          Saving changes nothing yet: it makes a draft that somebody else approves. {overview.draft ? 'You are editing the draft above, and saving replaces it.' : ''}
        </p>
      </div>
      <LoanPolicyForm form={form} onChange={setForm} products={products} roles={roles} notices={overview.noticeFields} />
      <div className="space-y-4 rounded-xl border bg-card p-5">
        <Field id="policy-note" label="What changes, and who asked for it" hint="Shown to whoever approves the draft.">
          <textarea id="policy-note" rows={2} maxLength={500} className={textareaClass} value={note} onChange={(event) => setNote(event.target.value)} />
        </Field>
        <FormError message={error} />
        <div className="flex flex-wrap items-center justify-end gap-2">
          {dirty ? (
            <Button size="sm" variant="outline" onClick={() => setForm(start)} disabled={saving}>
              Undo changes
            </Button>
          ) : null}
          <Button size="sm" onClick={save} disabled={saving || (!dirty && !unapproved)}>
            {saving ? <Loader2 className="animate-spin" aria-hidden="true" /> : null}
            Save as draft
          </Button>
        </div>
      </div>
    </section>
  )
}

/** Every version there was, and how many open cases still follow each. */
function Versions({ overview }) {
  const casesOf = (version) => overview.openCases.find((entry) => entry.version === version)?.cases || 0
  return (
    <Panel title="Versions" description="An application keeps the rules it was filed under. Somebody who approves loans can move a case to the rules in force, with a reason.">
      {overview.versions.length ? (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[40rem] text-sm">
            <thead>
              <tr className="border-b text-left text-xs text-muted-foreground">
                {['Version', 'Status', 'Written by', 'Decided by', 'Open cases'].map((label, index) => (
                  <th key={label} scope="col" className={cn('py-2 pr-4 font-medium', index === 4 && 'pr-0 text-right')}>
                    {label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {overview.versions.map((version) => (
                <tr key={version.version} className="border-b align-top last:border-0">
                  <td className="py-2 pr-4 font-medium text-foreground">{version.version}</td>
                  <td className="py-2 pr-4 text-foreground">{VERSION_STATUS[version.status] || version.status}</td>
                  <td className="py-2 pr-4 text-muted-foreground">
                    {version.createdByName || 'The system'}, {dateTime(version.createdAt)}
                    {version.note ? <span className="block">“{version.note}”</span> : null}
                  </td>
                  <td className="py-2 pr-4 text-muted-foreground">
                    {version.decidedByName ? `${version.decidedByName}, ${dateTime(version.decidedAt)}` : '—'}
                    {version.decisionNote ? <span className="block">“{version.decisionNote}”</span> : null}
                  </td>
                  <td className="py-2 text-right tabular-nums text-foreground">{casesOf(version.version)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <p className="text-sm text-muted-foreground">No version has been saved yet.</p>
      )}
    </Panel>
  )
}

/** Every step needs a reason, which goes to the audit log. */
function ReasonDialog({ ask, onClose, onSubmit }) {
  const [note, setNote] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    setNote('')
    setError('')
    setBusy(false)
  }, [ask])
  if (!ask) return null
  const submit = async (event) => {
    event.preventDefault()
    setBusy(true)
    setError('')
    try {
      await onSubmit(ask, note.trim())
      onClose()
    } catch (failure) {
      setError(failure.message)
      setBusy(false)
    }
  }
  return (
    <Dialog open onOpenChange={(open) => !open && !busy && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{ask.title}</DialogTitle>
          <DialogDescription>{ask.description}</DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-4" noValidate>
          <Field id="policy-reason" label={ask.label} hint="Kept in the audit log.">
            <textarea id="policy-reason" rows={3} maxLength={1000} className={textareaClass} value={note} onChange={(event) => setNote(event.target.value)} />
          </Field>
          <FormError message={error} />
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose} disabled={busy}>
              Cancel
            </Button>
            <Button type="submit" variant={ask.tone === 'destructive' ? 'destructive' : 'default'} disabled={busy || note.trim().length < 3}>
              {busy ? <Loader2 className="animate-spin" aria-hidden="true" /> : null}
              {ask.submitLabel}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
