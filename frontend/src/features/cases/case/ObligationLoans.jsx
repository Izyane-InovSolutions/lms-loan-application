import React from 'react'
import { AlertTriangle } from 'lucide-react'

import { CATEGORIES, PAYMENT_STAGES, STANDINGS, TREATMENTS, VERIFICATION, dayLabel, exactMoney } from '@/domain/obligations'
import { Panel, dateTime } from '@/shared/ui/workspace'
import { Actions, Facts, FileLink, Standing } from './ObligationParts'
import {
  accountName,
  addLoanForm,
  assessAccountForm,
  closeLoanForm,
  figuresForm,
  kindLabel,
  kindsForPurpose,
  letterForm,
  loanIsOpen,
  loanTitle,
  quotationForm,
  releaseLoanForm,
  startPaymentForm,
  verifyLetterForm,
  verifyLoanForm,
  whyNotPayable,
} from './obligationActions'

const FIGURES = [
  ['settlement', 'To settle it'],
  ['balance', 'Balance'],
  ['repayment', 'Monthly repayment'],
]

/** The loans this application settles: each figure as stated, as recorded and as verified, side by side. */
export function LoansPanel({ view, rights, open, onAddOwn, newKey }) {
  const kinds = kindsForPurpose(view.purpose)
  if (!kinds.length) return null
  return (
    <Panel
      title="Loans to settle"
      description="Only verified figures are used for approval and payment."
      action={
        rights.change ? (
          <Actions
            className="shrink-0 justify-end"
            items={[
              kinds.includes('internal') && ['Add a loan with us', onAddOwn],
              kinds.includes('external') && ['Add a loan elsewhere', () => open(addLoanForm(view, 'external'))],
              kinds.includes('non_performing') && ['Add an account to settle', () => open(addLoanForm(view, 'non_performing'))],
            ]}
          />
        ) : null
      }
      bodyClassName="p-0"
    >
      {view.buyouts.length ? (
        <ul className="divide-y">
          {view.buyouts.map((loan) => (
            <li key={loan.id}>
              <Loan view={view} loan={loan} rights={rights} open={open} newKey={newKey} />
            </li>
          ))}
        </ul>
      ) : (
        <p className="p-5 text-sm text-muted-foreground">No loans yet. The case can’t be approved without one.</p>
      )}
    </Panel>
  )
}

