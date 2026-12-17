import React, { useCallback, useEffect, useState } from 'react'
import { Check, Circle } from 'lucide-react'

import { hasPermission } from '@/config/roles'
import { STAGES, VERIFICATION, WAITING_FOR, dayLabel } from '@/config/obligations'
import { api } from '../api'
import { ErrorState, Panel, dateTime, useToast } from '../components'
import { AccountsPanel, LoansPanel } from './ObligationLoans'
import { AffordabilityPanel, BookingPanel, PaymentsPanel, SplitPanel } from './ObligationMoney'
import { Actions, Notice } from './ObligationParts'
import { ObligationDialog } from './ObligationDialog'
import { addAccountForm, addOwnLoanForm, changePurposeForm, currentRulesForm, obligationRights } from './obligationActions'

const READERS = ['cases.work', 'obligations.verify', 'cases.decide', 'cases.disburse']

/**
 * A case's loans to settle and reported accounts: { status, view, message, reload, accept }.
 *
 * 'absent' is a server without this feature, or a case this person can't read it for: the case
 * page then looks as it always did. Any other failure is shown, because a case whose payments
 * depend on this must not look like an ordinary one.
 */
export function useObligations({ applicationId, user, version }) {
  const reads = READERS.some((permission) => hasPermission(user, permission))
  const [state, setState] = useState({ status: 'loading', view: null })
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    if (!reads || version === null) return undefined
    let live = true
    api(`/applications/${applicationId}/obligations`)
      .then((view) => live && setState({ status: 'ready', view }))
      .catch((error) => live && setState((before) => ([403, 404].includes(error.status) ? { status: 'absent', view: null } : { ...before, status: before.view ? 'ready' : 'error', message: error.message })))
    return () => {
      live = false
    }
  }, [applicationId, reads, version, attempt])
  const reload = useCallback(() => setAttempt((count) => count + 1), [])
  // A write answers with the new view, without the purposes to choose from: those stay as they were.
  const accept = useCallback((view) => setState((before) => ({ status: 'ready', view: { ...before.view, ...view } })), [])
  return { ...state, status: reads ? state.status : 'absent', reload, accept }
}

