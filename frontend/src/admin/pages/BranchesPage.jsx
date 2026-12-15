/* eslint-disable react/prop-types */
import React, { useCallback, useEffect, useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { Banknote, CheckCircle2, FileStack, Hourglass, MapPin, Users } from 'lucide-react'

import { Select } from '@/shared/ui/select'
import { cn } from '@/shared/lib/utils'
import { DEFAULT_PERIOD, QUICK_PERIODS, isPeriod, pastMonths, periodDates, periodLabel as labelOf } from '@/config/reportPeriods'
import { api } from '@/shared/api/client'
import { EmptyState, ErrorState, PageHeader, SkeletonRows, money, useToast } from '../../shared/ui/workspace'
import { BranchesTab } from './BranchesTab'

/*
 * Branches (administrators only): each branch's figures for a period on the Lusaka
 * calendar, counting every case at the branch whoever brought it in, each figure when it
 * happened (api/_handlers/reports.js); and the list of branches to add, edit or retire.
 */

export const percent = (value) => (value === null || value === undefined ? '—' : `${Math.round(value * 100)}%`)

/** The period from the URL (?period=), and a setter that keeps the default out of it. */
export function usePeriod() {
  const [params, setParams] = useSearchParams()
  const period = isPeriod(params.get('period')) ? params.get('period') : DEFAULT_PERIOD
  const setPeriod = (value) => {
    const next = new URLSearchParams(params)
    if (value === DEFAULT_PERIOD) next.delete('period')
    else next.set('period', value)
    setParams(next, { replace: true })
  }
  return [period, setPeriod]
}

/** The same period picker as Agents: quick periods, or a past month. */
export function PeriodPicker({ period, onChange }) {
  const months = useMemo(() => pastMonths(24), [])
  const pickedMonth = period.startsWith('month:') ? period : ''
  return (
    <div className="flex w-full min-w-0 flex-wrap items-center gap-2 sm:w-auto">
      <div role="radiogroup" aria-label="Period" className="inline-flex min-w-0 max-w-full overflow-x-auto rounded-lg border bg-card p-0.5">
        {QUICK_PERIODS.map(([key, label]) => (
          <button
            key={key}
            type="button"
            role="radio"
            aria-checked={period === key}
            onClick={() => onChange(key)}
            className={cn(
              'whitespace-nowrap rounded-md px-3 py-1.5 text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring',
              period === key ? 'bg-primary text-primary-foreground shadow-sm' : 'text-muted-foreground hover:text-foreground'
            )}
          >
            {label}
          </button>
        ))}
      </div>
      <div className="w-40">
        <Select aria-label="A past month" value={pickedMonth} onChange={(event) => event.target.value && onChange(event.target.value)} className={cn('h-10 text-sm', pickedMonth && 'border-primary ring-1 ring-primary')}>
          <option value="">Pick a month…</option>
          {months.map(([key, label]) => (
            <option key={key} value={key}>
              {label}
            </option>
          ))}
        </Select>
      </div>
    </div>
  )
}

/** Figures at a glance: brought in, open, approved, paid out (and staff, when given). */
export function FigureTiles({ figures, label, staff }) {
  const tiles = [
    { icon: FileStack, label: 'Brought in', value: figures.submitted, detail: `${money(figures.requested)} requested` },
    { icon: Hourglass, label: 'Open now', value: figures.open, detail: `${money(figures.openValue)} being worked` },
    { icon: CheckCircle2, label: 'Approved', value: figures.approved, detail: `${figures.declined} declined · ${percent(figures.approvalRate)} approval rate` },
    { icon: Banknote, label: 'Paid out', value: figures.disbursed, detail: money(figures.disbursedValue) },
    ...(staff === undefined ? [] : [{ icon: Users, label: 'Staff', value: staff, detail: 'Invited or active' }]),
  ]
  return (
    <section aria-label={label} className={cn('grid grid-cols-2 gap-3', staff === undefined ? 'md:grid-cols-4' : 'md:grid-cols-5')}>
      {tiles.map(({ icon: Icon, label: name, value, detail }) => (
        <div key={name} className="rounded-xl border bg-card px-3 py-3 shadow-sm">
          <p className="flex items-center gap-2 text-xs font-medium text-muted-foreground">
            <Icon className="size-3.5" aria-hidden="true" />
            {name}
          </p>
          <p className="mt-1 text-2xl font-semibold tabular-nums tracking-tight text-foreground">{value}</p>
          <p className="mt-0.5 truncate text-xs text-muted-foreground">{detail}</p>
        </div>
      ))}
    </section>
  )
}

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
