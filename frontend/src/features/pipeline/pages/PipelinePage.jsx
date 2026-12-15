import React, { useEffect, useMemo, useState } from 'react'
import { AlertTriangle, ArrowDownToLine, Clock, FileStack, FilePen, Info, MessageCircleQuestion, Search, Wallet } from 'lucide-react'

import { Button } from '@/shared/ui/button'
import { Input } from '@/shared/ui/input'
import { Select } from '@/shared/ui/select'
import { APPLICATION_STATUSES, LOAN_TYPE_LABELS, statusLabel } from '@/domain/applications'
import { hasPermission } from '@/domain/roles'
import { useAuth } from '@/features/auth'
import { EmptyState, ErrorState, PageHeader, SkeletonRows, daysSince, downloadCsv, money } from '@/shared/ui/workspace'
import { BoardColumn, EndedSummary, SummaryTile } from '../components/BoardParts'
import { SORTS, ageing } from '../lib/board'
import { usePipelineApplications } from '../api'
import { DraftDialog, DRAFT_STAGE, useDrafts, endStages, retiredStages, workStages } from '@/features/cases'

// Unfinished applications come first: the stage before the workflow's first.
const DRAFT_COLUMN = { ...DRAFT_STAGE, accent: 'bg-muted-foreground/30' }

// Column colours by where a state sits in the journey (its reporting category).
const ACCENTS = {
  submitted: 'bg-muted-foreground/60',
  in_review: 'bg-primary',
  info_requested: 'bg-warning',
  pending_approval: 'bg-[hsl(262_40%_48%)]',
  approved: 'bg-success',
  accepted: 'bg-success',
  disbursed: 'bg-success',
  declined: 'bg-muted-foreground/40',
  withdrawn: 'bg-muted-foreground/30',
  expired: 'bg-muted-foreground/30',
}

// Where a case's journey has ended. Folded into one summary column unless asked for.
const END_KEYS = ['paid_out', 'declined', 'closed']

/**
 * The board's columns from the workflow (Workflow editor, src/features/cases/lib/stages.js): one per
 * state in the order a case moves, then the ends. A case waiting on the applicant stays in
 * its stage, marked as waiting. Columns for a state turned off, or one only an earlier
 * version has, show only while cases are in them.
 */
const workflowColumns = (workflow, applications) => {
  const categories = workflow.current.categories
  const inState = (id) => (row) => row.state === id
  const columns = [
    ...workStages(workflow).map((stage) => ({ key: stage.id, label: stage.label, accent: ACCENTS[categories[stage.id]], hideEmpty: stage.disabled, match: inState(stage.id) })),
    ...retiredStages(workflow).map((stage) => ({ key: `retired:${stage.id}`, label: stage.label, accent: ACCENTS[stage.category], hideEmpty: true, match: inState(stage.id) })),
  ]
  const name = (id, fallback) => endStages(workflow).find((stage) => stage.id === id)?.label || fallback
  return [
    ...columns,
    { key: 'paid_out', label: name('paid_out', 'Paid out'), accent: ACCENTS.disbursed, match: (row) => row.status === 'disbursed' },
    { key: 'declined', label: name('declined', 'Declined'), accent: ACCENTS.declined, match: (row) => row.status === 'declined' },
    { key: 'closed', label: `${name('withdrawn', 'Withdrawn')} or ${name('expired', 'lapsed').toLowerCase()}`, accent: ACCENTS.withdrawn, match: (row) => ['withdrawn', 'expired'].includes(row.status) },
  ]
    .map((column) => ({ ...column, cards: applications.filter(column.match) }))
    .filter((column) => !column.hideEmpty || column.cards.length)
}

// The board loads this many applications; past it the columns are partial.
const PAGE_SIZE = 200

// Used until the server says otherwise (Settings → Workflow).
const DEFAULT_SLA_DAYS = 3

