import React from 'react'
import { FileText } from 'lucide-react'

import { Button } from '@/shared/ui/button'
import { cn } from '@/shared/lib/utils'

const TONES = {
  success: 'bg-success/15 text-success',
  warning: 'bg-warning/15 text-warning',
  danger: 'bg-destructive/10 text-destructive',
  neutral: 'bg-secondary text-secondary-foreground',
}

/** Where one thing stands: always words, with the colour only repeating them. `state`: { label, tone }. */
export function Standing({ state }) {
  if (!state) return null
  return <span className={cn('inline-flex items-center whitespace-nowrap rounded-md px-2 py-0.5 text-xs font-medium', TONES[state.tone] || TONES.neutral)}>{state.label}</span>
}

/** A file on the case, opened in a new tab. */
export function FileLink({ applicationId, documentId, children }) {
  if (!documentId) return null
  return (
    <a
      href={`/api/v1/applications/${applicationId}/documents/${documentId}`}
      target="_blank"
      rel="noreferrer"
      className="inline-flex items-center gap-1 font-medium text-primary underline-offset-2 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
    >
      <FileText className="size-3.5" aria-hidden="true" />
      {children}
      <span className="sr-only"> (opens in a new tab)</span>
    </a>
  )
}

/** A row of buttons, or nothing when there are none. `items`: [label, onClick, variant?] or false. */
export function Actions({ items, about, className }) {
  const shown = items.filter(Boolean)
  if (!shown.length) return null
  return (
    <div className={cn('flex flex-wrap gap-2', className)}>
      {shown.map(([label, onClick, variant = 'outline']) => (
        <Button key={label} type="button" size="sm" variant={variant} onClick={onClick}>
          {label}
          {about ? <span className="sr-only">, {about}</span> : null}
        </Button>
      ))}
    </div>
  )
}

/** Labelled values side by side. `items`: [label, value], left out when the value is empty. */
export function Facts({ items, className }) {
  return (
    <dl className={cn('flex flex-wrap gap-x-8 gap-y-3 text-sm', className)}>
      {items
        .filter(([, value]) => value !== null && value !== undefined && value !== '')
        .map(([label, value]) => (
          <div key={label} className="min-w-0">
            <dt className="text-xs text-muted-foreground">{label}</dt>
            <dd className="break-words font-medium tabular-nums text-foreground">{value}</dd>
          </div>
        ))}
    </dl>
  )
}

/** A heads-up inside a card. */
export function Notice({ tone = 'warning', title, children, action }) {
  const styles = { warning: 'border-warning/40 bg-warning/10', danger: 'border-destructive/30 bg-destructive/10', neutral: 'bg-muted/40' }
  return (
    <div className={cn('flex flex-col gap-3 rounded-lg border p-4 text-sm sm:flex-row sm:items-start sm:justify-between', styles[tone])}>
      <div className="min-w-0 space-y-1">
        {title ? <p className="font-medium text-foreground">{title}</p> : null}
        <div className="text-muted-foreground">{children}</div>
      </div>
      {action}
    </div>
  )
}