function Loan({ view, loan, rights, open, newKey }) {
  const isOpen = loanIsOpen(view, loan)
  const verified = loan.verification.status === 'VERIFIED'
  const internal = loan.kind === 'internal'
  const blocked = whyNotPayable(view, loan)
  const canStart = rights.start && isOpen && !blocked
  return (
    <article className="space-y-4 p-5" aria-label={loanTitle(loan)}>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="break-words font-medium text-foreground">{loanTitle(loan)}</h3>
          <p className="text-xs text-muted-foreground">
            {kindLabel(loan)}
            {loan.contact?.name || loan.contact?.phone || loan.contact?.email ? `. Contact given: ${[loan.contact.name, loan.contact.phone, loan.contact.email].filter(Boolean).join(', ')}` : ''}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Standing state={VERIFICATION[loan.verification.status]} />
          <Standing state={PAYMENT_STAGES[loan.stage]} />
        </div>
      </div>

      {loan.warnings.map((warning) => (
        <p key={warning} className="flex items-start gap-2 text-sm text-foreground">
          <AlertTriangle className="mt-0.5 size-4 shrink-0 text-warning" aria-hidden="true" />
          {warning}
        </p>
      ))}

      <div className="overflow-x-auto">
        <table className="w-full min-w-[26rem] text-sm">
          <caption className="sr-only">Figures for {loanTitle(loan)}</caption>
          <thead>
            <tr className="border-b text-left text-xs text-muted-foreground">
              <th scope="col" className="py-2 pr-4 font-medium">
                Figure
              </th>
              <th scope="col" className="py-2 pr-4 text-right font-medium">
                {internal ? 'Our record' : 'Stated'}
              </th>
              {internal ? (
                <th scope="col" className="py-2 pr-4 text-right font-medium">
                  LMS
                </th>
              ) : null}
              <th scope="col" className="py-2 text-right font-medium">
                Verified
              </th>
            </tr>
          </thead>
          <tbody>
            {FIGURES.map(([key, label]) => (
              <tr key={key} className="border-b last:border-0">
                <th scope="row" className="py-2 pr-4 text-left font-normal text-muted-foreground">
                  {label}
                </th>
                <td className="py-2 pr-4 text-right tabular-nums text-foreground">{exactMoney(loan.stated[key])}</td>
                {internal ? <td className="py-2 pr-4 text-right tabular-nums text-foreground">{exactMoney(loan.recorded?.[key])}</td> : null}
                <td className="py-2 text-right font-medium tabular-nums text-foreground">{verified ? exactMoney(loan.verification[key]) : '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <Facts
        items={[
          internal && loan.recorded ? ['LMS figures from', `${loan.recorded.source === 'lms' ? 'The LMS itself' : `${loan.recorded.byName} (${loan.recorded.reference})`}, ${dateTime(loan.recorded.asAt)}`] : ['', null],
          ['Quotation', loan.quotation?.issuedOn ? `Dated ${dayLabel(loan.quotation.issuedOn)}, good until ${dayLabel(loan.quotation.expiresOn)}` : null],
          ['Verified until', verified ? dayLabel(loan.verification.until) : null],
          ['Checked by', loan.verification.byName ? `${loan.verification.byName}, ${dateTime(loan.verification.at)}` : null],
          ['Paid', Number(loan.paid) > 0 ? `${exactMoney(loan.paid)}${Number(loan.owing) > 0 ? `, ${exactMoney(loan.owing)} still owing` : ''}` : null],
          ['Closed', loan.closed ? `${loan.closed.byName}, ${dateTime(loan.closed.at)} (${loan.closed.reference})` : null],
        ]}
      />
      {loan.verification.comments ? <p className="text-sm text-muted-foreground">“{loan.verification.comments}”</p> : null}
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-sm">
        {loan.quotation ? (
          loan.quotation.documentId ? (
            <FileLink applicationId={view.applicationId} documentId={loan.quotation.documentId}>
              Settlement quotation
            </FileLink>
          ) : (
            <span className="text-muted-foreground">No settlement quotation on file</span>
          )
        ) : null}
      </div>

      <Actions
        about={loanTitle(loan)}
        items={[
          rights.verify && isOpen && (internal ? loan.recorded : loan.quotation?.documentId) && [verified ? 'Verify again' : 'Verify figures', () => open(verifyLoanForm(view, loan)), verified ? 'outline' : 'default'],
          rights.figures && isOpen && !internal && !verified && ['Upload quotation', () => open(quotationForm(view, loan))],
          rights.figures && isOpen && internal && ['Record LMS figures', () => open(figuresForm(view, loan))],
          canStart && ['Start payment', () => open(startPaymentForm(view, { loan, amount: loan.owing, idempotencyKey: newKey() })), 'default'],
          rights.pays && loan.status === 'active' && loan.stage === 'confirmed_full' && ['Close the old loan', () => open(closeLoanForm(view, loan)), 'default'],
          rights.change && ['Take off', () => open(releaseLoanForm(view, loan))],
        ]}
      />
      {rights.notHolder && isOpen ? <p className="text-xs text-muted-foreground">Whoever holds this case starts its payments. Somebody else then confirms them.</p> : null}
      {rights.start && isOpen && blocked ? <p className="text-xs text-muted-foreground">It can’t be paid yet. {blocked}</p> : null}
    </article>
  )
}

/** Accounts the credit report shows as unpaid, or the applicant says it will, and the letters that clear them. */
export function AccountsPanel({ view, rights, open, onCheckReport }) {
  if (!view.accounts.length && !rights.change) return null
  return (
    <Panel
      title="Reported accounts"
      description="Accounts that the credit report shows as unpaid or not up to date."
      action={rights.work ? <Actions className="shrink-0 justify-end" items={[['Check the stored report', onCheckReport]]} /> : null}
      bodyClassName="p-0"
    >
      {view.accounts.length ? (
        <ul className="divide-y">
          {view.accounts.map((account) => (
            <li key={account.id}>
              <Account view={view} account={account} rights={rights} open={open} />
            </li>
          ))}
        </ul>
      ) : (
        <p className="p-5 text-sm text-muted-foreground">None on this case.</p>
      )}
    </Panel>
  )
}

function Account({ view, account, rights, open }) {
  const letters = [...account.letters].reverse()
  const [latest] = letters
  const settled = view.buyouts.some((loan) => loan.accountId === account.id)
  const cleared = latest?.status === 'VERIFIED'
  return (
    <article className="space-y-4 p-5" aria-label={accountName(account)}>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="break-words font-medium text-foreground">{accountName(account)}</h3>
          <p className="text-xs text-muted-foreground">
            {account.source === 'declared' ? 'Declared on the application' : 'From the credit report'}
            {TREATMENTS[account.treatment] ? `. ${TREATMENTS[account.treatment]}.` : ''}
          </p>
        </div>
        <Standing state={STANDINGS[account.standing]} />
      </div>
      <Facts
        items={[
          ['Reported as', CATEGORIES[account.category] || account.classification],
          ['Bureau’s wording', account.classification && account.classification !== CATEGORIES[account.category] ? account.classification : null],
          ['Balance', account.balance === null ? null : account.currency && account.currency !== 'ZMW' ? `${account.currency} ${Number(account.balance).toLocaleString()}` : exactMoney(account.balance)],
          ['Classified on', account.classifiedOn ? dayLabel(account.classifiedOn) : null],
          ['Risk', account.assessment ? `${account.assessment.outcome === 'acceptable' ? 'Acceptable' : 'Unacceptable'}, ${account.assessment.byName}` : null],
        ]}
      />
      {account.assessment?.note ? <p className="text-sm text-muted-foreground">“{account.assessment.note}”</p> : null}
      {letters.length ? (
        <ul className="space-y-2 text-sm">
          {letters.map((letter, index) => (
            <li key={letter.id} className="rounded-lg border p-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <FileLink applicationId={view.applicationId} documentId={letter.documentId}>
                  Letter {letter.referenceNo}
                </FileLink>
                {index === 0 ? <Standing state={VERIFICATION[letter.status]} /> : <span className="text-xs text-muted-foreground">Replaced by a newer letter</span>}
              </div>
              <p className="mt-1 text-muted-foreground">
                {letter.issuer || 'Issuer not given'}, dated {dayLabel(letter.issuedOn)}, cleared {dayLabel(letter.clearedOn)}. Uploaded by {letter.uploadedByName || 'the applicant'}.
                {letter.verifiedByName ? ` Checked by ${letter.verifiedByName}, ${dateTime(letter.verifiedAt)}.` : ''}
                {letter.status === 'VERIFIED' && letter.expiresOn ? ` Good until ${dayLabel(letter.expiresOn)}.` : ''}
              </p>
              {letter.comments ? <p className="mt-1 text-muted-foreground">“{letter.comments}”</p> : null}
            </li>
          ))}
        </ul>
      ) : null}
      <Actions
        about={accountName(account)}
        items={[
          rights.verify && latest && [cleared ? 'Verify again' : 'Verify letter', () => open(verifyLetterForm(view, account, latest)), cleared ? 'outline' : 'default'],
          rights.work && !cleared && ['Add a letter', () => open(letterForm(view, account))],
          rights.work && ['Assess the risk', () => open(assessAccountForm(view, account))],
          rights.change && !settled && view.purpose === 'NON_PERFORMING_ACCOUNT_BUYOUT' && ['Settle it with this loan', () => open(addLoanForm(view, 'non_performing', account))],
        ]}
      />
    </article>
  )
}
