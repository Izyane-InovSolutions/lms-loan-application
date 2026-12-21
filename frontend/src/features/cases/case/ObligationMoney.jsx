import React, { useState } from 'react'
import { Check, Circle, Loader2 } from 'lucide-react'

import { Button } from '@/shared/ui/button'
import { Input } from '@/shared/ui/input'
import { cn } from '@/shared/lib/utils'
import { PAYMENT_STAGES, REAPPROVAL_STATUS, chargesToCome, dayLabel, exactMoney } from '@/domain/obligations'
import { amountOf } from '@/domain/loanPurposes'
import { useTryAffordability } from '../api'
import { Field, FormError, Panel, dateTime } from '@/shared/ui/workspace'
import { Actions, Facts, FileLink, Notice, Standing } from './ObligationParts'
import {
  askReapprovalForm,
  bookingForm,
  confirmPaymentForm,
  decideBookingForm,
  decideReapprovalForm,
  evidenceForm,
  failPaymentForm,
  reconcileForm,
  reopenApprovalForm,
  startPaymentForm,
  topUpState,
} from './obligationActions'

/** Where the loan's money goes: creditors, charges, and what is left for the applicant. */
export function SplitLines({ split }) {
  return (
    <dl className="space-y-2 text-sm">
      <Line label="Loan" value={split.amount} />
      <Line label="Paid to creditors" value={split.settlements} minus />
      {split.deductions.map((entry, index) => (
        <Line key={`${entry.name}-${index}`} label={entry.name} value={entry.amount} minus />
      ))}
      <Line label={Number(split.additionalFunds) < 0 ? 'Short by' : chargesToCome(split) ? 'Left before charges' : 'Left for the applicant'} value={Math.abs(Number(split.additionalFunds))} total />
    </dl>
  )
}

function Line({ label, value, minus = false, total = false }) {
  return (
    <div className={cn('flex items-baseline justify-between gap-4', total && 'border-t pt-2 font-semibold')}>
      <dt className={total ? 'text-foreground' : 'text-muted-foreground'}>{label}</dt>
      <dd className="tabular-nums text-foreground">
        {minus && Number(value) > 0 ? '−' : ''}
        {exactMoney(value)}
      </dd>
    </div>
  )
}

export function SplitPanel({ view, rights, open }) {
  const { split, drift } = view
  if (!split) return null
  const requests = [...view.reapprovals].reverse()
  const waiting = requests.find((request) => ['pending', 'awaiting_applicant'].includes(request.status))
  return (
    <Panel title="Where the money goes" description={!split.complete ? 'Not every loan is verified yet, so this is incomplete.' : chargesToCome(split) ? 'From the verified settlement amounts, before charges.' : 'From the verified settlement amounts and the saved loan terms.'}>
      <div className="space-y-4">
        <SplitLines split={split} />
        {split.problem?.code === 'terms_needed' ? (
          <Notice title="The charges aren’t saved yet">{split.problem.message}</Notice>
        ) : split.problem ? (
          <Notice tone="danger" title="This split can’t be approved or paid">
            {split.problem.message}
          </Notice>
        ) : chargesToCome(split) ? (
          <p className="text-sm text-muted-foreground">No loan terms are saved yet, so this is before charges. This product usually charges about {exactMoney(chargesToCome(split))}.</p>
        ) : null}
        {drift ? (
          <Notice tone="danger" title="The split changed after the approval">
            <p>
              Creditors: {exactMoney(drift.before.settlements)} approved, {exactMoney(drift.now.settlements)} now. Left for the applicant: {exactMoney(drift.before.additionalFunds)} approved, {exactMoney(drift.now.additionalFunds)} now.
            </p>
            <ul className="mt-1 list-disc pl-5">
              {drift.loans
                .filter((loan) => Number(loan.before) !== Number(loan.now))
                .map((loan) => (
                  <li key={loan.id}>
                    {loan.label}: {exactMoney(loan.before)} approved, {exactMoney(loan.now)} now
                  </li>
                ))}
            </ul>
            <p className="mt-1">Payments are on hold until the new split is approved.</p>
          </Notice>
        ) : null}
        {requests.length ? (
          <ul className="space-y-2" aria-label="Requests to approve a changed split">
            {requests.map((request) => (
              <li key={request.id} className="rounded-lg border p-3 text-sm">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-medium text-foreground">Changed split</span>
                  <Standing state={REAPPROVAL_STATUS[request.status]} />
                </div>
                <p className="mt-1 text-muted-foreground">
                  {request.requestedByName}, {dateTime(request.createdAt)}: “{request.reason}”
                </p>
                {request.decidedByName ? (
                  <p className="mt-1 text-muted-foreground">
                    {request.decidedByName}, {dateTime(request.decidedAt)}: “{request.decisionNote}”
                  </p>
                ) : null}
                {request.status === 'pending' && rights.decide ? <Actions className="mt-3" items={[['Decide', () => open(decideReapprovalForm(view, request)), 'default']]} /> : null}
              </li>
            ))}
          </ul>
        ) : null}
        <Actions
          items={[
            drift && !split.problem && !waiting && rights.ask && ['Ask for approval of the new split', () => open(askReapprovalForm(view)), 'default'],
            rights.decide && ['approved', 'accepted'].includes(view.status) && view.payments.every((payment) => ['failed', 'reversed'].includes(payment.status)) && ['Take the approval back', () => open(reopenApprovalForm(view))],
          ]}
        />
      </div>
    </Panel>
  )
}

