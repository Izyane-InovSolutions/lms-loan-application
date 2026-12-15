/* eslint-disable react/prop-types */
import React, { useMemo } from 'react'
import { useSearchParams } from 'react-router-dom'
import { Banknote, CheckCircle2, FileStack, Hourglass, Users } from 'lucide-react'

import { Select } from '@/shared/ui/select'
import { cn } from '@/shared/lib/utils'
import { DEFAULT_PERIOD, QUICK_PERIODS, isPeriod, pastMonths } from '@/domain/reportPeriods'
import { money } from '@/shared/ui/workspace'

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
