import React from 'react'
import { Check, CircleDashed, ShieldAlert, ShieldCheck } from 'lucide-react'
import { cn } from '@/shared/lib/utils'
import { checklistOf } from '@/domain/stages'
import { timeAgo } from '@/shared/ui/workspace'

const ZRA_STATUS = {
  verified: { label: 'Verified with ZRA', tone: 'text-success', icon: ShieldCheck },
  mismatch: { label: 'ZRA record differs', tone: 'text-warning', icon: ShieldAlert },
  not_found: { label: 'Not found at ZRA', tone: 'text-destructive', icon: ShieldAlert },
  unavailable: { label: 'ZRA check didn’t run', tone: 'text-muted-foreground', icon: CircleDashed },
}

/** The automatic taxpayer check run after submission (api/_lib/zra/verifyApplication.js). */
function ZraResult({ zra }) {
  const status = ZRA_STATUS[zra.status] || ZRA_STATUS.unavailable
  const Icon = status.icon
  return (
    <div className="rounded-lg border bg-muted/30 p-3 text-sm">
      <p className={cn('flex items-center gap-2 font-medium', status.tone)}>
        <Icon className="size-4 shrink-0" aria-hidden="true" />
        {status.label}
        <span className="ml-auto text-xs font-normal text-muted-foreground">by {zra.lookupType}, {timeAgo(zra.at)}</span>
      </p>
      {zra.tpin ? (
        <p className="mt-1 text-xs text-muted-foreground">
          {zra.name} · TPIN <span className="font-mono">{zra.tpin}</span>
        </p>
      ) : null}
      {zra.status === 'mismatch' ? (
        <ul className="mt-1.5 list-disc space-y-0.5 pl-5 text-xs text-foreground">
          {zra.nameMatches === false ? <li>The name at ZRA differs from the application.</li> : null}
          {(zra.documentMismatches || []).map((document) => (
            <li key={document.slot}>
              {document.label} shows TPIN <span className="font-mono">{document.tpin}</span>.
            </li>
          ))}
        </ul>
      ) : null}
      {zra.status === 'unavailable' ? <p className="mt-1 text-xs text-muted-foreground">ZRA couldn’t be reached. Verify the taxpayer manually.</p> : null}
    </div>
  )
}

/**
 * The officer's checks (Settings → Stages), ticked where an action needs them: in the
 * recommend and stage dialogs. `only` limits it to those keys; `required` marks the ones
 * the action waits for.
 */
export function VerificationChecklist({ application, checklist, only, required = [], editable, onToggle, showZra = false }) {
  const checks = checklistOf({ checklist }).filter((check) => !only || only.includes(check.key))
  if (!checks.length && !(showZra && application.checks?.zra)) return null
  return (
    <fieldset className="space-y-3 rounded-lg border p-4">
      <legend className="px-1 text-sm font-medium text-foreground">Verification</legend>
      {showZra && application.checks?.zra ? <ZraResult zra={application.checks.zra} /> : null}
      <ul className="space-y-3">
        {checks.map((check) => {
          const { key } = check
          const state = application.checks?.[key]
          return (
            <li key={key} className="flex items-start gap-3">
              <button
                type="button"
                disabled={!editable}
                onClick={() => onToggle(key, !state?.done)}
                aria-pressed={Boolean(state?.done)}
                aria-label={`${check.label}: ${state?.done ? 'done' : 'not done'}`}
                className={cn(
                  'mt-0.5 flex size-5 shrink-0 items-center justify-center rounded border transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-default',
                  state?.done ? 'border-success bg-success text-success-foreground' : 'border-input bg-background hover:border-primary'
                )}
              >
                {state?.done ? <Check className="size-3.5" aria-hidden="true" /> : null}
              </button>
              <div className="min-w-0 text-sm">
                <p className="text-foreground">
                  {check.label}
                  {required.includes(key) ? <span className="text-muted-foreground"> (required)</span> : null}
                </p>
                {state?.done && state.by ? (
                  <p className="text-xs text-muted-foreground">
                    {state.by}, {timeAgo(state.at)}
                  </p>
                ) : null}
              </div>
            </li>
          )
        })}
      </ul>
    </fieldset>
  )
}
