import React, { useCallback, useEffect, useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { ArrowDownToLine, FileStack, Loader2 } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Select } from '@/components/ui/select'
import { cn } from '@/lib/utils'
import { statusLabel } from '@/config/applications'
import { POLICY_PURPOSES } from '@/config/loanPolicy'
import { QUICK_PERIODS, isPeriod, pastMonths, periodDates, periodLabel } from '@/config/reportPeriods'
import { exactMoney } from '@/config/obligations'
import { api, toQuery } from '../api'
import { EmptyState, ErrorState, PageHeader, Panel, SkeletonRows, StatusBadge, dateTime, downloadCsv, useToast } from '../components'

const PAGE_SIZE = 50
const STATUSES = ['submitted', 'in_review', 'info_requested', 'pending_approval', 'approved', 'accepted', 'disbursed', 'declined', 'withdrawn', 'expired']
// The report's own lists, by what somebody would come here to do.
const GROUPS = [
  { title: 'To do', keys: ['pendingVerification', 'expiredQuotations', 'rejectedLetters', 'awaitingReapproval', 'outstandingConditions', 'pendingBookings', 'reconciliationExceptions'] },
  { title: 'Payments', keys: ['outstandingSettlements', 'overdueSettlements', 'partialSettlements', 'failedSettlements', 'reversedSettlements'] },
  { title: 'Cases', keys: ['internalBuyouts', 'externalBuyouts', 'consolidations', 'buyoutsWithTopUp', 'clearanceApplications', 'reportedAccounts', 'verified', 'completedBuyouts'] },
]

/**
 * Settlements: the loans this workspace settles for its applicants, the accounts they have to
 * clear, and the payments that need somebody. Counts cover applications submitted in the period
 * that this person may see (backend/reports/obligations.py).
 */
export function SettlementsPage() {
  const notify = useToast()
  const [params, setParams] = useSearchParams()
  const filters = {
    period: isPeriod(params.get('period')) ? params.get('period') : 'all',
    list: params.get('list') || '',
    purpose: params.get('purpose') || '',
    status: params.get('status') || '',
    page: Math.max(1, Number.parseInt(params.get('page'), 10) || 1),
  }
  // The period is written out: `toQuery` leaves out "all", which here is a period of its own.
  const path = `/reports/obligations${toQuery({ list: filters.list, purpose: filters.purpose, status: filters.status, page: filters.page, pageSize: PAGE_SIZE })}&period=${filters.period}`
  const [state, setState] = useState({ status: 'loading' })
  const [exporting, setExporting] = useState(false)
  const months = useMemo(() => pastMonths(24), [])

  const load = useCallback(() => {
    let live = true
    setState((before) => (before.data ? { ...before, status: 'refreshing' } : { status: 'loading' }))
    api(path)
      .then((data) => live && setState({ status: 'ready', data }))
      .catch((error) => live && setState({ status: 'error', message: error.status === 404 ? 'This server doesn’t have this report.' : error.message }))
    return () => {
      live = false
    }
  }, [path])
  useEffect(() => load(), [load])

  const set = (changes) => {
    const next = new URLSearchParams(params)
    Object.entries({ page: '', ...changes }).forEach(([key, value]) => (value ? next.set(key, value) : next.delete(key)))
    setParams(next, { replace: true })
  }
  const { data } = state
  const chosen = data?.lists.find((entry) => entry.key === filters.list)
  const dates = periodDates(filters.period)

  /** The whole list as a file, read page by page: the screen shows only one. */
  const exportCsv = async () => {
    setExporting(true)
    try {
      const rows = []
      for (let page = 1; ; page += 1) {
        const part = await api(`${path.replace(/([?&])page=\d+/, `$1page=${page}`).replace(/pageSize=\d+/, 'pageSize=200')}`)
        rows.push(...part.cases)
        if (!part.cases.length || rows.length >= part.total) break
      }
      downloadCsv(`settlements-${filters.list}-${new Date().toISOString().slice(0, 10)}.csv`, [
        [`${chosen.label}: ${periodLabel(filters.period)}${dates ? ` (${dates}, Lusaka time)` : ''}`],
        ['Reference', 'Applicant', 'Purpose', 'Status', 'Asked for (ZMW)', 'Approved (ZMW)', 'To creditors (ZMW)', 'Paid to creditors (ZMW)', 'Submitted', 'Waiting for'],
        ...rows.map((row) => [row.reference, row.applicantName, row.purposeLabel, statusLabel(row.status), row.amount, row.approvedAmount ?? '', row.settles, row.paid, row.submittedAt, row.waitingFor.join('; ')]),
      ])
    } catch (error) {
      notify(error.message, { tone: 'error' })
    } finally {
      setExporting(false)
    }
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Settlements"
        description="Loans paid off by a new loan, accounts that need a clearance letter, and the payments to creditors."
        actions={
          <Button variant="outline" onClick={exportCsv} disabled={!data?.cases?.length || exporting}>
            {exporting ? <Loader2 className="animate-spin" /> : <ArrowDownToLine />}
            Export CSV
          </Button>
        }
      />

      <div className="grid gap-3 sm:grid-cols-3">
        <Filter id="settlements-period" label="Submitted" value={filters.period} onChange={(period) => set({ period: period === 'all' ? '' : period })}>
          {[...QUICK_PERIODS].sort(([one], [other]) => (other === 'all') - (one === 'all')).map(([key, label]) => (
            <option key={key} value={key}>
              {label}
            </option>
          ))}
          <optgroup label="A past month">
            {months.map(([key, label]) => (
              <option key={key} value={key}>
                {label}
              </option>
            ))}
          </optgroup>
        </Filter>
        <Filter id="settlements-purpose" label="Loan purpose" value={filters.purpose} onChange={(purpose) => set({ purpose })}>
          <option value="">Every purpose</option>
          {POLICY_PURPOSES.map(([key, label]) => (
            <option key={key} value={key}>
              {label}
            </option>
          ))}
        </Filter>
        <Filter id="settlements-status" label="Status" value={filters.status} onChange={(status) => set({ status })}>
          <option value="">Every status</option>
          {STATUSES.map((status) => (
            <option key={status} value={status}>
              {statusLabel(status)}
            </option>
          ))}
        </Filter>
      </div>

      {state.status === 'loading' ? (
        <SkeletonRows rows={6} />
      ) : state.status === 'error' ? (
        <div className="rounded-xl border bg-card">
          <ErrorState message={state.message} onRetry={load} />
        </div>
      ) : (
        <>
          <Totals totals={data.totals} />
          <div className="grid items-start gap-4 lg:grid-cols-3">
            {GROUPS.map((group) => (
              <ListGroup key={group.title} title={group.title} entries={group.keys.map((key) => data.lists.find((entry) => entry.key === key)).filter(Boolean)} chosen={filters.list} onChoose={(list) => set({ list: list === filters.list ? '' : list })} />
            ))}
          </div>
          {chosen && data.cases ? <Cases label={chosen.label} data={data} refreshing={state.status === 'refreshing'} onPage={(page) => set({ page: page > 1 ? String(page) : '' })} /> : <Breakdown rows={data.breakdown} />}
        </>
      )}
    </div>
  )
}