// By what the viewer's role lets them see.
const DESCRIPTIONS = {
  own: 'Every customer you’ve brought in, by stage.',
  team: 'Your customers and your agents’ customers, by stage.',
  all: 'The whole pipeline, by stage.',
}

const NO_FILTERS = { q: '', officer: 'all', loanType: 'all', mine: false, overdue: false, waiting: false }

// Board layout (collapsed columns, card order, ended stages) is kept per person in this browser.
const prefsKey = (userId) => `los:pipeline:${userId}`
const readPrefs = (userId) => {
  try {
    const saved = JSON.parse(window.localStorage.getItem(prefsKey(userId)) || 'null')
    return { collapsed: Array.isArray(saved?.collapsed) ? saved.collapsed : [], sorts: saved?.sorts || {}, showEnded: Boolean(saved?.showEnded) }
  } catch {
    return { collapsed: [], sorts: {}, showEnded: false }
  }
}

/**
 * A board of the pipeline by stage, starting with drafts (for roles with drafts.view).
 * Read-only: cases move from the case page, drafts from their own window.
 */
export function PipelinePage() {
  const { user, workflow } = useAuth()
  const [openDraft, setOpenDraft] = useState(null)
  const [filters, setFilters] = useState(NO_FILTERS)
  const [prefs, setPrefs] = useState(() => readPrefs(user.id))
  const showDrafts = hasPermission(user, 'drafts.view')
  const applicationsQuery = usePipelineApplications(PAGE_SIZE)
  const draftsQuery = useDrafts(showDrafts)
  const applicationsData = applicationsQuery.data
  const draftsData = draftsQuery.data
  const failure = applicationsQuery.error || draftsQuery.error
  const refreshing = applicationsQuery.isFetching || draftsQuery.isFetching
  // Render on the data: a failed background refetch keeps the board that is on screen.
  const state = useMemo(() => {
    if (applicationsData && (!showDrafts || draftsData)) {
      return { status: 'ready', ...applicationsData, drafts: draftsData?.drafts || [], privateDrafts: draftsData?.privateCount || 0, refreshing }
    }
    return failure ? { status: 'error', message: failure.message } : { status: 'loading' }
  }, [applicationsData, draftsData, showDrafts, failure, refreshing])
  const slaDays = Number(state.slaDays) || DEFAULT_SLA_DAYS
  const load = () => {
    applicationsQuery.refetch()
    if (showDrafts) draftsQuery.refetch()
  }

  useEffect(() => {
    try {
      window.localStorage.setItem(prefsKey(user.id), JSON.stringify(prefs))
    } catch {
      // Storage blocked: the layout resets on the next visit.
    }
  }, [prefs, user.id])

  const setFilter = (key, value) => setFilters((prev) => ({ ...prev, [key]: value }))
  const toggleColumn = (key) => setPrefs((prev) => ({ ...prev, collapsed: prev.collapsed.includes(key) ? prev.collapsed.filter((entry) => entry !== key) : [...prev.collapsed, key] }))
  const setSort = (key, sort) => setPrefs((prev) => ({ ...prev, sorts: { ...prev.sorts, [key]: sort } }))
  const setShowEnded = (showEnded) => setPrefs((prev) => ({ ...prev, showEnded }))

  /** Brings a column into view, opening it first when collapsed. */
  const jumpTo = (key) => {
    setPrefs((prev) => ({ ...prev, collapsed: prev.collapsed.filter((entry) => entry !== key), showEnded: prev.showEnded || END_KEYS.includes(key) }))
    requestAnimationFrame(() => document.getElementById(`col-${key}`)?.closest('section')?.scrollIntoView({ behavior: 'smooth', inline: 'start', block: 'nearest' }))
  }

  // Officers on the loaded cards, for the filter.
  const officers = useMemo(() => {
    if (state.status !== 'ready') return []
    const byId = new Map()
    for (const row of state.applications) if (row.assignedOfficer && row.assignedOfficerName) byId.set(row.assignedOfficer, row.assignedOfficerName)
    return [...byId].sort((a, b) => a[1].localeCompare(b[1]))
  }, [state])

  const hasFilters = Boolean(filters.q.trim()) || filters.officer !== 'all' || filters.loanType !== 'all' || filters.mine || filters.overdue || filters.waiting

  // Every column with the search and filters applied, before "overdue only" and sorting.
  const board = useMemo(() => {
    if (state.status !== 'ready' || !workflow) return []
    const needle = filters.q.trim().toLowerCase()
    const mine = (row) => row.sourcedBy === user.id || row.assignedOfficer === user.id
    const matches = (row, fields) =>
      (filters.loanType === 'all' || row.loanType === filters.loanType) &&
      (!filters.mine || mine(row)) &&
      (!needle || fields.some((field) => String(field || '').toLowerCase().includes(needle)))
    const columns = workflowColumns(
      workflow,
      state.applications.filter(
        (row) =>
          matches(row, [row.companyName, row.applicantName, row.reference]) &&
          (filters.officer === 'all' || (filters.officer === 'unassigned' ? !row.assignedOfficer : row.assignedOfficer === filters.officer))
      )
    )
    if (!showDrafts) return columns
    // Drafts have no officer, so an officer filter leaves them out.
    const drafts = filters.officer === 'all' ? state.drafts.filter((row) => matches(row, [row.companyName, row.applicantName, row.email])) : []
    return [{ ...DRAFT_COLUMN, cards: drafts }, ...columns]
  }, [state, showDrafts, workflow, filters.q, filters.officer, filters.loanType, filters.mine, user.id])

  // The headline figures, over what the filters leave (but not "overdue only", which they drive).
  const summary = useMemo(() => {
    const work = board.filter((column) => column.key !== 'draft' && !END_KEYS.includes(column.key)).flatMap((column) => column.cards)
    const open = work.filter((row) => APPLICATION_STATUSES[row.status]?.open)
    const paidOut = board.find((column) => column.key === 'paid_out')?.cards || []
    const sum = (rows) => rows.reduce((total, row) => total + (row.amount || 0), 0)
    return {
      open: open.length,
      openValue: sum(open),
      overdue: open.filter((row) => daysSince(row.submittedAt) >= slaDays).length,
      averageDays: open.length ? Math.round(open.reduce((total, row) => total + daysSince(row.submittedAt), 0) / open.length) : 0,
      waiting: open.filter((row) => row.status === 'info_requested').length,
      drafts: board.find((column) => column.key === 'draft')?.cards.length || 0,
      paidOut: paidOut.length,
      paidOutValue: sum(paidOut),
    }
  }, [board, slaDays])

  // What the board shows: "overdue only" and "waiting only" applied, cards sorted, value totals worked out.
  const columns = useMemo(() => {
    const shown = (row) => (!filters.overdue || ageing(row, slaDays)?.tone === 'overdue') && (!filters.waiting || row.status === 'info_requested')
    return board.map((column) => {
      const sort = SORTS[prefs.sorts[column.key]] ? prefs.sorts[column.key] : 'waiting'
      const cards = ((filters.overdue || filters.waiting) && column.key === 'draft' ? [] : column.cards.filter(shown)).slice().sort(SORTS[sort].compare)
      return { ...column, cards, sort, value: cards.reduce((sum, row) => sum + (row.amount || 0), 0) }
    })
  }, [board, filters.overdue, filters.waiting, prefs.sorts, slaDays])

  const working = columns.filter((column) => !END_KEYS.includes(column.key))
  const ended = columns.filter((column) => END_KEYS.includes(column.key))
  const shown = columns.reduce((sum, column) => sum + column.cards.length, 0)
  const largestValue = Math.max(1, ...working.map((column) => column.value))
  const capped = state.status === 'ready' && (state.total > state.applications.length || state.applications.length >= PAGE_SIZE)

  const exportCsv = () => {
    downloadCsv(`pipeline-${new Date().toISOString().slice(0, 10)}.csv`, [
      ['Stage', 'Reference', 'Applicant', 'Company', 'Product', 'Amount (ZMW)', 'Status', 'Rules', 'Brought in by', 'Officer', 'Submitted', 'Days in stage'],
      ...columns.flatMap((column) =>
        column.cards.map((row) => [
          column.label,
          row.reference || '',
          row.applicantName || row.email || '',
          row.companyName || '',
          row.productName || LOAN_TYPE_LABELS[row.loanType],
          row.amount ?? '',
          column.key === 'draft' ? 'Draft' : statusLabel(row.status),
          row.prescreenOutcome || '',
          row.sourcedByName || '',
          row.assignedOfficerName || '',
          row.submittedAt ? new Date(row.submittedAt).toISOString() : '',
          column.key === 'draft' ? '' : daysSince(row.stateEnteredAt || row.submittedAt),
        ])
      ),
    ])
  }

  const renderColumn = (column) => (
    <BoardColumn
      key={column.key}
      column={column}
      collapsed={prefs.collapsed.includes(column.key)}
      onToggle={() => toggleColumn(column.key)}
      onSort={(sort) => setSort(column.key, sort)}
      valueShare={END_KEYS.includes(column.key) ? null : column.value / largestValue}
      slaDays={slaDays}
      viewerId={user.id}
      onOpenDraft={setOpenDraft}
      privateDrafts={column.key === 'draft' ? state.privateDrafts : 0}
    />
  )

  return (
    <div className="space-y-6">
      <PageHeader
        title="Pipeline"
        description={DESCRIPTIONS[user.scope]}
        actions={
          <Button variant="outline" onClick={exportCsv} disabled={state.status !== 'ready' || !shown}>
            <ArrowDownToLine />
            Export CSV
          </Button>
        }
      />

      {state.status === 'ready' ? (
        <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-5">
          <SummaryTile icon={FileStack} label="Open cases" value={summary.open} detail={`${money(summary.openValue)} requested`} />
          <SummaryTile
            icon={AlertTriangle}
            label={`Past ${slaDays}-day target`}
            value={summary.overdue}
            detail={filters.overdue ? 'Showing only these' : summary.overdue ? 'Show only these' : 'All within target'}
            tone={summary.overdue ? 'alert' : undefined}
            pressed={filters.overdue}
            onClick={summary.overdue || filters.overdue ? () => setFilter('overdue', !filters.overdue) : undefined}
          />
          <SummaryTile icon={Clock} label="Average days open" value={summary.averageDays} detail="Open cases, since submitted" />
          <SummaryTile
            icon={MessageCircleQuestion}
            label="Waiting on applicant"
            value={summary.waiting}
            detail={filters.waiting ? 'Showing only these' : summary.waiting ? 'Show only these' : 'None waiting'}
            pressed={filters.waiting}
            onClick={summary.waiting || filters.waiting ? () => setFilter('waiting', !filters.waiting) : undefined}
          />
          {showDrafts ? (
            <SummaryTile icon={FilePen} label="Drafts in progress" value={summary.drafts} detail="Go to the column" onClick={() => jumpTo('draft')} />
          ) : (
            <SummaryTile icon={Wallet} label="Paid out" value={summary.paidOut} detail={money(summary.paidOutValue)} onClick={() => jumpTo('paid_out')} />
          )}
        </div>
      ) : null}

      <div className="flex flex-col gap-3 lg:flex-row lg:items-center">
        <div className="relative lg:w-80">
          <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
          <Input
            type="search"
            placeholder="Search name or reference"
            aria-label="Search the pipeline by name or reference"
            value={filters.q}
            onChange={(event) => setFilter('q', event.target.value)}
            className="h-10 pl-9 text-sm"
          />
        </div>
        <div className="grid grid-cols-2 gap-3 sm:flex sm:flex-wrap sm:items-center">
          <div className="sm:w-44">
            <Select aria-label="Officer" value={filters.officer} onChange={(event) => setFilter('officer', event.target.value)} className="h-10 text-sm">
              <option value="all">Any officer</option>
              <option value="unassigned">Unassigned</option>
              {officers.map(([id, name]) => (
                <option key={id} value={id}>
                  {name}
                </option>
              ))}
            </Select>
          </div>
          <div className="sm:w-40">
            <Select aria-label="Product" value={filters.loanType} onChange={(event) => setFilter('loanType', event.target.value)} className="h-10 text-sm">
              <option value="all">All products</option>
              <option value="personal">Personal</option>
              <option value="business">Business</option>
            </Select>
          </div>
          <Button variant={filters.mine ? 'default' : 'outline'} aria-pressed={filters.mine} onClick={() => setFilter('mine', !filters.mine)} className="h-10">
            Mine
          </Button>
          <Button variant={prefs.showEnded ? 'default' : 'outline'} aria-pressed={prefs.showEnded} onClick={() => setShowEnded(!prefs.showEnded)} className="h-10">
            Ended stages
          </Button>
          {hasFilters ? (
            <Button variant="ghost" onClick={() => setFilters(NO_FILTERS)} className="h-10">
              Clear
            </Button>
          ) : null}
        </div>
        <p className="text-sm text-muted-foreground lg:ml-auto" aria-live="polite">
          {state.status === 'ready' ? `${shown} ${shown === 1 ? 'card' : 'cards'}${state.refreshing ? ', refreshing…' : ''}` : null}
        </p>
      </div>

      {capped ? (
        <p role="status" className="flex items-start gap-2 rounded-lg border bg-muted/40 px-3 py-2 text-sm text-muted-foreground">
          <Info className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
          <span>
            Showing the {PAGE_SIZE} most recently updated applications{state.total ? ` of ${state.total}` : ''}. Older ones are left off the board; use “View all” on a column to see every one.
          </span>
        </p>
      ) : null}

      {state.status === 'loading' ? (
        <div className="flex gap-4 overflow-hidden" aria-busy="true">
          {[0, 1, 2, 3].map((index) => (
            <SkeletonRows key={index} rows={4} className="w-72 shrink-0 rounded-xl border bg-[hsl(var(--primary)/0.045)] p-3" />
          ))}
        </div>
      ) : state.status === 'error' ? (
        <div className="rounded-xl border bg-card">
          <ErrorState message={state.message} onRetry={load} />
        </div>
      ) : shown === 0 ? (
        <div className="rounded-xl border bg-card">
          <EmptyState
            icon={FileStack}
            title={hasFilters ? 'Nothing matches these filters' : 'The pipeline is empty'}
            action={
              hasFilters ? (
                <Button size="sm" variant="outline" onClick={() => setFilters(NO_FILTERS)}>
                  Clear filters
                </Button>
              ) : null
            }
          >
            {hasFilters ? 'Try a different search or clear the filters to see the whole board.' : 'New submissions appear here as soon as they arrive.'}
          </EmptyState>
        </div>
      ) : (
        <div role="region" aria-label="Pipeline board" tabIndex={0} className="-mx-4 snap-x snap-mandatory overflow-x-auto scroll-px-4 px-4 pb-4 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring sm:-mx-6 sm:scroll-px-6 sm:px-6 lg:-mx-10 lg:scroll-px-10 lg:px-10">
          <div className="flex min-w-max items-start gap-4">
            {working.map(renderColumn)}
            {prefs.showEnded ? ended.map(renderColumn) : <EndedSummary columns={ended} onShow={() => setShowEnded(true)} />}
          </div>
        </div>
      )}
      <DraftDialog draftId={openDraft} onOpenChange={(open) => !open && setOpenDraft(null)} onChanged={load} />
    </div>
  )
}
