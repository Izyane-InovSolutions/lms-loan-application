/* eslint-disable react/prop-types */
import React, { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { MapPin } from 'lucide-react'

import { cn } from '@/shared/lib/utils'
import { DEFAULT_PERIOD, periodDates, periodLabel as labelOf } from '@/domain/reportPeriods'
import { api } from '@/shared/api/client'
import { EmptyState, ErrorState, PageHeader, SkeletonRows, money, useToast } from '@/shared/ui/workspace'
import { BranchesTab } from '../BranchesTab'
import { FigureTiles, PeriodPicker, percent, usePeriod } from '../components/periods'

/*
 * Branches (administrators only): each branch's figures for a period on the Lusaka
 * calendar, counting every case at the branch whoever brought it in, each figure when it
 * happened (api/_handlers/reports.js); and the list of branches to add, edit or retire.
 */

const Num = ({ value, muted }) => <td className={cn('whitespace-nowrap px-3 py-3 text-right tabular-nums', muted && 'text-muted-foreground')}>{value}</td>

const HEADERS = [
  ['Branch', 'left'],
  ['Staff', 'right', 'Invited or active staff on the branch'],
  ['Brought in', 'right', 'Applications submitted in the period'],
  ['Approved', 'right', 'Decided in the period'],
  ['Declined', 'right', 'Decided in the period'],
  ['Approval rate', 'right', 'Approved out of those decided'],
  ['Paid out', 'right', 'Paid out in the period'],
  ['Open now', 'right', 'Being worked right now, whenever submitted'],
]

export function BranchesPage() {
  const notify = useToast()
  const [period, setPeriod] = usePeriod()
  const [state, setState] = useState({ status: 'loading' })
  const [settings, setSettings] = useState(null)

  const load = useCallback(() => {
    setState((prev) => (prev.status === 'ready' ? { ...prev, refreshing: true } : { status: 'loading' }))
    api(`/reports/branches?period=${period}`)
      .then((data) => setState({ status: 'ready', ...data }))
      .catch((error) => setState({ status: 'error', message: error.message }))
  }, [period])
  const loadSettings = useCallback(() => {
    api('/settings')
      .then((data) => setSettings(data.settings))
      .catch(() => setSettings(null))
  }, [])

  useEffect(() => {
    load()
  }, [load])
  useEffect(() => {
    loadSettings()
  }, [loadSettings])

  const periodName = labelOf(period)
  const dates = periodDates(period)
  const query = period === DEFAULT_PERIOD ? '' : `?period=${period}`

  return (
    <div className="space-y-6">
      <PageHeader title="Branches" description="How each branch is doing, who works there, and the branches themselves. Every case at a branch counts, whoever brought it in." actions={<PeriodPicker period={period} onChange={setPeriod} />} />

      {state.status === 'loading' ? (
        <SkeletonRows rows={5} />
      ) : state.status === 'error' ? (
        <div className="rounded-xl border bg-card">
          <ErrorState message={state.message} onRetry={load} />
        </div>
      ) : !state.branches.length ? (
        <div className="rounded-xl border bg-card">
          <EmptyState icon={MapPin} title="No branches yet">
            Add your branches below to route applications and limit what branch staff see.
          </EmptyState>
        </div>
      ) : (
        <>
          <p className="-mb-2 text-sm text-muted-foreground">
            <span className="font-medium text-foreground">{periodName}</span>
            {dates ? ` · ${dates}` : ''} · Lusaka time{state.refreshing ? ' · refreshing…' : ''}
          </p>
          <FigureTiles figures={state.totals} label={`All branches, ${periodName}`} staff={state.totals.staff} />
          <div className="overflow-x-auto rounded-xl border bg-card shadow-sm">
            <table className="w-full min-w-[760px] text-sm">
              <thead>
                <tr className="border-b bg-muted/40 text-xs text-muted-foreground">
                  {HEADERS.map(([label, align, hint]) => (
                    <th key={label} scope="col" title={hint} className={cn('whitespace-nowrap px-3 py-3 font-medium', align === 'left' ? 'text-left' : 'text-right')}>
                      {label}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {state.branches.map((branch) => (
                  <tr key={branch.id} className={cn('border-b last:border-b-0 hover:bg-muted/30', !branch.active && 'text-muted-foreground')}>
                    <td className="px-3 py-3">
                      <Link to={`/admin/branches/${branch.id}${query}`} className="block min-w-0 rounded focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
                        <span className="block truncate font-medium text-foreground hover:underline">{branch.name}</span>
                        <span className="block truncate text-xs text-muted-foreground">
                          {branch.id === 'none' ? 'Not yet claimed by a branch' : [branch.town, branch.active ? '' : 'Retired'].filter(Boolean).join(' · ') || ' '}
                        </span>
                      </Link>
                    </td>
                    <Num value={branch.id === 'none' ? '—' : branch.staff} muted={!branch.staff} />
                    <Num value={branch.submitted} muted={!branch.submitted} />
                    <Num value={branch.approved} muted={!branch.approved} />
                    <Num value={branch.declined} muted={!branch.declined} />
                    <Num value={percent(branch.approvalRate)} muted={branch.approvalRate === null} />
                    <td className="whitespace-nowrap px-3 py-3 text-right tabular-nums">
                      {branch.disbursed ? (
                        <>
                          <span className="font-medium text-foreground">{money(branch.disbursedValue)}</span>
                          <span className="block text-xs text-muted-foreground">
                            {branch.disbursed} {branch.disbursed === 1 ? 'loan' : 'loans'}
                          </span>
                        </>
                      ) : (
                        <span className="text-muted-foreground">—</span>
                      )}
                    </td>
                    <td className="whitespace-nowrap px-3 py-3 text-right tabular-nums">
                      {branch.open ? (
                        <>
                          <span className="font-medium text-foreground">{branch.open}</span>
                          <span className="block text-xs text-muted-foreground">{money(branch.openValue)}</span>
                        </>
                      ) : (
                        <span className="text-muted-foreground">0</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="text-xs text-muted-foreground">
            Each figure counts when it happened, on the Lusaka calendar: brought in when submitted, approved or declined when decided, paid out when paid out. Staff and open now are as of now. Select a branch for its staff and open cases.
          </p>
        </>
      )}

      {settings ? (
        <BranchesTab
          settings={settings}
          notify={notify}
          onSaved={() => {
            loadSettings()
            load()
          }}
        />
      ) : null}
    </div>
  )
}
