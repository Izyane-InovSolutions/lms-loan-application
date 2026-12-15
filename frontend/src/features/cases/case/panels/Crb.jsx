import React from 'react'
import { AlertTriangle, Loader2, ShieldAlert } from 'lucide-react'
import { Button } from '@/shared/ui/button'
import { CRB_NOT_APPLICABLE } from '@/domain/applicantRules'
import { Panel, money, timeAgo } from '@/shared/ui/workspace'

/** `pulling` and `error` come from the case page, which also pulls on its own when the case opens. */
export function CrbPanel({ reports, provider, hasConsent, applies = true, canRun, onRun, pulling = false, error = null }) {
  if (!provider && !reports.length) return null
  const latest = reports[0]
  return (
    <Panel
      title="Credit bureau"
      description={
        latest?.report?.sample
          ? 'Sample data, not a real bureau report'
          : latest?.report?.testIdentity
            ? `Bureau test identity ${latest.report.testIdentity.nrc}, not this applicant’s report`
            : undefined
      }
    >
      {latest ? (
        <div className="space-y-1 text-sm">
          {latest.report.identity?.mismatch ? (
            <p role="alert" className="mb-2 flex gap-2 rounded-md bg-destructive/10 p-2 text-destructive">
              <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
              The bureau returned NRC {latest.report.identity.reportedNrc}, not {latest.report.identity.requestedNrc}. Check this is the applicant before relying on it.
            </p>
          ) : null}
          <p className="text-2xl font-semibold tabular-nums text-foreground">{latest.score ?? '—'}</p>
          <p className="text-muted-foreground">{latest.report.band}</p>
          <p className="text-muted-foreground">{latest.report.summary}</p>
          {latest.report.reportData ? <CrbDetail report={latest.report} /> : null}
          <p className="text-xs text-muted-foreground">Pulled {timeAgo(latest.createdAt)}</p>
        </div>
      ) : pulling ? (
        <p className="flex items-center gap-2 text-sm text-muted-foreground">
          <Loader2 className="size-4 animate-spin" aria-hidden="true" />
          Pulling the credit report…
        </p>
      ) : (
        <p className="text-sm text-muted-foreground">{!applies ? CRB_NOT_APPLICABLE : hasConsent ? 'No report pulled yet.' : 'The applicant did not consent to a credit bureau check.'}</p>
      )}
      {error ? (
        <p role="alert" className="mt-2 text-sm text-destructive">
          {error}
        </p>
      ) : null}
      {canRun && provider && hasConsent && applies ? (
        <Button variant="outline" size="sm" className="mt-3" onClick={onRun} disabled={pulling}>
          {pulling ? <Loader2 className="animate-spin" /> : <ShieldAlert />}
          {pulling ? 'Pulling…' : latest ? 'Pull a fresh report' : 'Run credit check'}
        </Button>
      ) : null}
    </Panel>
  )
}

/** A real bureau report's figures and accounts. Only credit staff receive `reportData`. */
function CrbDetail({ report }) {
  // Nothing came back, so there are no figures to show — only what the bureau said.
  if (report.found === false) {
    return report.responseCode === null || report.responseCode === undefined ? null : (
      <p className="pt-2 text-xs text-muted-foreground">Bureau response code {report.responseCode}</p>
    )
  }
  const accounts = report.reportData.accountList.filter(Boolean)
  const figures = [
    ['Grade', report.grade],
    ['Probability of default', report.probabilityOfDefault === null || report.probabilityOfDefault === undefined ? null : `${report.probabilityOfDefault}%`],
    ['Monthly commitments', money(report.commitments)],
    ['Outstanding', money(report.outstanding)],
    ['Arrears on record', report.accountsInArrears ? `${money(report.arrearsOnRecord)}, worst ${report.worstArrearDays} days` : 'None'],
    ['Written off', report.writtenOff],
    ['Enquiries on record', report.recentEnquiries],
    ['Bounced cheques', report.bouncedCheques],
  ].filter(([, value]) => value !== null && value !== undefined)
  return (
    <div className="pt-2">
      <dl className="grid grid-cols-2 gap-x-4 gap-y-1 text-xs">
        {figures.map(([label, value]) => (
          <React.Fragment key={label}>
            <dt className="text-muted-foreground">{label}</dt>
            <dd className="text-right tabular-nums text-foreground">{value}</dd>
          </React.Fragment>
        ))}
      </dl>
      {report.reasonCodes?.length ? <p className="mt-2 text-xs text-muted-foreground">Reason codes: {report.reasonCodes.join(', ')}</p> : null}
      {accounts.length ? (
        <details className="mt-2 text-xs">
          <summary className="cursor-pointer text-muted-foreground">
            {accounts.length} account{accounts.length === 1 ? '' : 's'}
          </summary>
          <ul className="mt-1 space-y-1.5">
            {accounts.map((account, index) => (
              <li key={`${account.accountNo || 'account'}-${index}`} className="rounded-md border border-border p-2">
                <p className="text-foreground">
                  {account.accountType || 'Account'} · {account.accountStatus || 'status not given'}
                  {String(account.disputed).toLowerCase() === 'true' ? ' · disputed' : ''}
                </p>
                <p className="text-muted-foreground">
                  Balance {money(Number(account.balanceAmount ?? account.outstandingBalance) || 0)}
                  {Number(account.arrearAmount) > 0 ? `, ${money(Number(account.arrearAmount))} in arrears (${account.arrearDays || 0} days)` : ''}
                  {account.tradeSector ? `, ${account.tradeSector}` : ''}
                </p>
              </li>
            ))}
          </ul>
        </details>
      ) : null}
    </div>
  )
}
