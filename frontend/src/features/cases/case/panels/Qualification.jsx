import React, { useEffect, useState } from 'react'
import { AlertTriangle, Check, CircleDashed, Loader2 } from 'lucide-react'
import { Button } from '@/shared/ui/button'
import { Input } from '@/shared/ui/input'
import { cn } from '@/shared/lib/utils'
import { FACTS, formatFact } from '@/domain/creditRules'
import { compareIncome } from '@/domain/eligibility'
import { Panel, money, timeAgo } from '@/shared/ui/workspace'

const FACT_SNAPSHOT = {
  personal: ['monthly_instalment', 'net_monthly_pay', 'debt_to_income', 'average_monthly_credits', 'applicant_age'],
  business: ['monthly_instalment', 'annual_turnover', 'loan_to_turnover', 'order_value', 'loan_to_order', 'business_age_months'],
}

/**
 * The offer's conditions as a checklist (conditions.js): what must be done before the loan is
 * booked in the LMS and paid out. Each is ticked off with a note of what was seen; booking and
 * payout wait for the last one.
 */
export function ConditionsPanel({ application, canTick, onSet }) {
  const conditions = application.checks?.conditions || []
  const open = conditions.filter((condition) => !condition.met).length
  const [notes, setNotes] = useState({})
  const [busy, setBusy] = useState(null)
  const [error, setError] = useState('')
  const booked = application.lmsSyncStatus === 'synced'
  const set = async (condition, met) => {
    setBusy(condition.id)
    setError('')
    try {
      await onSet(condition, met, notes[condition.id] || '')
      setNotes((prev) => ({ ...prev, [condition.id]: '' }))
    } catch (setError_) {
      setError(setError_.message)
    } finally {
      setBusy(null)
    }
  }
  return (
    <Panel
      title="Conditions before booking"
      description={open ? `${open} of ${conditions.length} still open: the loan isn’t booked in the LMS or paid out until every one is met.` : 'Every condition is met.'}
    >
      <ul className="space-y-3">
        {conditions.map((condition) => (
          <li key={condition.id} className="rounded-md border p-3 text-sm">
            <div className="flex items-start gap-2">
              {condition.met ? <Check className="mt-0.5 size-4 shrink-0 text-success" aria-hidden="true" /> : <CircleDashed className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden="true" />}
              <div className="min-w-0 flex-1">
                <p className={cn('text-foreground', condition.met && 'text-muted-foreground')}>{condition.text}</p>
                {condition.met ? (
                  <p className="text-xs text-muted-foreground">
                    Met{condition.note ? `: ${condition.note}` : ''} — {condition.byName}, {timeAgo(condition.at)}
                  </p>
                ) : null}
              </div>
              {canTick && condition.met && !booked ? (
                <Button type="button" variant="ghost" size="sm" className="h-8" disabled={busy === condition.id} onClick={() => set(condition, false)}>
                  Reopen
                </Button>
              ) : null}
            </div>
            {canTick && !condition.met ? (
              <div className="mt-2 flex flex-col gap-2 sm:flex-row">
                <Input
                  aria-label={`How “${condition.text}” was met`}
                  placeholder="How it was met (optional), e.g. letter from HR received"
                  value={notes[condition.id] || ''}
                  onChange={(event) => setNotes((prev) => ({ ...prev, [condition.id]: event.target.value }))}
                  className="h-9 flex-1 text-sm"
                />
                <Button type="button" size="sm" className="h-9" disabled={busy === condition.id} onClick={() => set(condition, true)}>
                  {busy === condition.id ? <Loader2 className="animate-spin" /> : <Check />}
                  Mark met
                </Button>
              </div>
            ) : null}
          </li>
        ))}
      </ul>
      {error ? <p className="mt-2 text-sm text-destructive">{error}</p> : null}
    </Panel>
  )
}

/**
 * How the applicant came to this product (data.eligibility, filed on submission): matched
 * from their documents, or chosen in the website's loan finder on what they said they earn;
 * the income it went on, and any product eligibility rule (Policy rules) not met. On a
 * finder application an unmet rule didn't stop them: it is for the officer to weigh.
 */
