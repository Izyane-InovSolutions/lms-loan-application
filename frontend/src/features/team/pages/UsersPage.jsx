import React, { useCallback, useEffect, useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { Loader2, Search, UserPlus, Users } from 'lucide-react'

import { Button } from '@/shared/ui/button'
import { Input } from '@/shared/ui/input'
import { Select } from '@/shared/ui/select'
import { branchLabel } from '@/domain/branches'
import { USER_STATUSES, hasPermission, roleLabel } from '@/domain/roles'
import { api, toQuery } from '@/shared/api/client'
import { useAuth } from '@/features/auth'
import { EmptyState, FormError, Initials, PageHeader, RoleBadge, StatusText, timeAgo } from '@/shared/ui/workspace'
import { EditDialog } from '../components/EditDialog.jsx'
import { InviteDialog } from '../components/InviteDialog.jsx'
import { staffRoleKeys } from '../components/fields.jsx'

export function UsersPage() {
  const { user: viewer } = useAuth()
  const canManage = hasPermission(viewer, 'users.manage')
  const [params, setParams] = useSearchParams()
  const [search, setSearch] = useState('')
  const [debouncedSearch, setDebouncedSearch] = useState('')
  const [result, setResult] = useState({ status: 'loading', users: [] })
  const [editing, setEditing] = useState(null)
  const [inviteOpen, setInviteOpen] = useState(params.get('invite') === '1' && canManage)
  const [managers, setManagers] = useState([])
  const [partners, setPartners] = useState([])
  const [branches, setBranches] = useState([])

  // The MoU partners, for linking a partner's staff member to theirs (src/domain/partners.js).
  useEffect(() => {
    if (!canManage) return
    api('/partners')
      .then((data) => setPartners(data.partners))
      .catch(() => setPartners([]))
  }, [canManage])

  // Every branch, retired ones too (their staff keep the name): Settings, else the public list of active ones.
  useEffect(() => {
    api('/settings')
      .then((data) => setBranches(data.settings?.branches?.list || []))
      .catch(() =>
        api('/products')
          .then((data) => setBranches(data.branches || []))
          .catch(() => setBranches([]))
      )
  }, [])

  const role = params.get('role') || 'all'
  const status = params.get('status') || 'all'

  const setFilter = (key, value) => {
    const next = new URLSearchParams(params)
    if (!value || value === 'all') next.delete(key)
    else next.set(key, value)
    next.delete('invite')
    setParams(next, { replace: true })
  }

  useEffect(() => {
    const timer = setTimeout(() => setDebouncedSearch(search.trim()), 250)
    return () => clearTimeout(timer)
  }, [search])

  const load = useCallback(async () => {
    setResult((prev) => ({ ...prev, status: prev.users.length ? 'refreshing' : 'loading' }))
    try {
      const { users } = await api(`/users${toQuery({ role, status, q: debouncedSearch })}`)
      setResult({ status: 'ready', users })
    } catch (error) {
      setResult({ status: 'error', users: [], message: error.message })
    }
  }, [role, status, debouncedSearch])

  useEffect(() => {
    load()
  }, [load])

  useEffect(() => {
    if (!canManage) return
    api('/users/managers')
      .then(({ managers: list }) => setManagers(list))
      .catch(() => setManagers([]))
  }, [canManage, result.users.length])

  const counts = useMemo(() => {
    const invited = result.users.filter((user) => user.status === 'invited').length
    return { total: result.users.length, invited }
  }, [result.users])

  const isFiltered = role !== 'all' || status !== 'all' || debouncedSearch

  return (
    <div className="space-y-6">
      <PageHeader
        title="Team"
        description={
          canManage
            ? 'Invite staff, set their role and, for agents, the relationship manager they report to.'
            : viewer.scope !== 'all'
              ? 'You and the agents who report to you.'
              : 'Everyone on the staff side of the workspace.'
        }
        actions={
          canManage ? (
            <Button onClick={() => setInviteOpen(true)}>
              <UserPlus />
              Invite someone
            </Button>
          ) : null
        }
      />

      <div className="flex flex-col gap-3 md:flex-row md:items-center">
        <div className="relative md:w-80">
          <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
          <Input
            type="search"
            placeholder="Search by name or email"
            aria-label="Search people"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            className="h-10 pl-9 text-sm"
          />
        </div>
        <div className="flex gap-3">
          <div className="w-48">
            <Select aria-label="Filter by role" value={role} onChange={(event) => setFilter('role', event.target.value)} className="h-10 text-sm">
              <option value="all">All staff roles</option>
              {staffRoleKeys().map((value) => (
                <option key={value} value={value}>
                  {roleLabel(value)}
                </option>
              ))}
              {canManage ? <option value="customer">Customers</option> : null}
            </Select>
          </div>
          <div className="w-40">
            <Select aria-label="Filter by status" value={status} onChange={(event) => setFilter('status', event.target.value)} className="h-10 text-sm">
              <option value="all">Any status</option>
              {Object.entries(USER_STATUSES).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </Select>
          </div>
        </div>
        <p className="text-sm text-muted-foreground md:ml-auto" aria-live="polite">
          {result.status === 'ready' || result.status === 'refreshing'
            ? `${counts.total} ${counts.total === 1 ? 'person' : 'people'}${counts.invited ? `, ${counts.invited} invited` : ''}`
            : null}
        </p>
      </div>

      <div className="overflow-hidden rounded-xl border bg-card">
        {result.status === 'loading' ? (
          <p className="flex items-center gap-2 p-6 text-sm text-muted-foreground">
            <Loader2 className="size-4 animate-spin" aria-hidden="true" />
            Loading people…
          </p>
        ) : result.status === 'error' ? (
          <div className="p-6">
            <FormError message={result.message} />
          </div>
        ) : result.users.length === 0 ? (
          <EmptyState
            icon={Users}
            title={isFiltered ? 'No one matches these filters' : 'No staff yet'}
            action={
              isFiltered ? (
                <Button variant="outline" size="sm" onClick={() => { setSearch(''); setParams({}, { replace: true }) }}>
                  Clear filters
                </Button>
              ) : canManage ? (
                <Button size="sm" onClick={() => setInviteOpen(true)}>
                  <UserPlus />
                  Invite someone
                </Button>
              ) : null
            }
          >
            {isFiltered ? 'Try a different name, role or status.' : 'Invite your first loan officer, relationship manager or agent.'}
          </EmptyState>
        ) : (
          <>
          {/* Phones get a stacked list; the table needs more width than they have. */}
          <ul className="divide-y md:hidden">
            {result.users.map((person) => (
              <li key={person.id} className="flex items-start gap-3 px-4 py-3.5">
                <Initials name={person.name} className="bg-secondary text-secondary-foreground" />
                <div className="min-w-0 flex-1 space-y-1.5">
                  <div>
                    <p className="truncate text-sm font-medium text-foreground">
                      {person.name}
                      {person.id === viewer.id ? <span className="ml-1.5 text-xs font-normal text-muted-foreground">(you)</span> : null}
                    </p>
                    <p className="truncate text-xs text-muted-foreground">{person.email}</p>
                  </div>
                  <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                    <RoleBadge role={person.role} />
                    <StatusText status={person.status} />
                    {person.managerName ? <span className="text-xs text-muted-foreground">Reports to {person.managerName}</span> : null}
                    {person.branchId ? <span className="text-xs text-muted-foreground">{branchLabel(branches, person.branchId)}</span> : null}
                  </div>
                </div>
                {canManage && person.role !== 'customer' ? (
                  <Button variant="ghost" size="sm" onClick={() => setEditing(person)}>
                    Edit
                  </Button>
                ) : null}
              </li>
            ))}
          </ul>
          <div className="hidden overflow-x-auto md:block">
            <table className="w-full min-w-[840px] text-sm">
              <caption className="sr-only">Staff accounts</caption>
              <thead>
                <tr className="border-b bg-muted/40 text-left text-xs font-medium text-muted-foreground">
                  <th scope="col" className="px-5 py-3 font-medium">Person</th>
                  <th scope="col" className="px-5 py-3 font-medium">Role</th>
                  <th scope="col" className="px-5 py-3 font-medium">Reports to</th>
                  <th scope="col" className="px-5 py-3 font-medium">Branch</th>
                  <th scope="col" className="px-5 py-3 font-medium">Status</th>
                  <th scope="col" className="px-5 py-3 font-medium">Last signed in</th>
                  {canManage ? <th scope="col" className="px-5 py-3"><span className="sr-only">Actions</span></th> : null}
                </tr>
              </thead>
              <tbody className="divide-y">
                {result.users.map((person) => (
                  <tr key={person.id} className="transition-colors hover:bg-muted/30">
                    <td className="px-5 py-3">
                      <div className="flex items-center gap-3">
                        <Initials name={person.name} className="bg-secondary text-secondary-foreground" />
                        <div className="min-w-0">
                          <p className="truncate font-medium text-foreground">
                            {person.name}
                            {person.id === viewer.id ? <span className="ml-1.5 text-xs font-normal text-muted-foreground">(you)</span> : null}
                            {person.isDemo ? <span className="ml-1.5 rounded bg-muted px-1.5 py-0.5 text-[11px] font-medium text-muted-foreground">Demo</span> : null}
                            {person.twoFactorEnabled ? <span className="ml-1.5 rounded bg-success/10 px-1.5 py-0.5 text-[11px] font-medium text-success" title="Uses two-step sign-in">2-step</span> : null}
                          </p>
                          <p className="truncate text-xs text-muted-foreground">{person.email}</p>
                        </div>
                      </div>
                    </td>
                    <td className="px-5 py-3"><RoleBadge role={person.role} /></td>
                    <td className="px-5 py-3 text-muted-foreground">{person.managerName || '—'}</td>
                    <td className="px-5 py-3 text-muted-foreground">{person.role === 'customer' ? '—' : branchLabel(branches, person.branchId)}</td>
                    <td className="px-5 py-3"><StatusText status={person.status} /></td>
                    <td className="px-5 py-3 text-muted-foreground">{person.status === 'invited' ? 'Not yet' : timeAgo(person.lastLoginAt)}</td>
                    {canManage ? (
                      <td className="px-5 py-3 text-right">
                        {person.role !== 'customer' ? (
                          <>
                            {hasPermission(viewer, 'audit.view') ? (
                              <Button variant="ghost" size="sm" asChild>
                                <Link to={`/admin/audit?actor=${person.id}`}>Activity</Link>
                              </Button>
                            ) : null}
                            <Button variant="ghost" size="sm" onClick={() => setEditing(person)}>
                              Edit
                            </Button>
                          </>
                        ) : null}
                      </td>
                    ) : null}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          </>
        )}
      </div>

      {canManage ? (
        <>
          <InviteDialog open={inviteOpen} onOpenChange={setInviteOpen} managers={managers} partners={partners} branches={branches} onInvited={load} />
          <EditDialog person={editing} viewer={viewer} managers={managers} partners={partners} branches={branches} onClose={() => setEditing(null)} onSaved={load} />
        </>
      ) : null}
    </div>
  )
}
