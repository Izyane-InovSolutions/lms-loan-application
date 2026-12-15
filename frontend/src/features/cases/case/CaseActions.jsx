import React, { useState } from 'react'
import { CheckCircle2, Loader2, UserPlus } from 'lucide-react'
import { Button } from '@/shared/ui/button'
import { OPEN_STATUSES, WITHDRAWABLE_STATUSES } from '@/domain/applications'
import { caseOwnership } from './ownership'
import { useToast } from '@/shared/ui/workspace'

/**
 * Buttons for the current state's actions (the workflow, src/domain/workflow.js), grouped
 * the way people think of them: approve, decline and send back in one state are one
 * "Decide"; one person's decision is a "Recommend"; a stage's own step is done from the
 * Stages panel. Actions this person can't take say why, instead of disappearing.
 */
// An action still named after where it goes ("Send to Underwriting", the editor's old default)
// is shown as what the person does: recommend it on.
const buttonLabel = (action) => (/^send to\b/i.test(action.label || '') ? 'Recommend' : action.label)

export const groupActions = (input) => {
  const actions = input.map((action) => ({ ...action, label: buttonLabel(action) }))
  const decide = actions.filter((action) => ['approve', 'reject', 'return'].includes(action.kind) && !action.singleStep)
  const hasDecision = decide.some((action) => action.kind === 'approve')
  const single = actions.filter((action) => action.singleStep)
  const groups = []
  if (single.length) groups.push({ key: 'single', type: 'recommend', label: 'Recommend', actions: single, single: true })
  for (const action of actions) {
    if (action.singleStep || (hasDecision && decide.includes(action))) continue
    if (action.kind === 'recommend') groups.push({ key: action.id, type: 'recommend', label: action.label, actions: [action] })
    else if (action.kind === 'pay_out') groups.push({ key: action.id, type: 'pay_out', label: action.label, actions: [action] })
    else if (action.kind === 'move') groups.push({ key: action.id, type: action.claim ? 'claim' : 'move', label: action.label, actions: [action] })
    else groups.push({ key: action.id, type: action.kind, label: action.label, actions: [action] })
  }
  if (hasDecision) groups.push({ key: 'decide', type: 'decide', label: 'Decide', actions: decide })
  return groups
}

/** A greyed-out button with why on hover (a disabled button shows no tooltip of its own) and for screen readers. */
function Held({ reason, children }) {
  return (
    <span title={reason || undefined} className="inline-flex cursor-not-allowed">
      {children}
      {reason ? <span className="sr-only">{reason}</span> : null}
    </span>
  )
}

