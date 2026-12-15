import React, { useCallback, useEffect, useMemo, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { ArrowDownToLine, ChevronLeft, ChevronRight, FilePen, FilePlus2, FileStack, Loader2, Search, X } from 'lucide-react'
import { MouBadge } from '@/shared/ui/MouBadge'

import { Button } from '@/shared/ui/button'
import { Input } from '@/shared/ui/input'
import { Select } from '@/shared/ui/select'
import { cn } from '@/shared/lib/utils'
import { APPLICATION_STATUSES, CHANNELS, LOAN_TYPE_LABELS, OPEN_STATUSES, channelLabel, statusLabel } from '@/domain/applications'
import { hasPermission, registeredRoles } from '@/domain/roles'
import { applyPath } from '@/domain/applicationSteps'
import { useProductCatalog } from '@/shared/hooks/useProducts'
import { setAssistedFlag } from '@/shared/lib/assisted'
import { api, toQuery } from '@/shared/api/client'
import { useAuth } from '@/admin/auth'
import { EmptyState, FormError, OutcomeMark, PageHeader, StatusBadge, daysSince, downloadCsv, money, timeAgo, useToast } from '@/shared/ui/workspace'
import { AssistedApplicationTypeDialog } from '../components/AssistedApplicationTypeDialog'
import { DraftDialog } from '../components/DraftDialog'
import { DRAFT_STAGE, endStages, retiredStages, stageLabel, workStages } from '../lib/stages'

const DESCRIPTIONS = {
  admin: 'Every application in the workspace.',
  loan_officer: 'Every application. Take new ones from Open, and find yours under Assigned to me.',
  sales_manager: 'Every application: follow the team’s pipeline, bring customers in and work cases.',
  rm: 'Applications from your customers and the agents who report to you.',
  dsa: 'Applications you referred or filled in for customers.',
  legal_officer: 'Every application. Open a secured one and use its Collateral tab to verify the collateral and its proof documents.',
}

// For roles an admin added, by what their scope lets them see.
const SCOPE_DESCRIPTIONS = {
  all: 'Every application in the workspace.',
  team: 'Applications you and the people who report to you brought in or were assigned.',
  own: 'Applications you brought in or were assigned.',
}

// Open cases older than this get an ageing badge.
const AGEING_DAYS = 3

/** A case's stage as the list shows it: its workflow state, and whether it waits on the applicant. */
const rowStage = (workflow, row) => {
  const stage = stageLabel(workflow, row) || statusLabel(row.status)
  return row.status === 'info_requested' ? `${stage} · waiting on applicant` : stage
}

const PAGE_SIZES = [10, 25, 50, 100]
const DEFAULT_PAGE_SIZE = 25

/** The page numbers to offer: the first, the last, and two either side of this one, with gaps as null. */
export const pageNumbers = (page, pages) => {
  const wanted = new Set([1, pages, page - 2, page - 1, page, page + 1, page + 2].filter((n) => n >= 1 && n <= pages))
  const sorted = [...wanted].sort((a, b) => a - b)
  return sorted.flatMap((n, index) => (index && n - sorted[index - 1] > 1 ? [null, n] : [n]))
}

/** Below the list: which rows these are, the pages to go to, and how many rows a page shows. */
function Pager({ page, pages, pageSize, total, onPage, onPageSize }) {
  const from = (page - 1) * pageSize + 1
  const to = Math.min(total, page * pageSize)
  return (
    <nav aria-label="Pages" className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-sm text-muted-foreground">
        <span>
          Showing <span className="font-medium tabular-nums text-foreground">{from.toLocaleString()}–{to.toLocaleString()}</span> of{' '}
          <span className="font-medium tabular-nums text-foreground">{total.toLocaleString()}</span>
        </span>
        <label className="flex items-center gap-2">
          Rows per page
          <select
            value={pageSize}
            onChange={(event) => onPageSize(Number(event.target.value))}
            className="h-8 rounded-md border border-input bg-background px-2 text-sm text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            {PAGE_SIZES.map((size) => (
              <option key={size} value={size}>
                {size}
              </option>
            ))}
          </select>
        </label>
      </div>
      {pages > 1 ? (
        <div className="flex flex-wrap items-center gap-1">
          <Button variant="outline" size="sm" disabled={page <= 1} onClick={() => onPage(page - 1)} aria-label="Previous page">
            <ChevronLeft />
            <span className="hidden sm:inline">Previous</span>
          </Button>
          {pageNumbers(page, pages).map((n, index) =>
            n === null ? (
              <span key={`gap-${index}`} className="px-1.5 text-sm text-muted-foreground" aria-hidden="true">
                …
              </span>
            ) : (
              <Button
                key={n}
                variant={n === page ? 'default' : 'outline'}
                size="sm"
                className="min-w-9 tabular-nums"
                aria-label={`Page ${n}`}
                aria-current={n === page ? 'page' : undefined}
                onClick={() => n !== page && onPage(n)}
              >
                {n}
              </Button>
            )
          )}
          <Button variant="outline" size="sm" disabled={page >= pages} onClick={() => onPage(page + 1)} aria-label="Next page">
            <span className="hidden sm:inline">Next</span>
            <ChevronRight />
          </Button>
        </div>
      ) : null}
    </nav>
  )
}

