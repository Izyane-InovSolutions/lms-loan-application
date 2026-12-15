import React from 'react'
import { Link } from 'react-router-dom'
import { ChevronDown, ChevronRight } from 'lucide-react'

import { Button } from '@/shared/ui/button'
import { cn } from '@/shared/lib/utils'
import { LOAN_TYPE_LABELS } from '@/domain/applications'
import { OutcomeMark, daysSince, money, timeAgo } from '@/shared/ui/workspace'
import { AGEING_STYLES, SORTS, ageing, columnStage, initialsOf } from '../lib/board'

/** A headline figure. Clickable ones filter the board or bring a column into view. */
export function SummaryTile({ icon: Icon, label, value, detail, tone, pressed, onClick }) {
  const body = (
    <>
      <span className="flex items-center gap-2 text-xs font-medium text-muted-foreground">
        <Icon className={cn('size-3.5', tone === 'alert' && 'text-destructive')} aria-hidden="true" />
        {label}
      </span>
      <span className={cn('mt-1 block text-2xl font-semibold tabular-nums tracking-tight text-foreground', tone === 'alert' && 'text-destructive')}>{value}</span>
      <span className="mt-0.5 block truncate text-xs text-muted-foreground">{detail}</span>
    </>
  )
  const className = cn('rounded-xl border bg-card px-4 py-3 text-left shadow-sm', pressed && 'border-destructive/50 ring-1 ring-destructive/30')
  if (!onClick) return <div className={className}>{body}</div>
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={pressed === undefined ? undefined : pressed}
      className={cn(className, 'transition-shadow hover:shadow-soft focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring')}
    >
      {body}
    </button>
  )
}

/** One stage: header with count, value and order, then its cards. */
export function BoardColumn({ column, collapsed, onToggle, onSort, valueShare, slaDays, viewerId, onOpenDraft, privateDrafts = 0 }) {
  const id = `col-${column.key}`
  const stage = columnStage(column.key)
  return (
    // A surface of its own against the page: a border, a light wash of the accent, and the
    // stage's colour along the top, so columns read as lanes whatever the theme.
    <section
      aria-labelledby={id}
      className={cn(
        'flex shrink-0 snap-start flex-col overflow-hidden rounded-xl border border-border bg-[hsl(var(--primary)/0.045)] shadow-sm dark:bg-background',
        collapsed ? 'w-14 self-stretch' : 'w-[85vw] sm:w-72'
      )}
    >
      <span className={cn('block h-1 shrink-0', column.accent || 'bg-primary')} aria-hidden="true" />
      <header className={cn('sticky top-0 z-10 border-b border-border/70 px-3 pb-2 pt-3', collapsed && 'border-b-0 px-2')}>
        <div className={cn('flex items-center gap-2', collapsed && 'flex-col')}>
          <button
            type="button"
            onClick={onToggle}
            aria-expanded={!collapsed}
            aria-controls={`${id}-cards`}
            aria-label={`${collapsed ? 'Expand' : 'Collapse'} ${column.label}`}
            className="rounded p-0.5 text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            {collapsed ? <ChevronRight className="size-4" aria-hidden="true" /> : <ChevronDown className="size-4" aria-hidden="true" />}
          </button>
          <span className={cn('size-2 shrink-0 rounded-full', column.accent)} aria-hidden="true" />
          <h2 id={id} className={cn('truncate text-sm font-semibold text-foreground', collapsed && 'whitespace-nowrap [writing-mode:vertical-rl]')}>
            {column.label}
          </h2>
          <span className={cn('rounded-full bg-background px-1.5 text-xs font-medium tabular-nums text-muted-foreground', !collapsed && 'ml-auto')}>{column.cards.length}</span>
        </div>
        {collapsed ? null : (
          <>
            <div className="mt-1.5 flex items-center justify-between gap-2">
              <p className="text-xs font-medium tabular-nums text-foreground/80">{money(column.value)}</p>
              <div className="flex items-center gap-2">
                <label className="sr-only" htmlFor={`${id}-sort`}>
                  Order {column.label} by
                </label>
                <select
                  id={`${id}-sort`}
                  value={column.sort}
                  onChange={(event) => onSort(event.target.value)}
                  className="h-6 cursor-pointer rounded border-0 bg-transparent pr-1 text-xs text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                >
                  {Object.entries(SORTS).map(([key, sort]) => (
                    <option key={key} value={key}>
                      {sort.label}
                    </option>
                  ))}
                </select>
                {stage ? (
                  <Link to={`/admin/applications?stage=${stage}`} className="rounded text-xs font-medium text-primary hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
                    View all<span className="sr-only"> {column.label} applications</span>
                  </Link>
                ) : null}
              </div>
            </div>
            {valueShare !== null ? (
              <div className="mt-2 h-1 rounded-full bg-border" aria-hidden="true">
                <div className={cn('h-full rounded-full opacity-70', column.accent)} style={{ width: `${Math.max(column.value ? 4 : 0, valueShare * 100)}%` }} />
              </div>
            ) : null}
          </>
        )}
      </header>
      <ol id={`${id}-cards`} hidden={collapsed} className="flex max-h-[calc(100vh-24rem)] min-h-[12rem] flex-col gap-2 overflow-y-auto px-2 pb-2 pt-2">
        {column.cards.length === 0 ? <li className="rounded-lg border border-dashed border-muted-foreground/30 bg-card/60 px-2 py-6 text-center text-xs text-muted-foreground">Nothing here</li> : null}
        {privateDrafts ? (
          <li className="order-last px-1 text-[11px] text-muted-foreground">
            +{privateDrafts} started by customers on their own, kept private
          </li>
        ) : null}
        {column.cards.map((row) => (
          <li key={row.id}>{column.key === 'draft' ? <DraftCard row={row} viewerId={viewerId} onOpen={() => onOpenDraft(row.id)} /> : <CaseCard row={row} slaDays={slaDays} viewerId={viewerId} />}</li>
        ))}
      </ol>
    </section>
  )
}