function Filter({ id, label, value, onChange, children }) {
  return (
    <div className="space-y-1.5">
      <label htmlFor={id} className="text-sm font-medium text-foreground">
        {label}
      </label>
      <Select id={id} value={value} onChange={(event) => onChange(event.target.value)} className="h-10 text-sm">
        {children}
      </Select>
    </div>
  )
}

/** What approved loans that settle others add up to. */
function Totals({ totals }) {
  const tiles = [
    ['Approved', totals.approved, `${totals.cases} ${Number(totals.cases) === 1 ? 'loan' : 'loans'} that settle others`],
    ['To creditors', totals.settlements, 'What those loans have to settle'],
    ['Confirmed as paid', totals.creditorsPaid, 'To creditors'],
    ['Still owed', totals.creditorsOwed, 'To creditors'],
    ['Top-ups paid', totals.topUpsPaid, 'To applicants'],
  ]
  return (
    <section aria-label="Totals for approved loans" className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-5">
      {tiles.map(([label, value, detail]) => (
        <div key={label} className="rounded-xl border bg-card px-4 py-3">
          <p className="text-xs font-medium text-muted-foreground">{label}</p>
          <p className="mt-1 text-xl font-semibold tabular-nums tracking-tight text-foreground">{exactMoney(value)}</p>
          <p className="mt-0.5 text-xs text-muted-foreground">{detail}</p>
        </div>
      ))}
    </section>
  )
}

function ListGroup({ title, entries, chosen, onChoose }) {
  return (
    <Panel title={title} bodyClassName="p-2">
      <ul>
        {entries.map((entry) => (
          <li key={entry.key}>
            <button
              type="button"
              aria-pressed={chosen === entry.key}
              onClick={() => onChoose(entry.key)}
              className={cn(
                'flex w-full items-baseline justify-between gap-3 rounded-md px-3 py-2 text-left text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring',
                chosen === entry.key ? 'bg-primary/10 font-medium text-foreground' : 'text-foreground hover:bg-muted/60'
              )}
            >
              <span className={entry.count ? undefined : 'text-muted-foreground'}>{entry.label}</span>
              <span className={cn('tabular-nums', entry.count ? 'font-semibold' : 'text-muted-foreground')}>{entry.count}</span>
            </button>
          </li>
        ))}
      </ul>
    </Panel>
  )
}