export function ApplicationsPage() {
  const { user, workflow } = useAuth()
  const navigate = useNavigate()
  const notify = useToast()
  const [params, setParams] = useSearchParams()
  const [search, setSearch] = useState(params.get('q') || '')
  const [result, setResult] = useState({ status: 'loading', applications: [], total: 0, statusCounts: {} })
  const [exporting, setExporting] = useState(false)
  const [chooseType, setChooseType] = useState(false)
  const [drafts, setDrafts] = useState({ status: 'idle', drafts: [], privateCount: 0 })
  const [openDraft, setOpenDraft] = useState(null)
  const showDrafts = hasPermission(user, 'drafts.view')
  // Staff with a branch only ever see their own; administrators and everyone else can narrow to one.
  const { branches } = useProductCatalog()
  const filtersByBranch = (user.role === 'admin' || !user.branchId) && branches.length > 0

  const filters = {
    // A workflow stage (a state id, or "draft"); else a status: open (the default), all, or one from a link.
    stage: params.get('stage') || '',
    status: params.get('status') || 'open',
    loanType: params.get('loanType') || 'all',
    product: params.get('product') || 'all',
    channel: params.get('channel') || 'all',
    assigned: params.get('assigned') || 'all',
    branch: params.get('branch') || 'all',
    sort: params.get('sort') || 'newest',
    q: params.get('q') || '',
    page: Number(params.get('page')) || 1,
    pageSize: PAGE_SIZES.includes(Number(params.get('pageSize'))) ? Number(params.get('pageSize')) : DEFAULT_PAGE_SIZE,
    // One agent's applications, from the Agents page.
    sourcedBy: params.get('sourcedBy') || '',
  }
  const isOfficer = hasPermission(user, 'cases.work')
  const canStart = hasPermission(user, 'applications.assist')
  // Team leads (RMs, by default) may fill in business loans too; agents do personal loans.
  const choosesLoanType = canStart && hasPermission(user, 'team.lead')
  // Every role that brings business in is a channel.
  const channels = useMemo(
    () => ({ self: CHANNELS.self, ...Object.fromEntries(registeredRoles().filter((role) => role.permissions.includes('applications.assist')).map((role) => [role.key, role.label])) }),
    []
  )

  const setFilter = useCallback(
    (key, value) => {
      const next = new URLSearchParams(params)
      if (!value || value === 'all' || (key === 'status' && value === 'open') || (key === 'pageSize' && Number(value) === DEFAULT_PAGE_SIZE)) next.delete(key)
      else next.set(key, value)
      if (key !== 'page') next.delete('page')
      setParams(next, { replace: true })
    },
    [params, setParams]
  )

  useEffect(() => {
    const timer = setTimeout(() => {
      if (search.trim() !== filters.q) setFilter('q', search.trim())
    }, 300)
    return () => clearTimeout(timer)
  }, [search])

  /** Shows one tab: a stage, Open or All. */
  const setTab = (value) => {
    const next = new URLSearchParams(params)
    next.delete('stage')
    next.delete('status')
    next.delete('page')
    if (value === 'all') next.set('status', 'all')
    else if (value !== 'open') next.set('stage', value)
    setParams(next, { replace: true })
  }

  const draftTab = filters.stage === DRAFT_STAGE.key
  // What the server filters by: a stage is a workflow state, across every status.
  const listParams = (extra = {}) => {
    const { stage, ...rest } = filters
    return toQuery({ ...rest, status: stage || filters.status === 'all' ? '' : filters.status, state: stage, ...extra })
  }
  const query = listParams({ page: filters.page > 1 ? filters.page : '', pageSize: filters.pageSize !== DEFAULT_PAGE_SIZE ? filters.pageSize : '' })

  // Drafts are loaded for the tab's count too, and again when a draft window closes.
  useEffect(() => {
    if (!showDrafts) return undefined
    let cancelled = false
    setDrafts((prev) => ({ ...prev, status: prev.status === 'ready' ? 'ready' : 'loading' }))
    api('/drafts')
      .then((data) => !cancelled && setDrafts({ status: 'ready', drafts: data.drafts, privateCount: data.privateCount || 0 }))
      .catch((error) => !cancelled && setDrafts({ status: 'error', drafts: [], privateCount: 0, message: error.message }))
    return () => {
      cancelled = true
    }
  }, [showDrafts, openDraft])

  useEffect(() => {
    if (draftTab) return undefined
    let cancelled = false
    setResult((prev) => ({ ...prev, status: prev.applications.length ? 'refreshing' : 'loading' }))
    api(`/applications${query}`)
      .then((data) => !cancelled && setResult({ status: 'ready', ...data }))
      .catch((error) => !cancelled && setResult({ status: 'error', applications: [], total: 0, statusCounts: {}, message: error.message }))
    return () => {
      cancelled = true
    }
  }, [query])

  // Tabs: Draft, Open, each stage of the workflow in order, its ends, All. Counts come with
  // every list load (they ignore the tab); drafts are counted once the Draft tab is opened.
  const stateCounts = result.stateCounts || {}
  const tabs = useMemo(() => {
    // A state turned off, or left in an earlier version, shows only while cases are in it.
    const stages = [...workStages(workflow), ...retiredStages(workflow)].filter((stage) => !(stage.disabled || stage.retired) || stateCounts[stage.id])
    return [
      ...(showDrafts ? [{ value: DRAFT_STAGE.key, label: DRAFT_STAGE.label }] : []),
      { value: 'open', label: 'Open' },
      ...stages.map((stage) => ({ value: stage.id, label: stage.label })),
      ...endStages(workflow).map((stage) => ({ value: stage.id, label: stage.label, ended: true })),
      { value: 'all', label: 'All' },
    ]
  }, [workflow, showDrafts, stateCounts])
  const activeTab = filters.stage || (filters.status === 'all' ? 'all' : filters.status === 'open' ? 'open' : null)

  const tabCount = (value) => {
    const counts = result.statusCounts || {}
    if (value === DRAFT_STAGE.key) return drafts.status === 'ready' ? drafts.drafts.length : null
    if (value === 'all') return Object.values(counts).reduce((sum, count) => sum + count, 0)
    if (value === 'open') return OPEN_STATUSES.reduce((sum, status) => sum + (counts[status] || 0), 0)
    return stateCounts[value] || 0
  }

  const startAssisted = (loanType = 'personal') => {
    setAssistedFlag()
    navigate(applyPath(loanType, 0))
  }

  const beginAssisted = () => {
    if (choosesLoanType) setChooseType(true)
    else startAssisted()
  }

  const exportCsv = async () => {
    setExporting(true)
    try {
      const rows = []
      for (let page = 1; page <= 10; page += 1) {
        const data = await api(`/applications${listParams({ page, pageSize: 200 })}`)
        rows.push(...data.applications)
        if (rows.length >= data.total) break
      }
      downloadCsv(`applications-${new Date().toISOString().slice(0, 10)}.csv`, [
        ['Reference', 'Applicant', 'Company', 'Product', 'Amount (ZMW)', 'Tenure (months)', 'Stage', 'Status', 'Rules', 'Channel', 'Brought in by', 'Branch', 'Officer', 'Submitted'],
        ...rows.map((row) => [
          row.reference,
          row.applicantName,
          row.companyName || '',
          row.productName || LOAN_TYPE_LABELS[row.loanType],
          row.amount,
          row.tenure,
          stageLabel(workflow, row) || '',
          statusLabel(row.status),
          row.prescreenOutcome || '',
          channelLabel(row.channel),
          row.sourcedByName || '',
          row.branchId ? row.branchName : '',
          row.assignedOfficerName || '',
          new Date(row.submittedAt).toISOString(),
        ]),
      ])
      notify(`Exported ${rows.length} applications`)
    } catch (error) {
      notify(error.message, { tone: 'error' })
    } finally {
      setExporting(false)
    }
  }

  const pages = Math.max(1, Math.ceil(result.total / (result.pageSize || filters.pageSize)))
  const hasFilters = filters.loanType !== 'all' || filters.product !== 'all' || filters.channel !== 'all' || filters.assigned !== 'all' || filters.branch !== 'all' || filters.q

  return (
    <div className="space-y-6">
      <PageHeader
        title="Applications"
        description={DESCRIPTIONS[user.role] || SCOPE_DESCRIPTIONS[user.scope]}
        actions={
          <>
            <Button variant="outline" onClick={exportCsv} disabled={exporting || draftTab || !result.total}>
              {exporting ? <Loader2 className="animate-spin" /> : <ArrowDownToLine />}
              Export CSV
            </Button>
            {canStart ? (
              <Button onClick={beginAssisted}>
                <FilePlus2 />
                New application
              </Button>
            ) : null}
          </>
        }
      />

      <nav aria-label="Application stage" className="-mx-1 flex gap-1 overflow-x-auto pb-1">
        {tabs.map((tab, index) => {
          const active = activeTab === tab.value
          const count = tabCount(tab.value)
          return (
            <React.Fragment key={tab.value}>
              {/* A thin rule between the stages and where cases end up. */}
              {tab.ended && !tabs[index - 1]?.ended ? <span className="mx-1 my-1.5 w-px shrink-0 bg-border" aria-hidden="true" /> : null}
              <button
                type="button"
                onClick={() => setTab(tab.value)}
                aria-current={active ? 'page' : undefined}
                className={cn(
                  'flex shrink-0 items-center gap-2 rounded-md px-3 py-1.5 text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring',
                  active ? 'bg-card text-foreground shadow-sm ring-1 ring-border' : 'text-muted-foreground hover:bg-card/60 hover:text-foreground'
                )}
              >
                {tab.label}
                {count === null ? null : (
                  <span className={cn('rounded px-1.5 text-xs tabular-nums', active ? 'bg-primary/10 text-primary' : 'bg-muted text-muted-foreground')}>{count}</span>
                )}
              </button>
            </React.Fragment>
          )
        })}
      </nav>

      {activeTab === null ? (
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <span className="inline-flex items-center gap-2 rounded-full border bg-card py-1 pl-3 pr-1 shadow-sm">
            Status <span className="font-medium text-foreground">{statusLabel(filters.status)}</span>
            <button
              type="button"
              aria-label="Show every open application"
              onClick={() => setTab('open')}
              className="rounded-full p-1 text-muted-foreground hover:bg-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            >
              <X className="size-3.5" aria-hidden="true" />
            </button>
          </span>
        </div>
      ) : null}

      {filters.sourcedBy ? (
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <span className="inline-flex items-center gap-2 rounded-full border bg-card py-1 pl-3 pr-1 shadow-sm">
            Brought in by <span className="font-medium text-foreground">{params.get('agent') || 'one agent'}</span>
            <button
              type="button"
              aria-label="Show everyone’s applications"
              onClick={() => {
                const next = new URLSearchParams(params)
                next.delete('sourcedBy')
                next.delete('agent')
                setParams(next, { replace: true })
              }}
              className="rounded-full p-1 text-muted-foreground hover:bg-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            >
              <X className="size-3.5" aria-hidden="true" />
            </button>
          </span>
        </div>
      ) : null}

      <div className="flex flex-col gap-3 lg:flex-row lg:items-center">
        <div className="relative lg:w-80">
          <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
          <Input
            type="search"
            placeholder="Search applications"
            aria-label="Search applications"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            className="h-10 pl-9 text-sm"
          />
        </div>
        <div className="grid grid-cols-2 gap-3 sm:flex sm:flex-wrap">
          <div className="sm:w-40">
            <Select aria-label="Product" value={filters.product} onChange={(event) => setFilter('product', event.target.value)} className="h-10 text-sm">
              <option value="all">All products</option>
              {(result.products || [{ id: 'personal', name: LOAN_TYPE_LABELS.personal }, { id: 'business', name: LOAN_TYPE_LABELS.business }]).map((product) => (
                <option key={product.id} value={product.id}>
                  {product.name}
                  {product.deleted ? ' (deleted)' : product.enabled === false ? ' (off)' : ''}
                </option>
              ))}
            </Select>
          </div>
          <div className="sm:w-44">
            <Select aria-label="Channel" value={filters.channel} onChange={(event) => setFilter('channel', event.target.value)} className="h-10 text-sm">
              <option value="all">All channels</option>
              {Object.entries(channels).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </Select>
          </div>
          {isOfficer ? (
            <div className="sm:w-44">
              <Select aria-label="Assignment" value={filters.assigned} onChange={(event) => setFilter('assigned', event.target.value)} className="h-10 text-sm">
                <option value="all">Anyone’s</option>
                <option value="queue">In my queue</option>
                <option value="me">Assigned to me</option>
                <option value="unassigned">Unassigned</option>
              </Select>
            </div>
          ) : null}
          {filtersByBranch ? (
            <div className="sm:w-44">
              <Select aria-label="Branch" value={filters.branch} onChange={(event) => setFilter('branch', event.target.value)} className="h-10 text-sm">
                <option value="all">All branches</option>
                {branches.map((branch) => (
                  <option key={branch.id} value={branch.id}>
                    {branch.name}
                  </option>
                ))}
                <option value="none">No branch</option>
              </Select>
            </div>
          ) : null}
          <div className="sm:w-40">
            <Select aria-label="Sort" value={filters.sort} onChange={(event) => setFilter('sort', event.target.value)} className="h-10 text-sm">
              <option value="newest">Newest first</option>
              <option value="oldest">Oldest first</option>
              <option value="amount">Largest amount</option>
              <option value="updated">Recently updated</option>
            </Select>
          </div>
        </div>
        <p className="text-sm text-muted-foreground lg:ml-auto" aria-live="polite">
          {draftTab
            ? drafts.status === 'ready'
              ? `${drafts.drafts.length} ${drafts.drafts.length === 1 ? 'draft' : 'drafts'}`
              : null
            : result.status !== 'loading'
              ? `${result.total} ${result.total === 1 ? 'application' : 'applications'}`
              : null}
        </p>
      </div>

      {draftTab ? (
        <DraftList drafts={drafts} search={filters.q} viewerId={user.id} onOpen={setOpenDraft} />
      ) : (
      <div className={cn('overflow-hidden rounded-xl border bg-card transition-opacity', result.status === 'refreshing' && 'opacity-70')}>
        {result.status === 'loading' ? (
          <p className="flex items-center gap-2 p-6 text-sm text-muted-foreground">
            <Loader2 className="size-4 animate-spin" aria-hidden="true" />
            Loading applications…
          </p>
        ) : result.status === 'error' ? (
          <div className="p-6">
            <FormError message={result.message} />
          </div>
        ) : result.applications.length === 0 ? (
          <EmptyState
            icon={FileStack}
            title={hasFilters ? 'Nothing matches these filters' : activeTab === 'open' ? 'No open applications' : `Nothing in ${(tabs.find((tab) => tab.value === activeTab)?.label || statusLabel(filters.status)).toLowerCase()}`}
            action={
              canStart ? (
                <Button size="sm" onClick={beginAssisted}>
                  <FilePlus2 />
                  New application
                </Button>
              ) : null
            }
          >
            {canStart ? 'Fill one in with a customer, or share your referral link from the dashboard.' : 'New submissions appear here as soon as they arrive.'}
          </EmptyState>
        ) : (
          <>
            <ul className="divide-y md:hidden">
              {result.applications.map((row) => (
                <li key={row.id}>
                  <Link to={`/admin/applications/${row.id}`} className="block px-4 py-3.5 hover:bg-muted/30">
                    <div className="flex items-start justify-between gap-3">
                      <div className="min-w-0">
                        <p className="flex min-w-0 items-center gap-1.5">
                          <span className="truncate font-medium text-foreground">{row.companyName || row.applicantName}</span>
                          {row.preApproval ? <MouBadge /> : null}
                        </p>
                        <p className="text-xs text-muted-foreground">
                          {row.reference}, {money(row.amount)} {(row.productName || LOAN_TYPE_LABELS[row.loanType]).toLowerCase()}
                        </p>
                      </div>
                      <StatusBadge status={row.status} label={rowStage(workflow, row)} />
                    </div>
                    <div className="mt-2 flex items-center gap-3">
                      <OutcomeMark outcome={row.prescreenOutcome} />
                      <span className="text-xs text-muted-foreground">{timeAgo(row.submittedAt)}</span>
                    </div>
                  </Link>
                </li>
              ))}
            </ul>
            <div className="hidden overflow-x-auto md:block">
              <table className="w-full min-w-[1080px] text-sm">
                <caption className="sr-only">Applications</caption>
                <thead>
                  <tr className="border-b bg-muted/40 text-left text-xs text-muted-foreground">
                    <th scope="col" className="px-5 py-3 font-medium">Applicant</th>
                    <th scope="col" className="px-4 py-3 text-right font-medium">Amount</th>
                    <th scope="col" className="px-4 py-3 font-medium">Brought in by</th>
                    <th scope="col" className="px-4 py-3 font-medium">Branch</th>
                    <th scope="col" className="px-4 py-3 font-medium">Policy rules</th>
                    <th scope="col" className="px-4 py-3 font-medium">Stage</th>
                    <th scope="col" className="px-4 py-3 font-medium">Officer</th>
                    <th scope="col" className="px-5 py-3 font-medium">Submitted</th>
                  </tr>
                </thead>
                <tbody className="divide-y">
                  {result.applications.map((row) => {
                    const age = daysSince(row.submittedAt)
                    const ageing = APPLICATION_STATUSES[row.status]?.open && age >= AGEING_DAYS
                    return (
                      <tr key={row.id} className="group cursor-pointer transition-colors hover:bg-muted/30" onClick={() => navigate(`/admin/applications/${row.id}`)}>
                        <td className="px-5 py-3">
                          <Link to={`/admin/applications/${row.id}`} className="block rounded focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring" onClick={(event) => event.stopPropagation()}>
                            <span className="flex items-center gap-1.5">
                              <span className="font-medium text-foreground group-hover:text-primary">{row.companyName || row.applicantName}</span>
                              {row.preApproval ? <MouBadge /> : null}
                            </span>
                            <span className="block text-xs text-muted-foreground">
                              {row.reference}
                              {row.companyName ? `, ${row.applicantName}` : ''}, {(row.productName || LOAN_TYPE_LABELS[row.loanType]).toLowerCase()}
                            </span>
                          </Link>
                        </td>
                        <td className="px-4 py-3 text-right tabular-nums">
                          <span className="font-medium text-foreground">{money(row.amount)}</span>
                          <span className="block text-xs text-muted-foreground">{row.tenure} mo</span>
                        </td>
                        <td className="px-4 py-3 text-muted-foreground">{row.sourcedByName || channelLabel(row.channel)}</td>
                        <td className="px-4 py-3 text-muted-foreground">{row.branchId ? row.branchName : '—'}</td>
                        <td className="px-4 py-3">
                          <OutcomeMark outcome={row.prescreenOutcome} />
                        </td>
                        <td className="px-4 py-3">
                          <StatusBadge status={row.status} label={rowStage(workflow, row)} />
                        </td>
                        <td className="px-4 py-3 text-muted-foreground">{row.assignedOfficerName || (APPLICATION_STATUSES[row.status]?.open ? 'Unassigned' : '—')}</td>
                        <td className="px-5 py-3 whitespace-nowrap text-muted-foreground">
                          {timeAgo(row.submittedAt)}
                          {ageing ? <span className="ml-2 rounded bg-brand/10 px-1.5 py-0.5 text-[11px] font-semibold text-brand">{age}d open</span> : null}
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          </>
        )}
      </div>
      )}

      {!draftTab && result.total > 0 ? (
        <Pager
          page={Math.min(filters.page, pages)}
          pages={pages}
          pageSize={filters.pageSize}
          total={result.total}
          onPage={(page) => {
            setFilter('page', page > 1 ? String(page) : '')
            window.scrollTo({ top: 0, behavior: 'smooth' })
          }}
          onPageSize={(size) => setFilter('pageSize', String(size))}
        />
      ) : null}
      {showDrafts ? <DraftDialog draftId={openDraft} onOpenChange={(open) => !open && setOpenDraft(null)} onChanged={() => setOpenDraft(null)} /> : null}
      {choosesLoanType ? (
        <AssistedApplicationTypeDialog
          open={chooseType}
          onOpenChange={setChooseType}
          onChoose={startAssisted}
        />
      ) : null}
    </div>
  )
}

/** The Draft stage: unfinished applications, newest save first. Opens one in its own window. */
function DraftList({ drafts, search, viewerId, onOpen }) {
  const needle = search.trim().toLowerCase()
  const rows = drafts.drafts.filter((row) => !needle || [row.applicantName, row.companyName, row.email].some((field) => String(field || '').toLowerCase().includes(needle)))
  return (
    <div className="space-y-3">
      <div className="overflow-hidden rounded-xl border bg-card">
        {drafts.status === 'loading' || drafts.status === 'idle' ? (
          <p className="flex items-center gap-2 p-6 text-sm text-muted-foreground">
            <Loader2 className="size-4 animate-spin" aria-hidden="true" />
            Loading drafts…
          </p>
        ) : drafts.status === 'error' ? (
          <div className="p-6">
            <FormError message={drafts.message} />
          </div>
        ) : rows.length === 0 ? (
          <EmptyState icon={FilePen} title={needle ? 'No drafts match' : 'No drafts'}>
            Applications started but not yet submitted appear here.
          </EmptyState>
        ) : (
          <ul className="divide-y">
            {rows.map((row) => (
              <li key={row.id}>
                <button type="button" onClick={() => onOpen(row.id)} className="flex w-full flex-wrap items-center gap-x-6 gap-y-2 px-5 py-3 text-left hover:bg-muted/30 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring">
                  <span className="min-w-0 flex-1">
                    <span className="block truncate font-medium text-foreground">{row.companyName || row.applicantName || row.email}</span>
                    <span className="block text-xs text-muted-foreground">
                      {LOAN_TYPE_LABELS[row.loanType]}
                      {row.amount ? `, ${money(row.amount)}` : ''}
                      {row.sourcedByName && row.sourcedBy !== viewerId ? `, via ${row.sourcedByName}` : ''}
                    </span>
                  </span>
                  <span className="flex w-48 items-center gap-2">
                    <span className="h-1.5 flex-1 rounded-full bg-muted" aria-hidden="true">
                      <span className="block h-full rounded-full bg-primary/60" style={{ width: `${((row.currentStep + 1) / row.stepCount) * 100}%` }} />
                    </span>
                    <span className="text-xs tabular-nums text-muted-foreground">
                      Step {row.currentStep + 1} of {row.stepCount}
                    </span>
                  </span>
                  <span className="w-32 text-right text-xs text-muted-foreground">Saved {timeAgo(row.lastSavedAt)}</span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
      {drafts.privateCount ? (
        <p className="text-sm text-muted-foreground">
          {drafts.privateCount} more {drafts.privateCount === 1 ? 'application was' : 'applications were'} started by customers on their own and {drafts.privateCount === 1 ? 'is' : 'are'} kept private.
          With Help with finishing on (Settings), they show here the next time their applicants save.
        </p>
      ) : null}
    </div>
  )
}