/** The ended stages folded into one column: counts and value, and a way to open them. */
export function EndedSummary({ columns, onShow }) {
  return (
    <section aria-labelledby="col-ended" className="w-[85vw] shrink-0 snap-start rounded-xl border border-border bg-card p-3 shadow-sm sm:w-60">
      <h2 id="col-ended" className="text-sm font-semibold text-foreground">
        Ended
      </h2>
      <ul className="mt-2 space-y-1.5">
        {columns.map((column) => (
          <li key={column.key} className="flex items-center gap-2 text-xs">
            <span className={cn('size-2 shrink-0 rounded-full', column.accent)} aria-hidden="true" />
            <span className="truncate text-muted-foreground">{column.label}</span>
            <span className="ml-auto tabular-nums text-foreground">{column.cards.length}</span>
          </li>
        ))}
      </ul>
      <Button size="sm" variant="outline" onClick={onShow} className="mt-3 w-full">
        Show ended stages
      </Button>
    </section>
  )
}

/** A case on the board: who, how much, how long, who has it. Opens the case. */
export function CaseCard({ row, slaDays, viewerId }) {
  const age = ageing(row, slaDays)
  const style = AGEING_STYLES[age?.tone] || AGEING_STYLES.ok
  const inStage = daysSince(row.stateEnteredAt || row.submittedAt)
  return (
    <Link
      to={`/admin/applications/${row.id}`}
      className={cn('block rounded-lg border border-l-[3px] bg-card p-3 shadow-sm transition-shadow hover:shadow-soft focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring', style.edge)}
    >
      <div className="flex items-start justify-between gap-2">
        <p className="min-w-0 truncate text-sm font-medium text-foreground">{row.companyName || row.applicantName}</p>
        <p className="shrink-0 text-sm font-semibold tabular-nums text-foreground">{money(row.amount)}</p>
      </div>
      <p className="mt-0.5 truncate text-[11px] text-muted-foreground">
        <span className="font-mono">{row.reference}</span> · {row.productName || LOAN_TYPE_LABELS[row.loanType]}
      </p>
      <div className="mt-2.5 flex items-center justify-between gap-2">
        {row.status === 'info_requested' ? (
          <span className="rounded-full bg-warning/15 px-2 py-0.5 text-[11px] font-medium text-warning">Waiting on applicant</span>
        ) : (
          <OutcomeMark outcome={row.prescreenOutcome} className="rounded-full bg-muted/60 px-2 py-0.5" />
        )}
        <span className="flex items-center gap-1.5">
          {/* Only when it has moved on since submission; otherwise it repeats the age. */}
          {!age || inStage !== age.age ? (
            <span title={`${inStage} ${inStage === 1 ? 'day' : 'days'} in this stage`} className="text-[11px] tabular-nums text-muted-foreground">
              {inStage}d here
            </span>
          ) : null}
          {age ? (
            <span title={`Open ${age.age} days; target ${slaDays}`} className={cn('rounded px-1.5 py-0.5 text-[11px] font-semibold tabular-nums', style.badge)}>
              {age.age}d<span className="sr-only">{age.tone === 'overdue' ? ' open, past the target' : age.tone === 'warn' ? ' open, nearing the target' : ' open'}</span>
            </span>
          ) : null}
          {row.assignedOfficerName ? (
            <span title={row.assignedOfficerName} className="inline-flex size-6 items-center justify-center rounded-full bg-primary/10 text-[10px] font-semibold text-primary">
              <span aria-hidden="true">{initialsOf(row.assignedOfficerName)}</span>
              <span className="sr-only">Assigned to {row.assignedOfficerName}</span>
            </span>
          ) : (
            <span title="Unassigned" className="inline-flex size-6 items-center justify-center rounded-full border border-dashed text-[10px] text-muted-foreground">
              <span aria-hidden="true">–</span>
              <span className="sr-only">Unassigned</span>
            </span>
          )}
        </span>
      </div>
      {row.sourcedByName && row.sourcedBy !== viewerId ? <p className="mt-2 truncate border-t pt-1.5 text-[11px] text-muted-foreground">via {row.sourcedByName}</p> : null}
    </Link>
  )
}

