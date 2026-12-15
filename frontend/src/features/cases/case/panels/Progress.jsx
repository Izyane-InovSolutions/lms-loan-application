import React from 'react'
import { Check, CircleDashed } from 'lucide-react'
import { Button } from '@/shared/ui/button'
import { cn } from '@/shared/lib/utils'
import { LMS_SYNC_LABELS } from '@/domain/applications'
import { PHASES } from '@/domain/workflow'
import { roleLabel } from '@/domain/roles'
import { Panel, dateTime, money, timeAgo } from '@/shared/ui/workspace'

/**
 * The recorded steps of this case's workflow (its stage-like states), by part of the
 * journey: what is done, by whom, and the current one with a button for whoever may
 * complete it.
 */
export function StagesPanel({ workflow, application, work = [], onComplete, onReopen, canReopen }) {
  const steps = workflow?.steps || []
  if (!steps.length && !work.length) return null
  const phases = [...new Set(steps.map((step) => step.phase))]
  const checkName = (key) => (workflow.checklist || []).find((check) => check.key === key)?.label?.toLowerCase() || key
  const move = (step) => workflow.actions.find((action) => action.id === step.moveActionId)
  return (
    <Panel title="Stages" description="This workspace’s own steps, done in order.">
      <div className="space-y-5">
        {work.length ? (
          <div>
            <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Appraisal and underwriting</p>
            <ul className="mt-2 space-y-3">
              {work.map((line) => (
                <li key={line.key} className="flex items-start gap-3 text-sm">
                  <span
                    className={cn(
                      'mt-0.5 flex size-5 shrink-0 items-center justify-center rounded-full border',
                      line.state === 'done' || line.state === 'ready' ? 'border-success bg-success text-success-foreground' : line.state === 'current' ? 'border-primary' : 'border-input'
                    )}
                    aria-hidden="true"
                  >
                    {line.state === 'done' || line.state === 'ready' ? <Check className="size-3.5" /> : line.state === 'current' ? <CircleDashed className="size-3.5 text-primary" /> : null}
                  </span>
                  <div className="min-w-0 flex-1">
                    <p className={cn('text-foreground', (line.state === 'current' || line.state === 'ready') && 'font-medium')}>{line.label}</p>
                    <p className="text-xs text-muted-foreground [overflow-wrap:anywhere]">{line.detail}</p>
                  </div>
                </li>
              ))}
            </ul>
          </div>
        ) : null}
        {phases.map((phase) => (
          <div key={phase}>
            <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">{PHASES[phase]}</p>
            <ol className="mt-2 space-y-3">
              {steps
                .filter((step) => step.phase === phase)
                .map((step) => {
                  const progress = step.progress
                  const action = step.current ? move(step) : null
                  const allowed = action && !action.blocked
                  const missing = step.checks.filter((key) => !application.checks?.[key]?.done)
                  return (
                    <li key={step.id} className="flex items-start gap-3 text-sm">
                      <span
                        className={cn(
                          'mt-0.5 flex size-5 shrink-0 items-center justify-center rounded-full border',
                          progress?.done ? 'border-success bg-success text-success-foreground' : step.current ? 'border-primary' : 'border-input'
                        )}
                        aria-hidden="true"
                      >
                        {progress?.done ? <Check className="size-3.5" /> : step.current ? <CircleDashed className="size-3.5 text-primary" /> : null}
                      </span>
                      <div className="min-w-0 flex-1">
                        <p className={cn('text-foreground', step.current && 'font-medium')}>{step.label}</p>
                        {progress?.done ? (
                          <p className="text-xs text-muted-foreground">
                            {progress.byName}, {timeAgo(progress.at)}
                            {progress.note ? `: ${progress.note}` : ''}
                          </p>
                        ) : (
                          <p className="text-xs text-muted-foreground">
                            {step.description || null}
                            {step.roles.length ? `${step.description ? ' ' : ''}For ${step.roles.map((role) => roleLabel(role).toLowerCase()).join(' or ')}.` : ''}
                            {missing.length && step.current ? ` Needs: ${missing.map(checkName).join(', ')}.` : ''}
                          </p>
                        )}
                        {allowed && application.status !== 'info_requested' ? (
                          <Button size="sm" variant="outline" className="mt-2" onClick={() => onComplete(step)}>
                            Mark as done
                          </Button>
                        ) : null}
                        {step.reopenable && canReopen ? (
                          <button type="button" className="mt-1 text-xs font-medium text-primary hover:underline" onClick={() => onReopen(step)}>
                            Reopen
                          </button>
                        ) : null}
                      </div>
                    </li>
                  )
                })}
            </ol>
          </div>
        ))}
      </div>
    </Panel>
  )
}

const VERDICT_TEXT = { approve: 'Approve', decline: 'Decline', return: 'Sent back' }

/** Recommendations and decisions, newest first. */
export function AppraisalsPanel({ appraisals }) {
  if (!appraisals.length) return null
  return (
    <Panel title="Credit decisions">
      <ol className="space-y-4">
        {appraisals.map((appraisal) => (
          <li key={appraisal.id} className="text-sm">
            <p className="font-medium text-foreground">
              {appraisal.kind === 'recommendation' ? 'Recommendation' : 'Decision'}: {VERDICT_TEXT[appraisal.verdict]}
              {appraisal.amount ? ` ${money(appraisal.amount)} over ${appraisal.tenure} months` : ''}
            </p>
            <p className="mt-0.5 text-muted-foreground">{appraisal.rationale}</p>
            {appraisal.conditions ? <p className="mt-0.5 text-muted-foreground">Conditions: {appraisal.conditions}</p> : null}
            <p className="mt-1 text-xs text-muted-foreground">
              {appraisal.officerName}, {dateTime(appraisal.createdAt)}
            </p>
          </li>
        ))}
      </ol>
    </Panel>
  )
}

const LMS_TONES = { synced: 'text-success', failed: 'text-destructive', uncertain: 'text-warning', sending: 'text-primary', pending: 'text-primary' }

/** The Frappe hand-off: status, and the actions that are safe in each state. */
export function LmsPanel({ application, lmsConfigured, canAct, onSend, onReconcile }) {
  if (!lmsConfigured && application.lmsSyncStatus === 'not_configured') return null
  const status = application.lmsSyncStatus
  return (
    <Panel title="Loan management system">
      <p className={cn('text-sm font-medium', LMS_TONES[status] || 'text-foreground')}>{LMS_SYNC_LABELS[status]}</p>
      {application.lmsReference ? <p className="mt-1 text-sm text-muted-foreground">LMS reference {application.lmsReference}</p> : null}
      {application.lmsError ? <p className="mt-1 text-xs text-muted-foreground">{application.lmsError}</p> : null}
      {canAct ? (
        <div className="mt-3 flex flex-wrap gap-2">
          {['waiting', 'pending', 'failed'].includes(status) ? (
            <Button variant="outline" size="sm" onClick={onSend}>
              {status === 'failed' ? 'Try again' : 'Send now'}
            </Button>
          ) : null}
          {status === 'uncertain' ? (
            <Button variant="outline" size="sm" onClick={onReconcile}>
              I’ve checked the LMS
            </Button>
          ) : null}
        </div>
      ) : null}
    </Panel>
  )
}
