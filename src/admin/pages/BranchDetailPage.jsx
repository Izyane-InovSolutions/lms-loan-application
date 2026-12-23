/* eslint-disable react/prop-types */
import React, { useCallback, useEffect, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { ArrowLeft, Users } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { cn } from '@/lib/utils'
import { DEFAULT_PERIOD, periodDates, periodLabel as labelOf } from '@/config/reportPeriods'
import { api } from '../api'
import { EmptyState, ErrorState, Field, FormError, Initials, PageHeader, Panel, SkeletonRows, money, roleTone, useToast } from '../components'
import { Toggle } from './SettingsPage'
import { FigureTiles, PeriodPicker, usePeriod } from './BranchesPage'

/*
 * One branch (administrators only): its details, editable; its staff by role; its figures
 * for a period; and its open cases by stage. "none" is the cases no branch has claimed yet.
 */

const STATUS_NOTE = { invited: 'Invited', disabled: 'Switched off' }

export function BranchDetailPage() {
  const { id } = useParams()
  const [period, setPeriod] = usePeriod()
  const [state, setState] = useState({ status: 'loading' })

  const load = useCallback(() => {
    setState((prev) => (prev.status === 'ready' ? { ...prev, refreshing: true } : { status: 'loading' }))
    api(`/reports/branches/${encodeURIComponent(id)}?period=${period}`)
      .then((data) => setState({ status: 'ready', ...data }))
      .catch((error) => setState({ status: 'error', message: error.message }))
  }, [id, period])

  useEffect(() => {
    load()
  }, [load])

  const back = `/admin/branches${period === DEFAULT_PERIOD ? '' : `?period=${period}`}`
  const periodName = labelOf(period)
  const dates = periodDates(period)

  return (
    <div className="space-y-6">
      <Link to={back} className="inline-flex items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground">
        <ArrowLeft className="size-4" aria-hidden="true" />
        All branches
      </Link>
      {state.status === 'loading' ? (
        <SkeletonRows rows={5} />
      ) : state.status === 'error' ? (
        <div className="rounded-xl border bg-card">
          <ErrorState message={state.message} onRetry={load} />
        </div>
      ) : (
        <>
          <PageHeader
            title={state.branch.name}
            description={
              state.branch.id === 'none'
                ? 'Cases no branch has claimed yet: every branch sees them until its staff first act on one.'
                : [state.branch.town, state.branch.phone, state.branch.active ? '' : 'Retired'].filter(Boolean).join(' · ') || 'Branch'
            }
            actions={<PeriodPicker period={period} onChange={setPeriod} />}
          />
          <p className="-mb-2 text-sm text-muted-foreground">
            <span className="font-medium text-foreground">{periodName}</span>
            {dates ? ` · ${dates}` : ''} · Lusaka time{state.refreshing ? ' · refreshing…' : ''}
          </p>
          <FigureTiles figures={state.figures} label={`${state.branch.name}, ${periodName}`} />

          <div className="grid gap-6 lg:grid-cols-2">
            <OpenStages branchId={state.branch.id} stages={state.stages} />
            <Staff staff={state.staff} none={state.branch.id === 'none'} />
          </div>

          {state.branch.id === 'none' ? null : <BranchDetails branch={state.branch} onSaved={load} />}
        </>
      )}
    </div>
  )
}

function OpenStages({ branchId, stages }) {
  const total = stages.reduce((sum, stage) => sum + stage.count, 0)
  return (
    <Panel title="Open cases by stage" description={total ? `${total} being worked now.` : 'Nothing open right now.'}>
      {stages.length ? (
        <ul className="divide-y">
          {stages.map((stage) => (
            <li key={stage.status}>
              <Link
                to={`/admin/applications?branch=${encodeURIComponent(branchId)}&status=${encodeURIComponent(stage.status)}`}
                className="flex items-center justify-between gap-3 rounded px-1 py-2.5 text-sm hover:bg-muted/40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                <span className="min-w-0 truncate font-medium text-foreground">{stage.label}</span>
                <span className="flex shrink-0 items-center gap-3 tabular-nums">
                  <span className="text-muted-foreground">{money(stage.value)}</span>
                  <span className="w-8 text-right font-semibold text-foreground">{stage.count}</span>
                </span>
              </Link>
            </li>
          ))}
        </ul>
      ) : null}
    </Panel>
  )
}

function Staff({ staff, none }) {
  // Grouped by role, in the order the server sorted them (role, then name).
  const groups = staff.reduce((list, person) => {
    const last = list[list.length - 1]
    if (last?.label === person.roleLabel) last.people.push(person)
    else list.push({ label: person.roleLabel, people: [person] })
    return list
  }, [])
  return (
    <Panel
      title={none ? 'Staff with no branch' : 'Staff'}
      description={none ? 'They see every branch’s cases.' : 'Move people between branches in Team.'}
      action={
        <Button asChild variant="outline" size="sm">
          <Link to="/admin/users">Open Team</Link>
        </Button>
      }
    >
      {groups.length ? (
        <div className="space-y-4">
          {groups.map((group) => (
            <section key={group.label}>
              <h3 className="text-xs font-medium uppercase tracking-wide text-muted-foreground">
                {group.label} · {group.people.length}
              </h3>
              <ul className="mt-2 space-y-2">
                {group.people.map((person) => (
                  <li key={person.id} className={cn('flex items-center gap-3 text-sm', person.status === 'disabled' && 'text-muted-foreground')}>
                    <Initials name={person.name} className={roleTone(person.role).chip} />
                    <span className="min-w-0 flex-1">
                      <span className="block truncate font-medium text-foreground">{person.name}</span>
                      <span className="block truncate text-xs text-muted-foreground">{person.email}</span>
                    </span>
                    {STATUS_NOTE[person.status] ? <span className="shrink-0 rounded-full bg-muted px-2 py-0.5 text-xs text-muted-foreground">{STATUS_NOTE[person.status]}</span> : null}
                  </li>
                ))}
              </ul>
            </section>
          ))}
        </div>
      ) : (
        <EmptyState icon={Users} title="No staff here yet">
          Give people this branch in Team.
        </EmptyState>
      )}
    </Panel>
  )
}

/** Name, town, phone and open/retired, saved into the branch list without touching the others. */
function BranchDetails({ branch, onSaved }) {
  const notify = useToast()
  const [value, setValue] = useState(branch)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  useEffect(() => setValue(branch), [branch])
  const dirty = ['name', 'town', 'phone', 'active'].some((key) => value[key] !== branch[key])

  const save = async () => {
    setSaving(true)
    setError('')
    try {
      const { settings } = await api('/settings')
      const list = settings.branches?.list || []
      if (!list.some((entry) => entry.id === branch.id)) throw new Error('This branch has been removed. Go back to all branches.')
      const { id, name, town, phone, active } = value
      await api('/settings/branches', { method: 'PUT', body: { list: list.map((entry) => (entry.id === id ? { ...entry, name, town, phone, active } : entry)) } })
      notify('Branch saved')
      onSaved()
    } catch (saveError) {
      setError(saveError.message)
    } finally {
      setSaving(false)
    }
  }

  return (
    <Panel title="Branch details" description="Shown to customers choosing their nearest branch, and to staff.">
      <div className="grid gap-4 sm:grid-cols-3">
        <Field id="branch-name" label="Branch name">
          <Input autoCapitalize="words" id="branch-name" value={value.name} onChange={(event) => setValue({ ...value, name: event.target.value })} />
        </Field>
        <Field id="branch-town" label="Town">
          <Input autoCapitalize="words" id="branch-town" value={value.town} onChange={(event) => setValue({ ...value, town: event.target.value })} />
        </Field>
        <Field id="branch-phone" label="Phone">
          <Input id="branch-phone" type="tel" value={value.phone} onChange={(event) => setValue({ ...value, phone: event.target.value })} />
        </Field>
      </div>
      <div className="mt-4 flex flex-wrap items-center justify-between gap-3">
        <Toggle
          id="branch-active"
          label="Open"
          description={value.active ? '' : 'Retired: not offered on the form or in Team. Its cases and staff stay.'}
          checked={value.active}
          onChange={(active) => setValue({ ...value, active })}
        />
        <div className="flex items-center gap-2">
          {dirty ? (
            <Button variant="ghost" onClick={() => setValue(branch)} disabled={saving}>
              Discard
            </Button>
          ) : null}
          <Button onClick={save} disabled={!dirty || saving || !value.name.trim()}>
            {saving ? 'Saving…' : 'Save'}
          </Button>
        </div>
      </div>
      <FormError message={error} />
    </Panel>
  )
}