const VIEWS = [
  ['current', 'As it is today', 'Every loan still counts'],
  ['verified', 'With verified loans settled', 'Unverified loans still count'],
  ['projected', 'With every loan settled', 'What the applicant hopes for'],
  ['actual', 'As paid so far', 'Only confirmed settlements come off'],
]

/** Affordability before and after, and which of those sums the rules go by. */
export function AffordabilityPanel({ view }) {
  const [asked, setAsked] = useState(null)
  const shown = asked?.affordability || view.affordability
  if (!view.affordability) return null
  return (
    <Panel title="Affordability with the loans settled" description={`${exactMoney(shown.amount)} over ${shown.tenure} months, ${exactMoney(shown.instalment)} a month.`}>
      <div className="space-y-4">
        <Notice tone={shown.passes ? 'neutral' : 'danger'} title={shown.passes ? 'The applicant can afford it under the rules' : 'The applicant can’t afford it under the rules'}>
          {shown.reason ? <p>{shown.reason}</p> : null}
          <p>
            {view.rules.provisionalTreatment === 'after_verification'
              ? 'The rules take a loan off the commitments once its figures are verified.'
              : 'The rules take a loan off the commitments only once its creditor has been paid.'}
          </p>
          {shown.conditional ? <p className="mt-1 font-medium text-foreground">It passes only because loans that are still owed were taken off. Every creditor has to be paid before anything else.</p> : null}
        </Notice>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[30rem] text-sm">
            <caption className="sr-only">Commitments and what is left for repayments, before and after the settlements</caption>
            <thead>
              <tr className="border-b text-left text-xs text-muted-foreground">
                <th scope="col" className="py-2 pr-4 font-medium">
                  View
                </th>
                <th scope="col" className="py-2 pr-4 text-right font-medium">
                  Commitments a month
                </th>
                <th scope="col" className="py-2 pr-4 text-right font-medium">
                  Left for repayments
                </th>
                <th scope="col" className="py-2 font-medium">
                  Result
                </th>
              </tr>
            </thead>
            <tbody>
              {VIEWS.map(([key, label, hint]) => (
                <tr key={key} className="border-b last:border-0">
                  <th scope="row" className="py-2 pr-4 text-left font-normal text-foreground">
                    {label}
                    <span className="block text-xs text-muted-foreground">{hint}</span>
                  </th>
                  <td className="py-2 pr-4 text-right tabular-nums">{exactMoney(shown.views[key].commitments)}</td>
                  <td className="py-2 pr-4 text-right tabular-nums">{exactMoney(shown.views[key].budget)}</td>
                  <td className="py-2">
                    <Standing state={shown.views[key].passes ? { label: 'Passes', tone: 'success' } : { label: 'Fails', tone: 'danger' }} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <Facts
          items={[
            ['Income', exactMoney(shown.income)],
            ['Commitments stated', exactMoney(shown.commitments.stated)],
            ['On the credit report', shown.commitments.bureau === null ? null : exactMoney(shown.commitments.bureau)],
            ['Counted', exactMoney(shown.commitments.counted)],
            ['Taken off', exactMoney(shown.commitments.removed)],
          ]}
        />
        {shown.loans.length ? (
          <ul className="space-y-1 text-sm text-muted-foreground">
            {shown.loans.map((loan) => (
              <li key={loan.id}>
                <span className="text-foreground">{loan.label}</span>: {exactMoney(loan.repayment)} a month, {loan.treatment === 'counted' ? 'counted' : 'taken off'}. {loan.reason}
              </li>
            ))}
          </ul>
        ) : null}
        <TryAmount view={view} asked={asked} onAnswer={setAsked} />
      </div>
    </Panel>
  )
}

/** Asks the server for the same sums with another amount. Nothing is saved. */
function TryAmount({ view, asked, onAnswer }) {
  const tryAffordability = useTryAffordability(view.applicationId)
  const [amount, setAmount] = useState('')
  const [tenure, setTenure] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const submit = async (event) => {
    event.preventDefault()
    setBusy(true)
    setError('')
    try {
      onAnswer(await tryAffordability({ amount: amountOf(amount), tenure: tenure.trim() }))
    } catch (failure) {
      setError(failure.message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <form onSubmit={submit} className="space-y-3 rounded-lg border p-4" noValidate>
      <p className="text-sm font-medium text-foreground">Try another amount</p>
      <div className="flex flex-wrap items-end gap-3">
        <div className="w-36">
          <Field id="try-amount" label="Amount">
            <Input id="try-amount" inputMode="decimal" autoComplete="off" value={amount} onChange={(event) => setAmount(event.target.value)} />
          </Field>
        </div>
        <div className="w-28">
          <Field id="try-tenure" label="Months">
            <Input id="try-tenure" inputMode="numeric" autoComplete="off" value={tenure} onChange={(event) => setTenure(event.target.value)} />
          </Field>
        </div>
        <Button type="submit" size="sm" variant="outline" disabled={busy || (!amount.trim() && !tenure.trim())}>
          {busy ? <Loader2 className="animate-spin" aria-hidden="true" /> : null}
          Work it out
        </Button>
        {asked ? (
          <Button type="button" size="sm" variant="ghost" onClick={() => onAnswer(null)}>
            Back to the case’s own figures
          </Button>
        ) : null}
      </div>
      <FormError message={error} />
      {asked ? (
        <div className="space-y-2 text-sm" aria-live="polite">
          <p className="text-muted-foreground">The figures above are for the amount you tried. Nothing was saved.</p>
          {asked.split ? <SplitLines split={asked.split} /> : null}
          {asked.split?.problem ? <p className="text-destructive">{asked.split.problem.message}</p> : null}
        </div>
      ) : null}
    </form>
  )
}

/** The payments to creditors and the top-up. Each is an instruction somebody carries out at the bank. */
export function PaymentsPanel({ view, rights, open, newKey }) {
  const topUp = topUpState(view)
  if (!view.split || (!view.payments.length && !view.conditions.length)) return null
  return (
    <Panel title="Payments" description="This system moves no money. It records payments made at the bank, and who confirmed them.">
      <div className="space-y-5">
        {view.conditions.length ? (
          <div>
            <h3 className="text-sm font-medium text-foreground">Before the top-up or payout</h3>
            <ul className="mt-2 space-y-1.5 text-sm">
              {view.conditions.map((condition) => (
                <li key={condition.key} className="flex items-start gap-2">
                  {condition.met ? <Check className="mt-0.5 size-4 shrink-0 text-success" aria-hidden="true" /> : <Circle className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden="true" />}
                  <span className={condition.met ? 'text-muted-foreground' : 'text-foreground'}>
                    {condition.label}
                    <span className="sr-only">{condition.met ? ' (done)' : ' (not yet)'}</span>
                  </span>
                </li>
              ))}
            </ul>
          </div>
        ) : null}
        {view.payments.length ? (
          <ul className="space-y-3">
            {[...view.payments].reverse().map((payment) => (
              <li key={payment.id}>
                <Payment view={view} payment={payment} rights={rights} open={open} />
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-sm text-muted-foreground">No payment started yet.</p>
        )}
        {topUp ? (
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border p-4 text-sm">
            <div>
              <p className="font-medium text-foreground">Top-up for the applicant: {exactMoney(topUp.amount)}</p>
              {topUp.waiting.length ? <p className="text-muted-foreground">Waits until everything in the list above is done.</p> : null}
            </div>
            {rights.start && !topUp.waiting.length ? <Actions items={[['Start the top-up', () => open(startPaymentForm(view, { amount: topUp.amount, idempotencyKey: newKey() })), 'default']]} /> : null}
          </div>
        ) : null}
      </div>
    </Panel>
  )
}

function Payment({ view, payment, rights, open }) {
  const loan = view.buyouts.find((entry) => entry.id === payment.buyoutId) || null
  const waiting = payment.status === 'initiated'
  const paid = ['confirmed', 'partial'].includes(payment.status)
  const creditor = Boolean(loan) && loan.kind !== 'internal'
  const label = payment.component === 'top_up' ? `Top-up to ${payment.beneficiary}` : `Settlement to ${payment.beneficiary}`
  return (
    <article className="space-y-3 rounded-lg border p-4 text-sm" aria-label={label}>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h3 className="font-medium text-foreground">{label}</h3>
          {payment.beneficiaryAccount ? <p className="text-xs text-muted-foreground">Account {payment.beneficiaryAccount}</p> : null}
        </div>
        <Standing state={PAYMENT_STAGES[payment.stage]} />
      </div>
      <Facts
        items={[
          ['Due', exactMoney(payment.amount)],
          ['Arrived', payment.confirmedAmount === null ? null : exactMoney(payment.confirmedAmount)],
          ['Reference', payment.paymentReference],
          ['Paid on', payment.paymentDate ? dayLabel(payment.paymentDate) : null],
          ['Creditor’s reference', payment.confirmationReference],
          ['Started by', `${payment.initiatedByName}, ${dateTime(payment.initiatedAt)}`],
          ['Confirmed by', payment.confirmedByName ? `${payment.confirmedByName}, ${dateTime(payment.confirmedAt)}` : null],
          ['Reconciled', payment.reconciledByName ? `${payment.reconciledByName}, ${dateTime(payment.reconciledAt)} (${payment.reconciliationReference})` : null],
        ]}
      />
      {payment.failureReason ? (
        <p className="text-destructive">
          {payment.failedByName}, {dateTime(payment.failedAt)}: “{payment.failureReason}”
        </p>
      ) : null}
      <div className="flex flex-wrap gap-x-4 gap-y-2">
        <FileLink applicationId={view.applicationId} documentId={payment.proofDocumentId}>
          Proof of payment
        </FileLink>
        <FileLink applicationId={view.applicationId} documentId={payment.confirmationDocumentId}>
          Creditor’s confirmation
        </FileLink>
      </div>
      {waiting && !payment.proofDocumentId ? <p className="text-muted-foreground">Not confirmed. Add the proof of payment first.</p> : null}
      {rights.pays ? (
        <Actions
          about={label}
          items={[
            waiting && [payment.proofDocumentId ? 'Replace the proof' : 'Add proof of payment', () => open(evidenceForm(view, payment, 'payment_proof'))],
            waiting && creditor && [payment.confirmationDocumentId ? 'Replace the creditor’s confirmation' : 'Add the creditor’s confirmation', () => open(evidenceForm(view, payment, 'settlement_confirmation'))],
            waiting && payment.proofDocumentId && ['Confirm payment', () => open(confirmPaymentForm(view, payment, loan)), 'default'],
            payment.component === 'top_up' && payment.status === 'confirmed' && !payment.reconciledAt && ['Reconcile', () => open(reconcileForm(view, payment))],
            (waiting || paid) && [waiting ? 'It failed' : 'It came back', () => open(failPaymentForm(view, payment))],
          ]}
        />
      ) : null}
    </article>
  )
}

const BOOKING_STATUS = {
  synced: { label: 'Booked', tone: 'success' },
  sending: { label: 'Being sent', tone: 'warning' },
  failed: { label: 'Not booked: the LMS refused it', tone: 'danger' },
  uncertain: { label: 'Not confirmed', tone: 'warning' },
  waiting: { label: 'Waiting', tone: 'neutral' },
  not_configured: { label: 'Not booked', tone: 'neutral' },
}

/** Whether the new loan is in the LMS. A booking made by hand counts once a second person found it there. */
export function BookingPanel({ view, rights, open }) {
  const { booking } = view
  if (!booking || !PAYABLE_STATUSES.includes(view.status)) return null
  return (
    <Panel title="The new loan in the LMS" description={booking.needed ? 'The rules want it booked before the top-up is paid.' : 'The rules don’t hold the top-up for it.'}>
      <div className="space-y-4 text-sm">
        <div className="flex flex-wrap items-center gap-3">
          <Standing state={BOOKING_STATUS[booking.status] || { label: booking.status, tone: 'neutral' }} />
          {booking.reference ? <span className="text-foreground">LMS loan {booking.reference}</span> : null}
          {booking.bookedAt ? <span className="text-muted-foreground">{dateTime(booking.bookedAt)}</span> : null}
        </div>
        {booking.error ? <p className="text-muted-foreground">{booking.error}</p> : null}
        {booking.records.length ? (
          <ul className="space-y-2">
            {[...booking.records].reverse().map((record) => (
              <li key={record.id} className="space-y-2 rounded-lg border p-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-medium text-foreground">
                    Booked by hand: {record.lmsReference}, {exactMoney(record.amount)}, {dayLabel(record.bookedOn)}
                  </span>
                  <Standing
                    state={{ pending: { label: 'Waiting to be checked', tone: 'warning' }, confirmed: { label: 'Found in the LMS', tone: 'success' }, rejected: { label: 'Not found as recorded', tone: 'danger' } }[record.status]}
                  />
                </div>
                <p className="text-muted-foreground">
                  {record.recordedByName}, {dateTime(record.createdAt)}
                  {record.note ? `: “${record.note}”` : ''}
                </p>
                {record.decidedByName ? (
                  <p className="text-muted-foreground">
                    {record.decidedByName}, {dateTime(record.decidedAt)}: “{record.decisionNote}”
                  </p>
                ) : null}
                <FileLink applicationId={view.applicationId} documentId={record.documentId}>
                  Evidence
                </FileLink>
                {record.status === 'pending' && rights.pays ? <Actions items={[['Check this booking', () => open(decideBookingForm(view, record)), 'default']]} /> : null}
              </li>
            ))}
          </ul>
        ) : null}
        {booking.manual.allowed && rights.pays ? (
          <Actions items={[['Record a booking made by hand', () => open(bookingForm(view))]]} />
        ) : booking.status !== 'synced' && booking.manual.reason ? (
          <p className="text-muted-foreground">{booking.manual.reason}</p>
        ) : null}
        <p className="text-xs text-muted-foreground">Sending the loan to the LMS, and looking up one that wasn’t confirmed, is on the Workflow tab.</p>
      </div>
    </Panel>
  )
}

const PAYABLE_STATUSES = ['accepted', 'disbursed']
