/* eslint-disable react/prop-types */
import React from 'react'
import { AlertTriangle, Calculator, CheckCircle2, Loader2 } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { SummaryRow, SummarySection } from '@/components/application/ApplicationSummary'
import { CLEARANCE, amountOf, loanName, problemMessage, purposeLabel, purposeType } from '@/config/loanPurposes'
import { cn } from '@/lib/utils'

export const exact = (value) => (value === null || value === undefined ? 'To be confirmed' : `K${Number(value).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`)

function Affordability({ title, note, view, applied }) {
  return (
    <div className={cn('rounded-md border p-4', applied ? 'border-primary/40 bg-primary/5' : 'bg-card')}>
      <p className="flex flex-wrap items-center justify-between gap-2 text-sm font-semibold text-foreground">
        {title}
        <span className={cn('inline-flex items-center gap-1 text-xs font-medium', view.passes ? 'text-success' : 'text-destructive')}>
          {view.passes ? <CheckCircle2 className="size-3.5" aria-hidden="true" /> : <AlertTriangle className="size-3.5" aria-hidden="true" />}
          {view.passes ? 'Affordable' : 'Not affordable'}
        </span>
      </p>
      <p className="mt-1 text-xs text-muted-foreground">{note}</p>
      <dl className="mt-2">
        <SummaryRow label="Other repayments a month" value={exact(view.commitments)} />
        <SummaryRow label="Left for this loan a month" value={view.budget === null ? '—' : exact(Math.max(0, view.budget))} />
      </dl>
      {view.passes ? null : <p className="mt-2 text-sm text-foreground">{view.reason}</p>}
    </div>
  )
}

/**
 * What this loan would pay off and what would be left for the applicant, on the Loan terms
 * step. Every figure is the server's (POST /loan-purposes/estimate), from what is typed and
 * from our own records: an estimate, worked out again from verified figures before approval.
 */
export function LoanEstimate({ estimate, amount, onAmount, minimum, maximum }) {
  const { status, data, message } = estimate
  const enough = data?.smallestAmount
  const short = data?.problem?.code === 'settlement_shortfall' && enough > amount
  const over = data?.problem?.code === 'settlement_surplus' && enough < amount
  return (
    <section aria-label="What this loan settles" aria-busy={status === 'loading'} className="rounded-lg border bg-card p-6 shadow-soft">
      <div className="flex items-center gap-3 border-b border-border pb-4">
        <span className="grid size-9 shrink-0 place-items-center rounded-md bg-accent text-accent-foreground">
          <Calculator className="size-4" aria-hidden="true" />
        </span>
        <div className="min-w-0 flex-1">
          <h2 className="text-base font-semibold tracking-tight">What this loan settles</h2>
          <p className="text-sm text-muted-foreground">An estimate. We confirm every amount before we approve the loan.</p>
        </div>
        {status === 'loading' ? <Loader2 className="size-4 animate-spin text-muted-foreground" role="status" aria-label="Working it out" /> : null}
      </div>

      {status === 'error' ? (
        <p role="alert" className="mt-4 text-sm font-medium text-destructive">
          {message}
        </p>
      ) : null}

      {data ? (
        <div className={cn('mt-4 space-y-5', status === 'loading' && 'opacity-60')}>
          <dl>
            <SummaryRow label="Loan amount" value={exact(data.amount)} />
            {data.loans.map((loan, index) => (
              <SummaryRow key={`${loan.label}-${index}`} label={`To settle: ${loan.label}`} value={loan.settlement === null ? 'To be confirmed' : `− ${exact(loan.settlement)}`} />
            ))}
            {data.charges.map((charge) => (
              <SummaryRow key={charge.name} label={charge.name} value={`− ${exact(charge.amount)}`} />
            ))}
          </dl>
          <div className="flex items-center justify-between gap-4 rounded-md bg-primary px-4 py-3.5 text-primary-foreground">
            <span className="text-sm font-semibold">Paid to you</span>
            <span className="text-lg font-bold tabular-nums">{data.complete && data.netPayable >= 0 ? exact(data.netPayable) : data.complete ? exact(0) : 'To be confirmed'}</span>
          </div>
          {data.complete ? null : <p className="text-sm text-muted-foreground">An officer confirms what is left on your loan with us, and then the rest of the figures.</p>}
          {data.problem ? (
            <div role="alert" className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-warning/40 bg-warning/10 p-3 text-sm">
              <span>{problemMessage(data)}</span>
              {(short || over) && enough >= minimum && enough <= maximum ? (
                <Button type="button" variant="outline" size="sm" onClick={() => onAmount(enough)}>
                  Borrow {`K${enough.toLocaleString()}`}
                </Button>
              ) : null}
              {short && enough > maximum ? <span>This loan goes up to K{maximum.toLocaleString()}, so it can’t settle all of these.</span> : null}
            </div>
          ) : null}
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-1 2xl:grid-cols-2">
            <Affordability title="With your repayments today" note="While the loans you want to settle are still being repaid." view={data.affordability.current} applied={data.affordability.applied === 'current'} />
            <Affordability title="Once they are settled" note="When those repayments have stopped." view={data.affordability.projected} applied={data.affordability.applied === 'projected'} />
          </div>
          <p className="text-xs text-muted-foreground">
            {data.affordability.applied === 'current'
              ? 'We decide on your repayments today: loans you still owe count until they are paid off.'
              : 'We take off the loans this one settles once we have confirmed them with the institution.'}
          </p>
        </div>
      ) : status === 'loading' ? (
        <p className="mt-4 text-sm text-muted-foreground">Working out what this loan settles…</p>
      ) : null}
    </section>
  )
}

/** The purpose, and each loan or account with it, on the overview. `onEdit` goes back to the Loan type step. */
export function PurposeSummary({ catalog, purpose, ownLoans, estimate, stepIndex, onEdit }) {
  const type = purposeType(purpose)
  const typed = (value) => (amountOf(value) === null ? '' : exact(amountOf(value)))
  const data = estimate.data
  return (
    <SummarySection title="What this loan is for" stepIndex={stepIndex} onEdit={onEdit}>
      <SummaryRow label="Purpose" value={purposeLabel(catalog, type)} />
      {type === CLEARANCE
        ? purpose.accounts.map((account, index) => (
            <React.Fragment key={index}>
              <SummaryRow label={`Reported account ${index + 1}`} value={`${account.institution}, ${account.accountReference}`} />
              <SummaryRow label="Clearance letter" value={account.hasLetter === 'yes' ? `${account.letterReference}, dated ${account.letterIssuedOn}` : 'To follow'} />
            </React.Fragment>
          ))
        : purpose.loans.map((loan, index) => {
            const own = ownLoans.find((entry) => entry.id === loan.loanId)
            return (
              <React.Fragment key={index}>
                <SummaryRow label={`Loan to settle ${index + 1}`} value={loan.kind === 'internal' ? loanName(loan, index, ownLoans) : `${loan.institution}, ${loan.accountReference}`} />
                <SummaryRow label="Settlement amount" value={loan.kind === 'internal' ? exact(own?.settlementAmount) : typed(loan.settlementAmount)} />
              </React.Fragment>
            )
          })}
      {data ? (
        <>
          <SummaryRow label="Settled altogether" value={exact(data.complete ? data.settlements : null)} />
          <SummaryRow label="Charges taken from the loan" value={exact(data.chargesTotal)} />
          <SummaryRow label="Estimated amount paid to you" value={exact(data.complete ? data.netPayable : null)} />
        </>
      ) : null}
    </SummarySection>
  )
}
