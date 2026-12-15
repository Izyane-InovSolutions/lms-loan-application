import React, { useId } from 'react'
import { AlertTriangle, CheckCircle2, CircleDashed, Loader2, Paperclip } from 'lucide-react'
import { cn } from '@/shared/lib/utils'

export const textareaClass =
  'w-full rounded-md border border-input bg-background px-3 py-2 text-sm text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-50'

export const today = () => new Date().toISOString().slice(0, 10)

/** "Complete", or what is missing, for a section's header. */
export function SectionState({ complete, missing = [], issues = 0, earlier = false }) {
  if (complete) {
    return (
      <span
        title={earlier ? 'Accepted from the review done before underwriting was set up' : undefined}
        className="inline-flex shrink-0 items-center gap-1 rounded-full bg-success/15 px-2.5 py-0.5 text-xs font-medium text-success"
      >
        <CheckCircle2 className="size-3.5" aria-hidden="true" />
        {earlier ? 'Complete (earlier review)' : 'Complete'}
      </span>
    )
  }
  return (
    <span
      title={missing.length ? `Missing: ${missing.join(', ')}` : undefined}
      className={cn('inline-flex shrink-0 items-center gap-1 rounded-full px-2.5 py-0.5 text-xs font-medium', issues ? 'bg-destructive/10 text-destructive' : 'bg-warning/15 text-warning')}
    >
      {issues ? <AlertTriangle className="size-3.5" aria-hidden="true" /> : <CircleDashed className="size-3.5" aria-hidden="true" />}
      {issues ? `${issues} ${issues === 1 ? 'issue' : 'issues'}` : `${missing.length} to do`}
    </span>
  )
}

export function Missing({ entry }) {
  if (!entry || entry.complete) return null
  return <p className="text-xs text-muted-foreground [overflow-wrap:anywhere]">Missing: {entry.missing.join(', ')}.</p>
}

export function Labelled({ label, error, className, children }) {
  return (
    <label className={cn('block space-y-1 text-xs text-muted-foreground', className)}>
      {label}
      {children}
      {error ? <span className="block text-xs text-destructive">{error}</span> : null}
    </label>
  )
}

export function Facts({ rows }) {
  const shown = rows.filter(([, value]) => value !== null && value !== undefined && value !== '')
  if (!shown.length) return null
  return (
    <dl className="grid gap-x-4 gap-y-2 text-sm sm:grid-cols-2">
      {shown.map(([label, value]) => (
        <div key={label} className="min-w-0">
          <dt className="text-xs text-muted-foreground">{label}</dt>
          <dd className="text-foreground [overflow-wrap:anywhere]">{value}</dd>
        </div>
      ))}
    </dl>
  )
}

export function SubHeading({ children }) {
  return <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">{children}</p>
}

/** A file button: a label around a hidden input, so it opens the picker. */
export function FilePicker({ label, busy, onFile, disabled = false, variant = 'outline' }) {
  const id = useId()
  return (
    <label
      htmlFor={id}
      className={cn(
        'inline-flex h-8 shrink-0 cursor-pointer items-center gap-1.5 rounded-md px-3 text-xs font-medium focus-within:ring-2 focus-within:ring-ring',
        variant === 'outline' ? 'border border-input hover:bg-muted/40' : 'bg-primary text-primary-foreground hover:bg-primary/90',
        disabled && 'pointer-events-none opacity-50'
      )}
    >
      {busy ? <Loader2 className="size-3.5 animate-spin" aria-hidden="true" /> : <Paperclip className="size-3.5" aria-hidden="true" />}
      {label}
      <input
        id={id}
        type="file"
        accept="application/pdf,image/jpeg,image/png"
        className="sr-only"
        disabled={disabled}
        onChange={(event) => {
          const file = event.target.files?.[0]
          event.target.value = ''
          if (file) onFile(file)
        }}
      />
    </label>
  )
}