/** A draft on the board: who, how much, how far they got. Opens the draft window. */
export function DraftCard({ row, viewerId, onOpen }) {
  return (
    <button
      type="button"
      onClick={onOpen}
      className="block w-full rounded-lg border border-dashed bg-card p-3 text-left shadow-sm transition-shadow hover:shadow-soft focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
    >
      <div className="flex items-start justify-between gap-2">
        <p className="min-w-0 truncate text-sm font-medium text-foreground">{row.companyName || row.applicantName || row.email}</p>
        {row.amount ? <p className="shrink-0 text-sm font-semibold tabular-nums text-foreground">{money(row.amount)}</p> : null}
      </div>
      <p className="mt-0.5 text-[11px] text-muted-foreground">{row.productName || LOAN_TYPE_LABELS[row.loanType]}</p>
      <div className="mt-2.5 flex items-center gap-2">
        <span className="h-1.5 flex-1 rounded-full bg-muted" aria-hidden="true">
          <span className="block h-full rounded-full bg-primary/60" style={{ width: `${((row.currentStep + 1) / row.stepCount) * 100}%` }} />
        </span>
        <span className="text-[11px] tabular-nums text-muted-foreground">
          Step {row.currentStep + 1} of {row.stepCount}
        </span>
      </div>
      <p className="mt-1.5 truncate text-[11px] text-muted-foreground">
        Saved {timeAgo(row.lastSavedAt)}
        {row.sourcedByName && row.sourcedBy !== viewerId ? `, via ${row.sourcedByName}` : ''}
      </p>
    </button>
  )
}
