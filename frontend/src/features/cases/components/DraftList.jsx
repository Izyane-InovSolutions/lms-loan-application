import React from 'react'
import { FilePen, Loader2 } from 'lucide-react'
import { LOAN_TYPE_LABELS } from '@/domain/applications'
import { EmptyState, FormError, money, timeAgo } from '@/shared/ui/workspace'

/** The Draft stage: unfinished applications, newest save first. Opens one in its own window. */
export function DraftList({ drafts, search, viewerId, onOpen }) {
  const needle = search.trim().toLowerCase()
  const rows = drafts.drafts.filter((row) => !needle || [row.applicantName, row.companyName, row.email].some((field) => String(field || '').toLowerCase().includes(needle)))
  return (
    <div className="space-y-3">
      <div className="overflow-hidden rounded-xl border bg-card">
        {drafts.status === 'loading' || drafts.status === 'idle' ? (
          <p className="flex items-center gap-2 p-6 text-sm text-muted-foreground">
            <Loader2 className="size-4 animate-spin" aria-hidden="true" />
            Loading drafts…
          </p>
        ) : drafts.status === 'error' ? (
          <div className="p-6">
            <FormError message={drafts.message} />
          </div>
        ) : rows.length === 0 ? (
          <EmptyState icon={FilePen} title={needle ? 'No drafts match' : 'No drafts'}>
            Applications started but not yet submitted appear here.
          </EmptyState>
        ) : (
          <ul className="divide-y">
            {rows.map((row) => (
              <li key={row.id}>
                <button type="button" onClick={() => onOpen(row.id)} className="flex w-full flex-wrap items-center gap-x-6 gap-y-2 px-5 py-3 text-left hover:bg-muted/30 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring">
                  <span className="min-w-0 flex-1">
                    <span className="block truncate font-medium text-foreground">{row.companyName || row.applicantName || row.email}</span>
                    <span className="block text-xs text-muted-foreground">
                      {LOAN_TYPE_LABELS[row.loanType]}
                      {row.amount ? `, ${money(row.amount)}` : ''}
                      {row.sourcedByName && row.sourcedBy !== viewerId ? `, via ${row.sourcedByName}` : ''}
                    </span>
                  </span>
                  <span className="flex w-48 items-center gap-2">
                    <span className="h-1.5 flex-1 rounded-full bg-muted" aria-hidden="true">
                      <span className="block h-full rounded-full bg-primary/60" style={{ width: `${((row.currentStep + 1) / row.stepCount) * 100}%` }} />
                    </span>
                    <span className="text-xs tabular-nums text-muted-foreground">
                      Step {row.currentStep + 1} of {row.stepCount}
                    </span>
                  </span>
                  <span className="w-32 text-right text-xs text-muted-foreground">Saved {timeAgo(row.lastSavedAt)}</span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
      {drafts.privateCount ? (
        <p className="text-sm text-muted-foreground">
          {drafts.privateCount} more {drafts.privateCount === 1 ? 'application was' : 'applications were'} started by customers on their own and {drafts.privateCount === 1 ? 'is' : 'are'} kept private.
          With Help with finishing on (Settings), they show here the next time their applicants save.
        </p>
      ) : null}
    </div>
  )
}
