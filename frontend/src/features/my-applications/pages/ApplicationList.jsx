import React, { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { Inbox, Loader2, LogOut } from 'lucide-react'

import { Button } from '@/shared/ui/button'
import { cn } from '@/shared/lib/utils'
import { formatKwacha } from '@/domain/loanProducts'
import { LOAN_TYPE_LABELS } from '@/domain/applications'
import { api } from '@/shared/api/client'
import { dateLabel } from './dateLabel'
import { ApplicationDetail } from './ApplicationDetail'

export function Applications({ user, onSignOut }) {
  const [state, setState] = useState({ status: 'loading' })
  const [openId, setOpenId] = useState(null)

  const load = useCallback(async () => {
    try {
      const data = await api('/me/applications')
      setState({ status: 'ready', ...data })
    } catch (error) {
      setState({ status: 'error', message: error.message })
    }
  }, [])

  useEffect(() => {
    load()
  }, [load])

  if (openId) return <ApplicationDetail id={openId} email={user.email} onBack={() => { setOpenId(null); load() }} />

  return (
    <div className="mx-auto max-w-3xl">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-3xl font-semibold tracking-tight">Your applications</h1>
          <p className="mt-1 text-muted-foreground">Signed in as {user.email}</p>
        </div>
        <div className="flex gap-2">
          <Button asChild variant="outline" size="sm">
            <Link to="/">Apply again</Link>
          </Button>
          <Button variant="ghost" size="sm" onClick={onSignOut}>
            <LogOut />
            Sign out
          </Button>
        </div>
      </div>

      {state.status === 'loading' ? (
        <Loader2 className="mt-10 size-6 animate-spin text-muted-foreground" aria-label="Loading" />
      ) : state.status === 'error' ? (
        <p role="alert" className="mt-8 text-destructive">{state.message}</p>
      ) : state.applications.length === 0 && state.earlier.length === 0 ? (
        <div className="mt-10 rounded-xl border p-10 text-center">
          <Inbox className="mx-auto size-8 text-muted-foreground" aria-hidden="true" />
          <p className="mt-3 font-medium">No applications for this email yet</p>
          <p className="mt-1 text-sm text-muted-foreground">If you applied with a different address, sign out and use that one.</p>
        </div>
      ) : (
        <>
          <ul className="mt-8 space-y-4">
            {state.applications.map((application) => (
              <li key={application.id}>
                <button
                  type="button"
                  onClick={() => setOpenId(application.id)}
                  className={cn(
                    'w-full rounded-xl border bg-card p-5 text-left transition-colors hover:border-primary/40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring',
                    application.status === 'info_requested' && 'border-warning/60 bg-warning/5',
                    application.offer && 'border-success/60 bg-success/5'
                  )}
                >
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div>
                      <p className="text-lg font-semibold">
                        {formatKwacha(application.amount)} {(application.productName || LOAN_TYPE_LABELS[application.loanType]).toLowerCase()}
                      </p>
                      <p className="text-sm text-muted-foreground">
                        {application.reference}, submitted {dateLabel(application.submittedAt)}
                      </p>
                    </div>
                    <StatusPill application={application} />
                  </div>
                  <Progress status={application.status} />
                  <p className="mt-3 text-sm text-muted-foreground">
                    {application.status === 'info_requested' || application.offer ? <span className="font-medium text-foreground">Action needed: </span> : null}
                    {application.statusDetail}
                  </p>
                </button>
              </li>
            ))}
          </ul>
          {state.earlier.length ? (
            <section className="mt-10">
              <h2 className="text-base font-semibold">Earlier applications</h2>
              <p className="text-sm text-muted-foreground">Made before this page existed. Contact us for details.</p>
              <ul className="mt-3 divide-y rounded-xl border">
                {state.earlier.map((application) => (
                  <li key={application.reference} className="flex flex-wrap items-center justify-between gap-2 px-4 py-3 text-sm">
                    <span>
                      {application.reference}, {application.amount ? formatKwacha(application.amount) : ''} {LOAN_TYPE_LABELS[application.loanType]?.toLowerCase()}
                    </span>
                    <span className="text-muted-foreground">{application.status}</span>
                  </li>
                ))}
              </ul>
            </section>
          ) : null}
        </>
      )}
    </div>
  )
}

export const TONE = {
  accepted: 'bg-success/15 text-success',
  withdrawn: 'bg-muted text-muted-foreground',
  expired: 'bg-muted text-muted-foreground',
  submitted: 'bg-secondary text-secondary-foreground',
  in_review: 'bg-accent text-accent-foreground',
  pending_approval: 'bg-accent text-accent-foreground',
  info_requested: 'bg-warning/15 text-warning',
  approved: 'bg-success/15 text-success',
  disbursed: 'bg-success/15 text-success',
  declined: 'bg-muted text-muted-foreground',
}

export function StatusPill({ application }) {
  return <span className={cn('rounded-full px-3 py-1 text-xs font-semibold', TONE[application.status])}>{application.statusLabel}</span>
}

// The applicant's view of the journey has three stops; the internal stages map onto them.
export const STAGES = ['Received', 'Being reviewed', 'Decision']
export const stageIndex = (status) => (status === 'submitted' ? 0 : ['approved', 'accepted', 'declined', 'disbursed', 'withdrawn', 'expired'].includes(status) ? 2 : 1)

export function Progress({ status }) {
  const current = stageIndex(status)
  return (
    <ol className="mt-4 grid grid-cols-3 gap-2" aria-label="Progress">
      {STAGES.map((stage, index) => (
        <li key={stage} className="space-y-1.5">
          <span className={cn('block h-1.5 rounded-full', index <= current ? (['declined', 'withdrawn', 'expired'].includes(status) && index === 2 ? 'bg-muted-foreground/60' : 'bg-primary') : 'bg-muted')} />
          <span className={cn('block text-xs', index <= current ? 'font-medium text-foreground' : 'text-muted-foreground')}>
            {stage}
            {index === current ? <span className="sr-only"> (current)</span> : null}
          </span>
        </li>
      ))}
    </ol>
  )
}