export function QualificationPanel({ application, product }) {
  const outcome = application.data.eligibility
  const matched = outcome.route === 'match'
  const failed = outcome.failed || []
  const unchecked = outcome.unchecked || []
  const incomeWord = application.loanType === 'personal' ? 'Net pay' : 'Monthly revenue'
  // A typed income set against what the documents show (only when the typed one was used).
  const comparison = outcome.incomeSource === 'stated' ? compareIncome(outcome.income, outcome.documentIncome) : null
  return (
    <Panel
      title="How they qualified"
      description={matched ? `Matched to ${product?.name || 'this product'} from their documents.` : `Chose ${product?.name || 'this product'} in the website’s loan finder, on what they said they earn.`}
      className="lg:col-span-2"
    >
      <dl className="grid gap-x-6 gap-y-2 text-sm sm:grid-cols-3">
        <div>
          <dt className="text-muted-foreground">{incomeWord} it went on</dt>
          <dd className="font-medium text-foreground">
            {outcome.income ? money(outcome.income) : '—'}{' '}
            <span className="font-normal text-muted-foreground">{outcome.incomeSource === 'documents' ? '(from documents)' : '(stated, unverified)'}</span>
          </dd>
        </div>
        <div>
          <dt className="text-muted-foreground">{incomeWord} the documents show</dt>
          <dd className="font-medium text-foreground">{outcome.documentIncome ? money(outcome.documentIncome) : 'Not read'}</dd>
        </div>
        <div>
          <dt className="text-muted-foreground">Could borrow up to</dt>
          <dd className="font-medium text-foreground">
            {outcome.maxAmount ? money(outcome.maxAmount) : '—'}
            {outcome.budget ? <span className="font-normal text-muted-foreground"> at {money(outcome.budget)} a month</span> : null}
          </dd>
        </div>
      </dl>
      {comparison?.differs ? (
        <p className="mt-4 flex items-start gap-2 rounded-md border border-warning/40 bg-warning/10 p-3 text-sm text-foreground">
          <AlertTriangle className="mt-0.5 size-4 shrink-0 text-warning" aria-hidden="true" />
          <span>
            The {incomeWord.toLowerCase()} they entered, {money(comparison.stated)}, doesn’t match the {application.loanType === 'personal' ? 'payslip' : 'bank statements'}: {money(comparison.found)} (
            {Math.round((Math.abs(comparison.stated - comparison.found) / comparison.found) * 100)}% {comparison.stated > comparison.found ? 'more' : 'less'} than the documents show).
          </span>
        </p>
      ) : null}
      {failed.length ? (
        <div className="mt-4 rounded-md border border-warning/40 bg-warning/10 p-3 text-sm">
          <p className="flex items-center gap-2 font-medium text-foreground">
            <AlertTriangle className="size-4 text-warning" aria-hidden="true" />
            {outcome.documentIssuesAccepted
              ? 'The applicant chose to continue despite a document issue'
              : failed.length === 1
                ? 'An eligibility rule for this product isn’t met'
                : `${failed.length} eligibility rules for this product aren’t met`}
          </p>
          <ul className="mt-1.5 space-y-1 text-muted-foreground">
            {failed.map((rule) => (
              <li key={rule.id}>
                {rule.requirement} — the documents show {rule.actual}.
              </li>
            ))}
          </ul>
        </div>
      ) : (
        <p className="mt-4 flex items-center gap-2 text-sm text-muted-foreground">
          <Check className="size-4 text-success" aria-hidden="true" />
          Every product eligibility rule that could be checked is met.
        </p>
      )}
      {unchecked.length ? <p className="mt-2 text-xs text-muted-foreground">Couldn’t be checked from the documents: {unchecked.join('; ')}.</p> : null}
    </Panel>
  )
}

/** The GPS position against the typed home address: how far apart, or why they couldn't be compared. */
export function AddressComparison({ location }) {
  if (!location?.address) return null
  const { address, km } = location
  return (
    <div className={cn('mt-3 rounded-md border p-3 text-xs', address.found === false ? 'border-warning/40 bg-warning/5' : 'bg-muted/30')}>
      <p className="text-muted-foreground">
        Home address typed: <span className="font-medium text-foreground">{address.typed ? `“${address.typed}”` : 'none'}</span>
      </p>
      {km !== null && km !== undefined ? (
        <p className="mt-1 text-foreground">
          Found on the map{address.label ? ` (${address.label})` : ''}: <span className="font-semibold">{km < 1 ? 'under 1 km' : `${Math.round(km)} km`}</span> from where they submitted.
        </p>
      ) : address.found === false ? (
        <p className="mt-1 text-foreground">This address couldn’t be found on the map, so it can’t be compared with the GPS position. Check it with the applicant.</p>
      ) : (
        <p className="mt-1 text-muted-foreground">Not compared with the GPS position yet.</p>
      )}
    </div>
  )
}

/** Figures an officer may enter by hand, by loan type (api/_lib/prescreen/reasons.js MANUAL_FIGURES). */
const MANUAL_FIGURES = {
  personal: [
    ['netPay', 'Net monthly pay', 'From the latest payslip'],
    ['averageMonthlyCredits', 'Average monthly bank credits', 'Money paid in per month, from the bank statement'],
  ],
  business: [
    ['averageMonthlyCredits', 'Average monthly bank credits', 'Money paid in per month, from the bank statement'],
    ['annualTurnover', 'Annual turnover', 'From the latest tax return'],
    ['orderValue', 'Order or invoice value', 'From the order or invoice'],
  ],
}

/**
 * The numbers behind affordability, as the server computed them: each with where it came
 * from (read by the AI, or entered by an officer) or, when unknown, why. Officers can
 * enter a figure the AI couldn't read, or correct one it misread; the rules run again.
 */
