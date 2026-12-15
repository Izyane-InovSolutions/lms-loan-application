import { APPLICATION_STATUSES } from '@/domain/applications'
import { daysSince } from '@/shared/ui/workspace'

// The Applications tab a column's "view all" link opens: its stage (an end: its state).
export const columnStage = (key) => (key === 'closed' ? 'withdrawn' : key.replace(/^retired:/, ''))

// Card order within a column. "Waiting longest" puts the case that needs a push first.
export const SORTS = {
  waiting: { label: 'Waiting longest', compare: (a, b) => sinceOf(a) - sinceOf(b) },
  newest: { label: 'Newest', compare: (a, b) => sinceOf(b) - sinceOf(a) },
  largest: { label: 'Largest', compare: (a, b) => (b.amount || 0) - (a.amount || 0) },
}

// When a card arrived where it is: its stage for a case, its last save for a draft.
export const sinceOf = (row) => new Date(row.lastSavedAt || row.stateEnteredAt || row.submittedAt || 0).getTime()

export const initialsOf = (name) =>
  String(name || '')
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((part) => part[0])
    .join('')
    .toUpperCase()

/** How far a case is through its target time: nothing, getting close, or past it. */
export const ageing = (row, slaDays) => {
  if (!APPLICATION_STATUSES[row.status]?.open) return null
  const age = daysSince(row.submittedAt)
  if (age >= slaDays) return { tone: 'overdue', age }
  if (age >= Math.max(1, Math.ceil(slaDays / 2))) return { tone: 'warn', age }
  return { tone: 'ok', age }
}

export const AGEING_STYLES = {
  overdue: { edge: 'border-l-destructive', badge: 'bg-destructive/10 text-destructive' },
  warn: { edge: 'border-l-warning', badge: 'bg-warning/15 text-warning' },
  ok: { edge: 'border-l-transparent', badge: 'text-muted-foreground' },
}