const HEAD = 'whitespace-nowrap px-4 py-3 font-medium'
const CELL = 'px-4 py-3 align-top'

function Cases({ label, data, refreshing, onPage }) {
  const { cases, total, page, pageSize } = data
  const last = Math.max(1, Math.ceil(total / pageSize))
  const waits = cases.some((row) => row.waitingFor.length)
  return (
    <Panel title={label} description={`${total} ${total === 1 ? 'case' : 'cases'}${refreshing ? ', refreshing…' : ''}`} bodyClassName="p-0">
      {cases.length ? (
        <>
          <div className="overflow-x-auto">
            <table className="w-full min-w-[860px] text-sm">
              <thead>
                <tr className="border-b bg-muted/40 text-left text-xs text-muted-foreground">
                  <th scope="col" className={HEAD}>Application</th>
                  <th scope="col" className={HEAD}>Purpose</th>
                  <th scope="col" className={HEAD}>Status</th>
                  <th scope="col" className={cn(HEAD, 'text-right')}>Loan</th>
                  <th scope="col" className={cn(HEAD, 'text-right')}>To creditors</th>
                  <th scope="col" className={cn(HEAD, 'text-right')}>Paid to creditors</th>
                  {waits ? <th scope="col" className={HEAD}>Waiting for</th> : null}
                </tr>
              </thead>
              <tbody>
                {cases.map((row) => (
                  <tr key={row.id} className="border-b last:border-0 hover:bg-muted/30">
                    <td className={CELL}>
                      <Link to={`/admin/applications/${row.id}`} className="font-medium text-foreground hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
                        {row.reference}
                      </Link>
                      <span className="block text-xs text-muted-foreground">
                        {row.applicantName}, {dateTime(row.submittedAt)}
                      </span>
                    </td>
                    <td className={CELL}>{row.purposeLabel}</td>
                    <td className={CELL}>
                      <StatusBadge status={row.status} label={statusLabel(row.status)} />
                    </td>
                    <td className={cn(CELL, 'text-right tabular-nums')}>{exactMoney(row.approvedAmount ?? row.amount)}</td>
                    <td className={cn(CELL, 'text-right tabular-nums')}>{exactMoney(row.settles)}</td>
                    <td className={cn(CELL, 'text-right tabular-nums')}>{exactMoney(row.paid)}</td>
                    {waits ? <td className={cn(CELL, 'text-muted-foreground')}>{row.waitingFor.join('. ')}</td> : null}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {last > 1 ? (
            <nav aria-label="Pages" className="flex items-center justify-between gap-3 border-t px-4 py-3 text-sm">
              <span className="text-muted-foreground">
                Page {page} of {last}
              </span>
              <span className="flex gap-2">
                <Button size="sm" variant="outline" disabled={page <= 1} onClick={() => onPage(page - 1)}>
                  Previous
                </Button>
                <Button size="sm" variant="outline" disabled={page >= last} onClick={() => onPage(page + 1)}>
                  Next
                </Button>
              </span>
            </nav>
          ) : null}
        </>
      ) : (
        <EmptyState icon={FileStack} title="No cases here">
          Nothing matches with these filters.
        </EmptyState>
      )}
    </Panel>
  )
}

/** Each purpose by status, while no list is chosen. */
function Breakdown({ rows }) {
  if (!rows.length) {
    return (
      <div className="rounded-xl border bg-card">
        <EmptyState icon={FileStack} title="No such applications yet">
          They appear here once an applicant asks to settle a loan or sends a clearance letter.
        </EmptyState>
      </div>
    )
  }
  return (
    <Panel title="By purpose and status" description="Choose one of the lists above to see its cases." bodyClassName="p-0">
      <div className="overflow-x-auto">
        <table className="w-full min-w-[520px] text-sm">
          <thead>
            <tr className="border-b bg-muted/40 text-left text-xs text-muted-foreground">
              <th scope="col" className={HEAD}>Purpose</th>
              <th scope="col" className={HEAD}>Status</th>
              <th scope="col" className={cn(HEAD, 'text-right')}>Cases</th>
              <th scope="col" className={cn(HEAD, 'text-right')}>Asked for</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={`${row.purpose}-${row.status}`} className="border-b last:border-0">
                <td className={CELL}>{row.purposeLabel}</td>
                <td className={CELL}>{statusLabel(row.status)}</td>
                <td className={cn(CELL, 'text-right tabular-nums')}>{row.count}</td>
                <td className={cn(CELL, 'text-right tabular-nums')}>{exactMoney(row.amount)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Panel>
  )
}