export function CaseActions({ application, workflow, readOnly, may, userId, canTake, hasEligibleOfficers, onOpen, onClaim, onTake, onTakeHere, onShowWorkflow, earlyOffer = null, onAcceptSigned, onApproveOffer }) {
  const [busy, setBusy] = useState(null)
  const notify = useToast()
  const run = (key, fn) => async () => {
    setBusy(key)
    try {
      await fn()
    } catch (error) {
      notify(error.message, { tone: 'error' })
    } finally {
      setBusy(null)
    }
  }
  const { status } = application
  const unassigned = !application.assignedOfficer
  const open = OPEN_STATUSES.includes(status)
  const withdrawable = WITHDRAWABLE_STATUSES.includes(status)
  const waiting = status === 'info_requested'
  const state = workflow?.state
  // A stage's step is marked done from the Stages panel; here it only says what's next.
  const stepHere = state?.trackProgress

  const { ownerMay } = caseOwnership(application, workflow, userId, { admin: may.admin })
  // Never this person's to take here: left out, not greyed out.
  const groups = groupActions(
    (readOnly ? [] : workflow?.actions || []).filter((action) => !(stepHere && action.kind === 'move') && (ownerMay || action.fourEyes) && !action.roleBlocked)
  )

  // No sentences in the bar: what can't be done yet is greyed out, and says why on hover.
  const buttons = groups.map((group) => {
    const usable = group.actions.filter((action) => !action.blocked)
    // Part of a group held back (approving waits for the legal check while declining is open): said on hover.
    const heldBack = [...new Set(group.actions.filter((action) => action.blocked).map((action) => action.blocked))].join(' ')
    if (!usable.length) {
      return (
        <Held key={group.key} reason={heldBack}>
          <Button variant={group.type === 'reject' || group.type === 'pay_out' || group.type === 'return' ? 'outline' : 'default'} disabled>
            {group.label}
          </Button>
        </Held>
      )
    }
    const [first] = usable
    // Approving is held (underwriting, the appraisal or the legal check isn't done) while declining stays open:
    // a greyed Approve saying why, and Decline beside it, rather than one button that looks as if approval is possible.
    const heldApprove = (group.type === 'decide' || group.single) && group.actions.find((action) => action.kind === 'approve' && action.blocked)
    if (heldApprove) {
      return (
        <React.Fragment key={group.key}>
          <Held reason={heldApprove.blocked}>
            <Button disabled>Approve</Button>
          </Held>
          <Button variant="outline" className="text-destructive hover:text-destructive" onClick={() => onOpen({ type: group.single ? 'recommend' : 'decide', group, action: first })}>
            Decline
          </Button>
        </React.Fragment>
      )
    }
    if (group.type === 'claim') {
      return (
        <Button key={group.key} onClick={run(group.key, () => onClaim(first))} disabled={Boolean(busy)}>
          {busy === group.key ? <Loader2 className="animate-spin" /> : null}
          {group.label}
        </Button>
      )
    }
    const dialogFor = { recommend: 'recommend', decide: 'decide', pay_out: 'disbursed', move: 'move', return: 'return', reject: 'reject' }
    return (
      <Button
        key={group.key}
        variant={group.type === 'reject' ? 'outline' : group.type === 'pay_out' || group.type === 'return' ? 'outline' : 'default'}
        title={heldBack || undefined}
        onClick={() => onOpen({ type: dialogFor[group.type], group, action: first })}
      >
        {group.type === 'pay_out' ? <CheckCircle2 /> : null}
        {group.label}
      </Button>
    )
  })

  const take = (key, onClick) =>
    canTake ? (
      <Button variant="outline" onClick={run(key, onClick)} disabled={Boolean(busy)}>
        {busy === key ? <Loader2 className="animate-spin" /> : <UserPlus />}
        Take the case
      </Button>
    ) : (
      <Held reason="This amount is outside your assignment range.">
        <Button variant="outline" disabled>
          <UserPlus />
          Take the case
        </Button>
      </Held>
    )

  return (
    <div className="flex shrink-0 flex-wrap gap-2">
      {withdrawable && ((may.record && ownerMay) || (may.withdrawOwn && application.sourcedBy === userId)) ? (
        <Button variant="outline" onClick={() => onOpen({ type: 'withdraw' })}>
          {/* At an offer staff approve, turning it down is the customer's Reject. */}
          {(workflow?.offer && !workflow.offer.offerLetter) || (state?.type === 'offer' && earlyOffer?.matches) ? 'Reject' : 'Withdraw'}
        </Button>
      ) : null}
      {!readOnly && state?.roles?.length && state.type !== 'final' && workflow.worksHere && !application.stateAssignee ? take('take-state', onTakeHere) : null}
      {!state?.roles?.length && may.take && open && unassigned ? take('take', onTake) : null}
      {may.takeLegal && state?.type !== 'final' ? take('take-legal', onTakeHere) : null}
      {/* Nobody to hand it to: no button. */}
      {may.assign && open && hasEligibleOfficers ? (
        <Button variant="outline" onClick={() => onOpen({ type: 'assign' })}>
          {unassigned ? 'Assign' : 'Reassign'}
        </Button>
      ) : null}
      {may.work && ownerMay && state?.askApplicant && !waiting ? (
        <Button variant="outline" onClick={() => onOpen({ type: 'request_info' })}>
          Ask the applicant
        </Button>
      ) : null}
      {may.work && ownerMay && waiting ? (
        <Button variant="outline" onClick={() => onOpen({ type: 'cancel_request' })}>
          Cancel the request
        </Button>
      ) : null}
      {/* The step itself is marked done on the Workflow tab. */}
      {!readOnly && stepHere && ownerMay && !waiting ? (
        <Button variant="outline" onClick={onShowWorkflow}>
          Next: {state.stepName}
        </Button>
      ) : null}
      {/* The customer already signed the Loan Offer on these terms (earlyOffer.js): accept from it, no second signature. */}
      {/* An offer stage without the offer letter: staff approve once its documents are done (signed earlier counts). */}
      {may.record && workflow?.offer && !workflow.offer.offerLetter ? (
        workflow.offer.canApprove ? (
          <Button onClick={run('approve-offer', onApproveOffer)} disabled={Boolean(busy)}>
            {busy === 'approve-offer' ? <Loader2 className="animate-spin" /> : <CheckCircle2 />}
            Approve
          </Button>
        ) : (
          <Held reason={workflow.offer.expired ? 'This offer has expired.' : `Waiting for the customer to sign: ${workflow.offer.outstanding.join(', ')}`}>
            <Button disabled>
              <CheckCircle2 />
              Approve
            </Button>
          </Held>
        )
      ) : null}
      {/* Their own offer document, signed on these terms, stands for the offer letter: approve from it. */}
      {may.record && state?.type === 'offer' && workflow?.offer?.offerLetter !== false && earlyOffer ? (
        earlyOffer.matches ? (
          <Button onClick={run('approve-signed', onAcceptSigned)} disabled={Boolean(busy)} title={`The customer signed the ${earlyOffer.label} on these terms`}>
            {busy === 'approve-signed' ? <Loader2 className="animate-spin" /> : <CheckCircle2 />}
            Approve
          </Button>
        ) : (
          <Held reason={earlyOffer.reason}>
            <Button disabled>
              <CheckCircle2 />
              Approve
            </Button>
          </Held>
        )
      ) : null}
      {/* In-person signing of the offer letter: only where the stage sends it and nothing signed stands for it. */}
      {may.record && state?.type === 'offer' && workflow?.offer?.offerLetter !== false && !earlyOffer?.matches ? (
        <Button variant="outline" onClick={() => onOpen({ type: 'accept' })}>
          Record acceptance
        </Button>
      ) : null}
      {buttons}
    </div>
  )
}