/** One key per opened payment form, so sending it twice starts one payment. */
const newKey = () => (typeof crypto !== 'undefined' && crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(36).slice(2)}`)

const HEALTH = { confirm: 'Payment not confirmed in time', start: 'Payment not started in time' }

/** The case page's Settlements tab. `onChanged` reloads the rest of the case after a change. */
export function ObligationsPanel({ obligations, user, may, held, onChanged }) {
  const notify = useToast()
  const [form, setForm] = useState(null)
  const { view } = obligations
  const close = useCallback(() => setForm(null), [])

  if (obligations.status === 'error') return <ErrorState message={obligations.message} onRetry={obligations.reload} />
  if (!view) return null
  const rights = obligationRights({ view, user, may, held })

  const submit = async (which, body) => {
    const data = await api(which.path, { method: which.method || 'POST', body })
    obligations.accept(data)
    notify(typeof which.message === 'function' ? which.message(data) : which.message)
    onChanged()
  }
  const say = (error) => notify(error.message, { tone: 'error' })
  const addOwn = () =>
    api(`/applications/${view.applicationId}/own-loans`)
      .then(({ loans }) => {
        const others = loans.filter((loan) => !view.buyouts.some((buyout) => buyout.loanApplicationId === loan.id || (buyout.lmsReference && buyout.lmsReference === loan.lmsReference)))
        if (others.length) setForm(addOwnLoanForm(view, others))
        else notify('We found no other loan of this applicant with us.', { tone: 'error' })
      })
      .catch(say)
  const checkReport = () =>
    api(`/applications/${view.applicationId}/non-performing-accounts`, { method: 'POST', body: {} })
      .then((data) => {
        obligations.accept(data)
        notify(data.accounts.length > view.accounts.length ? 'New accounts found on the stored report' : 'Nothing new on the stored report')
        onChanged()
      })
      .catch(say)

  return (
    <div className="space-y-4">
      <Overview view={view} rights={rights} open={setForm} />
      <LoansPanel view={view} rights={rights} open={setForm} onAddOwn={addOwn} newKey={newKey} />
      <AccountsPanel view={view} rights={rights} open={setForm} onCheckReport={checkReport} />
      {rights.change && view.enabled ? <Actions items={[['Add a reported account', () => setForm(addAccountForm(view))]]} /> : null}
      {view.split ? (
        <div className="grid items-start gap-4 2xl:grid-cols-2">
          <SplitPanel view={view} rights={rights} open={setForm} />
          <AffordabilityPanel view={view} />
        </div>
      ) : null}
      <PaymentsPanel view={view} rights={rights} open={setForm} newKey={newKey} />
      <BookingPanel view={view} rights={rights} open={setForm} />
      <HistoryPanel view={view} />
      <ObligationDialog form={form} onClose={close} onSubmit={submit} />
    </div>
  )
}

/** What the loan is for, how far it is, and what it waits for. */
function Overview({ view, rights, open }) {
  const newer = view.rules.version && view.rules.currentVersion && view.rules.version !== view.rules.currentVersion
  const trouble = view.payments.filter((payment) => view.lifecycle.needsReconciliation.includes(payment.id))
  return (
    <Panel
      title={view.purposeLabel}
      description={view.rules.version ? `Judged by version ${view.rules.version} of the rules${newer ? `; version ${view.rules.currentVersion} is in force now` : ''}.` : undefined}
      action={
        <Actions
          className="shrink-0 justify-end"
          items={[
            rights.change && view.enabled && (view.purposes || []).some(({ key }) => key !== view.purpose) && ['Change purpose', () => open(changePurposeForm(view))],
            newer && rights.decide && ['submitted', 'in_review', 'info_requested'].includes(view.status) && ['Use the current rules', () => open(currentRulesForm(view))],
          ]}
        />
      }
    >
      <div className="space-y-5">
        {!view.enabled && (view.buyouts.length || view.accounts.length) ? (
          <Notice title="Loan purposes are switched off">This case is finished under its own rules. New applications can’t ask for this.</Notice>
        ) : null}
        {view.purpose !== 'NORMAL_LOAN' || view.accounts.length ? (
          <ol className="grid gap-2 text-sm sm:grid-cols-2 lg:grid-cols-3" aria-label="Progress">
            {view.lifecycle.stages.map(({ stage, done }) => (
              <li key={stage} className="flex items-start gap-2">
                {done ? <Check className="mt-0.5 size-4 shrink-0 text-success" aria-hidden="true" /> : <Circle className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden="true" />}
                <span className={done ? 'text-foreground' : 'text-muted-foreground'}>
                  {STAGES[stage]?.staff || stage}
                  <span className="sr-only">{done ? ' (done)' : ' (not yet)'}</span>
                </span>
              </li>
            ))}
          </ol>
        ) : (
          <p className="text-sm text-muted-foreground">An ordinary loan. It settles no other loans and no reported account is followed on it.</p>
        )}
        {view.requirements.length ? (
          <div>
            <h3 className="text-sm font-medium text-foreground">Still needed</h3>
            <ul className="mt-2 divide-y rounded-lg border text-sm" aria-label="Still needed">
              {view.requirements.map((need) => (
                <li key={`${need.code}-${need.subjectId || ''}`} className="flex flex-wrap items-start justify-between gap-x-4 gap-y-1 px-4 py-2.5">
                  <span className="min-w-0 flex-1 basis-64 text-foreground">{need.message}</span>
                  <span className="text-xs text-muted-foreground">
                    {WAITING_FOR[need.waitingFor] || need.waitingFor}
                    {need.blocksApproval ? ', holds approval' : ''}
                  </span>
                </li>
              ))}
            </ul>
          </div>
        ) : null}
        {view.overdue.length ? (
          <Notice title="Overdue">
            <ul>
              {view.overdue.map((entry) => (
                <li key={`${entry.kind}-${entry.id}`}>
                  {HEALTH[entry.kind]}: {entry.label}, since {dayLabel(entry.since)}
                </li>
              ))}
            </ul>
          </Notice>
        ) : null}
        {trouble.length ? (
          <Notice tone="danger" title="Payments that need attention">
            <ul>
              {trouble.map((payment) => (
                <li key={payment.id}>
                  {payment.beneficiary}: {payment.status === 'partial' ? 'paid in part' : payment.status === 'reversed' ? 'came back' : 'failed'}
                </li>
              ))}
            </ul>
          </Notice>
        ) : null}
      </div>
    </Panel>
  )
}

const SUBJECTS = { buyout: 'Loan to settle', letter: 'Clearance letter', account: 'Reported account', payment: 'Payment', reapproval: 'Changed split', booking: 'LMS booking', policy: 'Rules' }
const WORDS = {
  RELEASED: 'Taken off',
  active: 'Open',
  settled: 'Settled',
  initiated: 'Started',
  confirmed: 'Confirmed',
  partial: 'Part paid',
  failed: 'Failed',
  reversed: 'Reversed',
  reconciled: 'Reconciled',
  acceptable: 'Acceptable',
  unacceptable: 'Unacceptable',
  pending: 'Waiting',
  awaiting_applicant: 'Waiting for the applicant',
  approved: 'Approved',
  accepted: 'Offer accepted',
  rejected: 'Rejected',
  refused: 'Refused',
  superseded: 'Replaced',
  reopened: 'Approval taken back',
}
const ASSESSED_AT = { submission: 'On submission', approval: 'On approval', reapproval: 'On approval of a changed split' }

const wordFor = (subject, status) => (status === null || status === undefined ? null : subject === 'policy' ? `Version ${status}` : VERIFICATION[status]?.label || WORDS[status] || status)

/** Every decision, newest first. Nothing here can be changed. */
function HistoryPanel({ view }) {
  const [shown, setShown] = useState(false)
  const { reviews, assessments } = view
  if (!reviews.length && !assessments.length) return null
  return (
    <Panel title="Decision history" description={`${reviews.length} ${reviews.length === 1 ? 'decision' : 'decisions'} on this case. They can’t be changed or removed.`} collapsed={!shown} onToggle={() => setShown((value) => !value)}>
      <ul className="divide-y text-sm">
        {[...reviews].reverse().map((review) => {
          const { confirmation, concerns } = review.detail || {}
          return (
            <li key={review.id} className="space-y-1 py-3 first:pt-0 last:pb-0">
              <p className="text-foreground">
                <span className="font-medium">{SUBJECTS[review.subject] || review.subject}</span>: {[wordFor(review.subject, review.fromStatus), wordFor(review.subject, review.toStatus)].filter(Boolean).join(' → ')}
              </p>
              <p className="text-xs text-muted-foreground">
                {review.officerName || 'System'}, {dateTime(review.createdAt)}
              </p>
              {review.comments ? <p className="text-muted-foreground">“{review.comments}”</p> : null}
              {confirmation ? (
                <p className="text-muted-foreground">
                  Confirmed with {confirmation.contact} ({{ phone: 'by phone', email: 'by email', visit: 'in person', portal: 'on their portal', written: 'by letter' }[confirmation.method]}) on {dayLabel(confirmation.confirmedOn)}
                  {confirmation.reference ? `, reference ${confirmation.reference}` : ''}
                </p>
              ) : null}
              {concerns ? (
                <p className="text-muted-foreground">
                  Accepted although {concerns.concerns.join('; ')}: “{concerns.reason}”
                </p>
              ) : null}
            </li>
          )
        })}
      </ul>
      {assessments.length ? (
        <div className="mt-4 border-t pt-4 text-sm">
          <h3 className="font-medium text-foreground">Affordability as it was recorded</h3>
          <ul className="mt-2 space-y-1 text-muted-foreground">
            {[...assessments].reverse().map((entry) => (
              <li key={entry.id}>
                {ASSESSED_AT[entry.stage] || entry.stage}, {dateTime(entry.createdAt)}: {entry.passes ? 'passed' : 'failed'}
                {entry.assessedByName ? `, ${entry.assessedByName}` : ''}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </Panel>
  )
}