/** `editRequest` changing (a count) opens the figures for editing: the summary's "Enter the figure". */
export function AffordabilityPanel({ application, prescreen, onSaveFigures, editRequest = 0, collapsible = false, className }) {
  const [editing, setEditing] = useState(false)
  // Folded away to start with where it sits among other cards (Pre-screening at a glance).
  const [collapsed, setCollapsed] = useState(collapsible)
  useEffect(() => {
    if (editRequest && onSaveFigures) {
      setEditing(true)
      setCollapsed(false)
    }
  }, [editRequest])
  if (!prescreen) return null
  const notes = prescreen.facts?._notes || { reasons: {}, sources: {} }
  // Why a figure is unknown, unless a rule that couldn't be checked already says so in the summary.
  const explained = new Set(prescreen.ruleResults.filter((result) => result.state === 'not_evaluated').map((result) => result.fact))
  const missing = FACT_SNAPSHOT[application.loanType].filter((fact) => notes.reasons?.[fact] && prescreen.facts[fact] == null && !explained.has(fact))
  return (
    <Panel
      title="Affordability"
      className={className}
      collapsed={collapsible && collapsed}
      onToggle={collapsible ? () => setCollapsed((value) => !value) : undefined}
      action={
        onSaveFigures && !editing ? (
          <Button variant="ghost" size="sm" onClick={() => setEditing(true)}>
            Enter figures
          </Button>
        ) : null
      }
    >
      <dl className="grid grid-cols-2 gap-x-4 gap-y-3">
        {FACT_SNAPSHOT[application.loanType].map((fact) => {
          const known = prescreen.facts[fact] != null
          return (
            <div key={fact}>
              <dt className="text-xs text-muted-foreground">{FACTS[fact].label}</dt>
              <dd className={cn('text-sm font-medium tabular-nums', known ? 'text-foreground' : 'text-warning')}>{known ? formatFact(fact, prescreen.facts[fact]) : 'Unknown'}</dd>
              {known && notes.sources?.[fact] ? <dd className="text-[11px] text-muted-foreground">{notes.sources[fact]}</dd> : null}
            </div>
          )
        })}
      </dl>
      {missing.length ? (
        <ul className="mt-4 space-y-2 rounded-md border border-warning/30 bg-warning/5 p-3 text-xs text-foreground">
          {missing.map((fact) => (
            <li key={fact}>
              <span className="font-medium">{FACTS[fact].label}: </span>
              {notes.reasons[fact]}
            </li>
          ))}
        </ul>
      ) : null}
      {editing ? (
        <FiguresForm
          application={application}
          onCancel={() => setEditing(false)}
          onSave={async (values) => {
            await onSaveFigures(values)
            setEditing(false)
          }}
        />
      ) : null}
      <p className="mt-3 text-xs text-muted-foreground">Figures read by the AI come from the documents; check them against the originals. Entered figures replace the AI’s.</p>
    </Panel>
  )
}

/** Enter or correct the figures the rules use; a blank field goes back to what the AI read. */
function FiguresForm({ application, onCancel, onSave }) {
  const entered = application.checks?.figures || {}
  const fields = MANUAL_FIGURES[application.loanType] || []
  const [values, setValues] = useState(() => Object.fromEntries(fields.map(([key]) => [key, entered[key]?.value ?? ''])))
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const submit = async (event) => {
    event.preventDefault()
    setBusy(true)
    setError('')
    try {
      await onSave({ ...Object.fromEntries(fields.map(([key]) => [key, values[key] === '' ? null : values[key]])), note })
    } catch (saveError) {
      setError(saveError.message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <form onSubmit={submit} className="mt-4 space-y-3 border-t pt-4">
      <p className="text-xs text-muted-foreground">Read these from the documents. Leave one blank to use what the AI read.</p>
      {fields.map(([key, label, hint]) => (
        <label key={key} className="block text-sm">
          <span className="font-medium text-foreground">{label}</span>
          <span className="block text-xs text-muted-foreground">
            {hint}
            {entered[key] ? ` · entered by ${entered[key].byName}, ${timeAgo(entered[key].at)}` : ''}
          </span>
          <span className="mt-1 flex items-center rounded-md border border-input bg-background focus-within:ring-2 focus-within:ring-ring">
            <span className="pl-3 text-sm text-muted-foreground">K</span>
            <input
              inputMode="decimal"
              value={values[key]}
              onChange={(event) => setValues((prev) => ({ ...prev, [key]: event.target.value.replace(/[^0-9.]/g, '') }))}
              className="h-9 w-full bg-transparent px-2 text-sm tabular-nums focus:outline-none"
              aria-label={label}
            />
          </span>
        </label>
      ))}
      <label className="block text-sm">
        <span className="font-medium text-foreground">Note</span>
        <input
          value={note}
          maxLength={300}
          onChange={(event) => setNote(event.target.value)}
          placeholder="e.g. From the August payslip"
          className="mt-1 h-9 w-full rounded-md border border-input bg-background px-3 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        />
      </label>
      {error ? (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      ) : null}
      <div className="flex justify-end gap-2">
        <Button type="button" variant="ghost" size="sm" onClick={onCancel} disabled={busy}>
          Cancel
        </Button>
        <Button type="submit" size="sm" disabled={busy}>
          {busy ? <Loader2 className="animate-spin" /> : null}
          Save and re-run rules
        </Button>
      </div>
    </form>
  )
}
