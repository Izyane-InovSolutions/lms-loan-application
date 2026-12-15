import React from 'react'
import { CircleDashed } from 'lucide-react'
import { Button } from '@/shared/ui/button'
import { FACTS, describeCondition } from '@/domain/creditRules'
import { Evidence } from './cards'

/**
 * A rule's reason in parts: why it couldn't be checked, what to do, and the button for it.
 * Prescreens from before the parts were stored have one sentence, shown as the why.
 */
const reasonParts = (result) =>
  result.reasonDetail || { why: result.reason || `${FACTS[result.fact]?.label || 'This figure'} isn’t known for this application.`, fix: '', action: null }

const ACTION_LABELS = { enter_figure: 'Enter the figure', ask_applicant: 'Ask the applicant', run_crb: 'Go to credit check', rerun: 'Run the rules again', settings: 'Open settings' }

/**
 * The rules that couldn't run: one card per reason (rules held up by the same missing
 * figure share it), each with the rules, why, and what to do (with its button).
 */
export function UncheckedRules({ results, evidence, actions, onOpenDocument, onOpenDetails }) {
  const groups = []
  for (const result of results) {
    const parts = reasonParts(result)
    const key = `${parts.why}|${parts.fix}`
    const group = groups.find((entry) => entry.key === key)
    if (group) group.results.push(result)
    else groups.push({ key, ...parts, results: [result] })
  }
  return (
    <div className="space-y-2">
      <p className="text-xs font-medium text-foreground">
        Couldn’t check {results.length} {results.length === 1 ? 'rule' : 'rules'}
        <span className="font-normal text-muted-foreground">: a figure each needs isn’t known yet. Until it is, the rule can’t pass or fail.</span>
      </p>
      <ol className="space-y-2">
        {groups.map(({ key, why, fix, action, results: held }) => {
          const run = action ? actions[action] : null
          // Each piece of evidence once, though several rules rest on it.
          const items = held.flatMap(evidence).filter((item, index, list) => list.findIndex((other) => (other.document?.id || other.label) === (item.document?.id || item.label)) === index)
          return (
            <li key={key} className="rounded-lg border border-warning/40 bg-warning/5 p-3 text-sm">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <ul className="min-w-0 space-y-1">
                  {held.map((result) => (
                    <li key={result.id} className="flex items-start gap-2 font-medium text-foreground">
                      <CircleDashed className="mt-0.5 size-4 shrink-0 text-warning" aria-hidden="true" />
                      <span>{describeCondition(result)}</span>
                    </li>
                  ))}
                </ul>
                <span className="shrink-0 rounded-full bg-warning/15 px-2 py-0.5 text-[11px] font-medium text-warning">
                  Couldn’t check{held.length > 1 ? ` ${held.length} rules` : ''}
                </span>
              </div>
              <dl className="mt-2 grid gap-x-3 gap-y-1.5 pl-6 text-xs sm:grid-cols-[6rem_minmax(0,1fr)]">
                <dt className="font-medium text-muted-foreground">Why</dt>
                <dd className="text-foreground">{why}</dd>
                {fix ? (
                  <>
                    <dt className="font-medium text-muted-foreground">What to do</dt>
                    <dd className="text-foreground">{fix}</dd>
                  </>
                ) : null}
              </dl>
              {run || items.length ? (
                <div className="mt-2 flex flex-wrap items-center gap-2 pl-6">
                  {run ? (
                    <Button type="button" size="sm" variant="outline" className="h-7 text-xs" onClick={run}>
                      {ACTION_LABELS[action]}
                    </Button>
                  ) : null}
                  <Evidence items={items} onOpenDocument={onOpenDocument} onOpenDetails={onOpenDetails} className="" />
                </div>
              ) : null}
            </li>
          )
        })}
      </ol>
    </div>
  )
}
