import React, { useEffect, useState } from 'react'
import { CheckCircle2, Loader2 } from 'lucide-react'
import { Button } from '@/shared/ui/button'
import { Input } from '@/shared/ui/input'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/shared/ui/dialog'
import { requestableSlots } from '@/domain/applications'
import { roleLabel } from '@/domain/roles'
import { checklistOf } from '@/domain/stages'
import { SignaturePad } from '@/shared/ui/SignaturePad'
import { FormError, money } from '@/shared/ui/workspace'
import { ActionDialog } from './ActionDialog'
import { VerificationChecklist } from './CasePanels'
import { CALCULATIONS, FREQUENCIES, perPeriod } from '@/domain/loanTerms'
import { lendingCover } from '@/domain/appraisal'
import { CoverWarning } from './UnderwritingPanel'

/** Accepting the offer in person: the customer reads back the code emailed to them. */
function AcceptOfferDialog({ open, onOpenChange, application, user, act, requireSignature }) {
  const [code, setCode] = useState('')
  const [sent, setSent] = useState(false)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [name, setName] = useState('')
  const [signature, setSignature] = useState(null)

  useEffect(() => {
    if (open) {
      setCode('')
      setSent(false)
      setError('')
      setName(application.applicantName || '')
      setSignature(null)
    }
  }, [open, application.applicantName])

  const sendCode = async () => {
    setError('')
    const response = await fetch('/api/otp/request', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ email: application.applicantEmail, purpose: 'offer', agentName: user.name }) })
    const body = await response.json().catch(() => ({}))
    if (!response.ok) setError(body.message || 'The code could not be sent.')
    else setSent(true)
  }

  const submit = async (event) => {
    event.preventDefault()
    setBusy(true)
    setError('')
    try {
      await act('record_acceptance', requireSignature ? { code, signature: { name: name.trim(), ...signature } } : { code }, requireSignature ? 'Offer signed and accepted' : 'Offer accepted')
      onOpenChange(false)
    } catch (submitError) {
      setError(submitError.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{requireSignature ? 'The customer signs and accepts' : 'Record the customer’s acceptance'}</DialogTitle>
          <DialogDescription>
            {money(application.approvedAmount ?? application.amount)} over {application.approvedTenure ?? application.tenure} months, {money(application.monthlyInstalment)} {perPeriod(application.terms?.frequency)}, {money(application.totalRepayable)} in total.{application.terms?.summary ? ` Paid out after charges: ${money(application.terms.summary.netDisbursed)}.` : ''}
            {requireSignature
              ? ' Go through the offer letter with the customer (Documents tab). They sign below on this device, then read back the code we email them.'
              : ' We email the customer a code; when they read it to you, enter it here.'}
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-4">
          {requireSignature ? (
            <div className="space-y-3 rounded-lg border p-3">
              <label htmlFor="accept-signer" className="text-sm font-medium text-foreground">
                The customer’s full name
              </label>
              <Input id="accept-signer" value={name} maxLength={100} onChange={(event) => setName(event.target.value)} />
              <SignaturePad name={name} onChange={setSignature} />
            </div>
          ) : null}
          <Button type="button" variant="outline" size="sm" onClick={sendCode}>
            {sent ? 'Send another code' : `Email the code to ${application.applicantEmail}`}
          </Button>
          <Input
            aria-label="Customer’s code"
            inputMode="numeric"
            maxLength={6}
            placeholder="6-digit code"
            value={code}
            onChange={(event) => setCode(event.target.value.replace(/\D/g, '').slice(0, 6))}
            className="w-44 text-center font-semibold tracking-[0.3em]"
          />
          <FormError message={error} />
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button type="submit" disabled={code.length < 6 || busy || (requireSignature && (!signature || name.trim().length < 3))}>
              {busy ? <Loader2 className="animate-spin" /> : null}
              {requireSignature ? 'Sign and accept' : 'Record acceptance'}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

/**
 * "Done": the case has moved to a stage this person doesn't work, so there's nothing left for
 * them to do on it. Back to the list, or stay and read it.
 */
export function HandoffDialog({ handoff, onStay, onLeave }) {
  const who = (handoff?.roles || []).map((role) => roleLabel(role)).join(' or ')
  return (
    <Dialog open={Boolean(handoff)} onOpenChange={(open) => (open ? null : onStay())}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <CheckCircle2 className="size-5 text-success" aria-hidden="true" />
            {handoff?.closed ? `Done: ${handoff.stage}` : `Moved to ${handoff?.stage}`}
          </DialogTitle>
          <DialogDescription>
            {handoff?.closed
              ? 'The case is closed. You can still view it, read only.'
              : `${who ? `${who} takes it from here.` : 'It’s with the next stage now.'} There’s nothing more for you to do on it; you can still view it, read only.`}
          </DialogDescription>
        </DialogHeader>
        <DialogFooter>
          <Button variant="outline" onClick={onStay}>
            Keep viewing
          </Button>
          <Button onClick={onLeave}>Back to applications</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

/** The recommend dialog's choices: both verdicts for a recommendation, or the decision actions a person may take. */
const recommendVerdicts = (dialog) => {
  if (dialog?.type !== 'recommend') return []
  const approve = { value: 'approve', label: 'Approve', tone: 'primary' }
  const decline = { value: 'decline', label: 'Decline', tone: 'destructive' }
  if (!dialog?.group?.single) return [approve, decline]
  // A held approval stays in view, greyed with its reason (the dialog's blocked), rather than vanishing.
  const has = (kind) => dialog.group.actions.some((action) => action.kind === kind && (!action.blocked || kind === 'approve'))
  return [...(has('approve') ? [approve] : []), ...(has('reject') ? [decline] : [])]
}

/** The decide dialog's choices: the approve, decline and send-back actions this person may take, labelled as the workflow names them. */
const decideVerdicts = (dialog) =>
  (dialog?.type === 'decide' ? dialog.group?.actions || [] : [])
    // A held approval stays in view, greyed with its reason; other held actions are left out.
    .filter((action) => !action.blocked || action.kind === 'approve')
    .map((action) => ({
      value: { approve: 'approve', reject: 'decline', return: 'return' }[action.kind],
      label: action.kind === 'return' ? action.label : { approve: 'Approve', reject: 'Decline' }[action.kind],
      tone: { approve: 'primary', reject: 'destructive' }[action.kind],
      actionId: action.id,
    }))

export function CaseDialogs({ dialog, onClose, application, product, collateralCatalog, lastRecommendation, assignees, user, act, post, requireSignature, verification }) {
  const open = (type) => dialog?.type === type
  const common = (type) => ({ open: open(type), onOpenChange: (value) => !value && onClose() })

  // Verification is done where it's needed: in the dialog of the action that waits for it.
  // The checks an action needs are the server's: the state's own, plus the action's (for a
  // recommendation, only when it is to approve).
  const { workflow } = verification
  const actionChecks = (action) => workflow?.actions.find((entry) => entry.id === action?.id)?.checks || []
  const neededFor = (action, verdict) => [...new Set([...(workflow?.state.requiredChecks || []), ...(action?.kind === 'recommend' && verdict !== 'approve' ? [] : actionChecks(action))])]
  const outstanding = (keys) => {
    const missing = keys.filter((key) => !application.checks?.[key]?.done)
    const label = (key) => checklistOf({ checklist: workflow?.checklist }).find((check) => check.key === key)?.label.toLowerCase() || key
    return missing.length ? `Complete these checks first: ${missing.map(label).join(', ')}.` : null
  }
  const checklist = (required, only) => (
    <VerificationChecklist application={application} checklist={workflow?.checklist} required={required} only={only} editable={verification.editable} onToggle={verification.onToggle} showZra={!only} />
  )
  // The action a recommend or decide dialog would take for the verdict picked.
  const chosenAction = (values) => {
    if (dialog?.type === 'decide') return dialog.group?.actions.find((action) => action.id === decideVerdicts(dialog).find((option) => option.value === values.verdict)?.actionId)
    if (!dialog?.group?.single) return dialog?.action
    return dialog.group.actions.find((action) => (values.verdict === 'decline' ? action.kind === 'reject' : action.kind === 'approve'))
  }
  // Recommending or deciding asks only what can't be skipped: the checks still unticked, if any.
  const checksStillOpen = (values) => {
    const needed = neededFor(chosenAction(values), values.verdict)
    return needed.some((key) => !application.checks?.[key]?.done) ? checklist(needed, needed) : null
  }
  // Just why, then a button per outcome: the terms are the ones asked for (a recommendation) or recommended (a decision).
  const VERDICT_REASON = { name: 'rationale', label: 'Why', type: 'textarea', hint: 'Staff only. The applicant never sees this.' }
  // The outcome buttons, approving last (the filled one, on the right).
  const outcomeButtons = (options) => ({ name: 'verdict', options: [...options].sort((a, b) => (a.tone === 'primary') - (b.tone === 'primary')) })
  // The checks approving still needs, whichever button is then pressed.
  const approvalChecks = () => checksStillOpen({ verdict: 'approve' })
  // The terms the appraiser structured, read-only: the decision takes them as they are.
  const termsBlock = () => {
    const terms = application.terms
    if (!terms?.summary) return null
    const { summary } = terms
    const calculation = (CALCULATIONS[terms.calculation] || terms.calculation || '').toLowerCase()
    const frequency = (FREQUENCIES[terms.frequency]?.label || terms.frequency || '').toLowerCase()
    return (
      <div className="rounded-md border bg-muted/40 p-3 text-sm">
        <p className="font-medium">Terms from appraisal</p>
        <p>{money(terms.amount)} over {terms.tenure} months</p>
        <p>{terms.annualRate}% a year, {calculation}</p>
        <p>{money(summary.instalment)} {frequency} · {summary.periods} instalments</p>
        <p>Charges {money(summary.totalCharges)} · Paid out {money(summary.netDisbursed)}</p>
      </div>
    )
  }
  const decisionBefore = () => {
    const terms = termsBlock()
    const checks = approvalChecks()
    // Lending more than the assets cover is the approver's call: said, never held.
    const cover = lendingCover(application, collateralCatalog)
    if (!terms && !checks && !cover.short) return null
    return (
      <div className="space-y-4">
        {terms}
        {cover.short ? <CoverWarning cover={cover} /> : null}
        {checks}
      </div>
    )
  }
  const stageChecks = dialog?.stage ? [...new Set([...(dialog.stage.checks || []), ...actionChecks({ id: dialog.stage.moveActionId })])] : []
  return (
    <>
      <ActionDialog
        {...common('request_info')}
        title="Ask the applicant for something"
        description="They see this on their page and get an email. The case waits until they reply."
        fields={[
          {
            name: 'documents',
            label: 'Documents to send again (optional)',
            type: 'checkboxes',
            hint: 'Each one is checked by the AI when it arrives and replaces the earlier copy in the summary and the rules.',
            options: requestableSlots(product || application.loanType, application.data).map((entry) => ({ value: entry.slot, label: entry.label })),
          },
          { name: 'message', label: 'What do they need to send or explain?', type: 'textarea', rows: 4, hint: 'Optional when you pick documents above.' },
        ]}
        blocked={(values) => (values.documents?.length || (values.message || '').trim().length >= 3 ? null : 'Pick a document or say what you need.')}
        submitLabel="Send request"
        onSubmit={(values) => act('request_info', values, 'Request sent to the applicant')}
      />
      <ActionDialog
        {...common('complete_stage')}
        title={`Mark “${dialog?.stage?.label || ''}” as done`}
        description={dialog?.stage?.description || 'Recorded with your name and the time, on the case timeline.'}
        before={stageChecks.length ? () => checklist(stageChecks, stageChecks) : undefined}
        blocked={() => outstanding(stageChecks)}
        fields={[{ name: 'note', label: 'Note (optional)', type: 'textarea', rows: 3, optional: true, hint: 'For example: committee minutes reference, who you spoke to.' }]}
        submitLabel="Mark as done"
        onSubmit={(values) => act('transition', { actionId: dialog?.stage?.moveActionId, note: values.note }, `${dialog?.stage?.label} done`)}
      />
      <ActionDialog
        {...common('reopen_stage')}
        title={`Reopen “${dialog?.stage?.label || ''}”?`}
        description="It, and any later stage in the same part of the flow, will need doing again."
        fields={[{ name: 'reason', label: 'Why?', type: 'textarea', rows: 3 }]}
        submitLabel="Reopen"
        onSubmit={(values) => act('reopen_stage', { stage: dialog?.stage?.id, reason: values.reason }, 'Stage reopened')}
      />
      <ActionDialog
        {...common('recommend')}
        title={dialog?.group?.single ? 'Make the decision' : dialog?.group?.label && dialog.group.label !== 'Recommend' ? dialog.group.label : 'Recommend a decision'}
        description={dialog?.group?.single ? 'Your decision stands, within your approval limit.' : `A colleague reviews your recommendation and makes the final decision${dialog?.action?.toLabel ? ` (${dialog.action.toLabel})` : ''}.`}
        before={decisionBefore}
        blocked={(values) =>
          (values.verdict === 'approve' && chosenAction(values)?.blocked) ||
          (values.verdict === 'approve' && (dialog?.group?.single ? workflow?.state?.approvalHold : workflow?.state?.valuationHold))
            ? `${dialog?.group?.single ? 'Approval' : 'Recommending approval'} waits for ${dialog?.group?.single ? workflow.state.approvalHold : workflow.state.valuationHold}.`
            : outstanding(neededFor(chosenAction(values), values.verdict))
        }
        fields={[VERDICT_REASON]}
        outcomes={outcomeButtons(recommendVerdicts(dialog))}
        onSubmit={(values) => {
          const terms = { rationale: values.rationale }
          if (!dialog?.group?.single) return act('transition', { actionId: dialog?.action?.id, verdict: values.verdict, ...terms }, 'Recommendation recorded')
          const chosen = dialog.group.actions.find((action) => (values.verdict === 'decline' ? action.kind === 'reject' : action.kind === 'approve'))
          return act('transition', { actionId: chosen?.id, ...terms }, values.verdict === 'decline' ? 'Declined' : 'Approved')
        }}
      />
      <ActionDialog
        {...common('decide')}
        title="Make the decision"
        description={
          lastRecommendation
            ? `${lastRecommendation.officerName} recommended ${lastRecommendation.verdict === 'approve' ? `approving ${money(lastRecommendation.amount)} over ${lastRecommendation.tenure} months` : 'declining'}: “${lastRecommendation.rationale}”`
            : undefined
        }
        before={decisionBefore}
        blocked={(values) =>
          (values.verdict === 'approve' && chosenAction(values)?.blocked) ||
          (values.verdict === 'approve' && workflow?.state?.approvalHold ? `Approval waits for ${workflow.state.approvalHold}.` : outstanding(neededFor(chosenAction(values), values.verdict)))
        }
        fields={[VERDICT_REASON]}
        outcomes={outcomeButtons(decideVerdicts(dialog))}
        onSubmit={(values) =>
          act(
            'transition',
            {
              actionId: decideVerdicts(dialog).find((option) => option.value === values.verdict)?.actionId,
              rationale: values.rationale,
            },
            { approve: 'Approved', decline: 'Declined', return: 'Sent back for more work' }[values.verdict]
          )
        }
      />
      <ActionDialog
        {...common('assign')}
        title="Assign the case"
        description={
          assignees?.stage
            ? `Only people who can act on “${assignees.stage}” for ${money(application.amount)} are listed, with the open cases each already has.`
            : undefined
        }
        initial={{
          officerId: (assignees?.people || []).find((person) => person.id !== application.assignedOfficer)?.id || assignees?.people?.[0]?.id || '',
        }}
        fields={[
          {
            name: 'officerId',
            label: 'Assign to',
            type: 'select',
            options: (assignees?.people || []).map((person) => ({
              value: person.id,
              label: `${person.name} · ${person.roleLabel}, ${person.openCases} open${person.id === application.assignedOfficer ? ' (has it now)' : ''}`,
            })),
          },
        ]}
        submitLabel="Assign"
        onSubmit={(values) => act('assign', values, 'Case assigned')}
      />
      <ActionDialog
        {...common('disbursed')}
        title="Mark as paid out"
        description="Record the payout when the LMS doesn’t report it back."
        fields={[{ name: 'reference', label: 'Payout or LMS reference (optional)' }]}
        submitLabel="Mark as paid out"
        onSubmit={(values) => act('transition', { actionId: dialog?.action?.id, reference: values.reference }, 'Marked as paid out')}
      />
      <ActionDialog
        {...common('move')}
        title={dialog?.action?.label || ''}
        description={dialog?.action ? `The case moves to “${dialog.action.toLabel}”.` : undefined}
        fields={[{ name: 'note', label: dialog?.action?.requireNote ? 'Note' : 'Note (optional)', type: 'textarea', rows: 3, optional: !dialog?.action?.requireNote }]}
        submitLabel={dialog?.action?.label || 'Continue'}
        onSubmit={(values) => act('transition', { actionId: dialog?.action?.id, note: values.note }, `Moved to ${dialog?.action?.toLabel}`)}
      />
      <ActionDialog
        {...common('return')}
        title={dialog?.action?.label || 'Send back'}
        description={dialog?.action ? `The case goes back to “${dialog.action.toLabel}”. Steps done since then need doing again.` : undefined}
        fields={[{ name: 'rationale', label: 'Why?', type: 'textarea', rows: 3 }]}
        submitLabel={dialog?.action?.label || 'Send back'}
        onSubmit={(values) => act('transition', { actionId: dialog?.action?.id, rationale: values.rationale }, `Sent back to ${dialog?.action?.toLabel}`)}
      />
      <ActionDialog
        {...common('reject')}
        title={dialog?.action?.label || 'Reject'}
        description="The applicant is told it was not approved. They never see your reason."
        fields={[{ name: 'rationale', label: 'Why', type: 'textarea', hint: 'Staff only.' }]}
        submitLabel={dialog?.action?.label || 'Reject'}
        tone="destructive"
        onSubmit={(values) => act('transition', { actionId: dialog?.action?.id, rationale: values.rationale }, 'Declined')}
      />
      <ActionDialog
        {...common('cancel_request')}
        title="Cancel the request to the applicant?"
        description="The case carries on without their reply. They're told nothing more is needed for now."
        fields={[{ name: 'reason', label: 'Why (optional)', type: 'textarea', rows: 2, optional: true }]}
        submitLabel="Cancel the request"
        onSubmit={(values) => act('cancel_request', values, 'Request withdrawn')}
      />
      <ActionDialog
        {...common('withdraw')}
        title="Withdraw the application"
        description="Only at the customer’s request. They’re told it was withdrawn at their request."
        fields={[{ name: 'reason', label: 'What did the customer say?', type: 'textarea' }]}
        submitLabel="Withdraw"
        tone="destructive"
        onSubmit={(values) => act('withdraw', values, 'Withdrawn')}
      />
      <AcceptOfferDialog open={open('accept')} onOpenChange={(value) => !value && onClose()} application={application} user={user} act={act} requireSignature={requireSignature} />
      <ActionDialog
        {...common('reconcile')}
        title="Is it in the LMS?"
        description="The LMS didn’t confirm it received this application. Look it up there before doing anything else — sending again could create a duplicate loan."
        initial={{ found: 'yes' }}
        fields={[
          {
            name: 'found',
            label: 'What did you find?',
            type: 'choice',
            options: [
              { value: 'yes', label: 'It’s there', hint: 'Record its reference' },
              { value: 'no', label: 'It isn’t there', hint: 'Allow sending again' },
            ],
          },
          { name: 'reference', label: 'LMS loan reference', showIf: (values) => values.found === 'yes' },
        ]}
        submitLabel="Save"
        onSubmit={(values) => post('/lms/reconcile', { found: values.found === 'yes', reference: values.reference }, 'LMS status updated')}
      />
    </>
  )
}
