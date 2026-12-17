import React, { useMemo, useState } from 'react'
import { AlertTriangle, BookOpen, Check, ChevronRight, FlaskConical, Loader2, PlugZap, Plus, RefreshCw, Trash2 } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { cn } from '@/lib/utils'
import { Field, FormError, Panel, Pill, dateTime, timeAgo } from '../components'
import { SaveBar, SecretField, Toggle } from './SettingsPage'
import {
  CONNECTION_STATUSES,
  CURRENCIES,
  JOURNAL_STATUSES,
  LEDGER_SYSTEMS,
  MOCK_ACCOUNTS,
  MOCK_CONNECTIONS,
  MOCK_JOURNALS,
  MOCK_POSTING_RULES,
  POSTING_MODES,
  accountLabel,
  connectionGaps,
  journalSummary,
  mockTestResult,
  newConnection,
  ruleProblem,
  systemLabel,
} from './ledgerMock'

/** Kwacha to the ngwee, as a ledger shows it. */
const amount = (value) => `K${Number(value).toLocaleString('en-ZM', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`

const EVENT_LABELS = Object.fromEntries(MOCK_POSTING_RULES.map((rule) => [rule.event, rule.label]))

/** Pauses like a round trip to the ledger would. */
const roundTrip = () => new Promise((resolve) => setTimeout(resolve, 700))

/**
 * Settings → Ledger connections: the accounting systems loan payouts are posted to, the
 * accounts each event posts to, and what was posted lately. On sample data (ledgerMock.js):
 * changes live on this page until it is reloaded, and nothing is sent anywhere.
 */
export function LedgerTab({ notify }) {
  const [connections, setConnections] = useState(MOCK_CONNECTIONS)
  const [selectedId, setSelectedId] = useState(MOCK_CONNECTIONS[0].id)
  const [rules, setRules] = useState(MOCK_POSTING_RULES)
  const [journals, setJournals] = useState(MOCK_JOURNALS)
  const selected = connections.find((entry) => entry.id === selectedId) || null

  const saveConnection = (saved) => {
    setConnections((list) => list.map((entry) => (entry.id === saved.id ? saved : entry)))
    notify('Saved on this page only: sample data')
  }
  const addConnection = () => {
    const created = newConnection()
    setConnections((list) => [...list, created])
    setSelectedId(created.id)
  }
  const removeConnection = (id) => {
    const rest = connections.filter((entry) => entry.id !== id)
    setConnections(rest)
    setSelectedId(rest[0]?.id || null)
    notify('Ledger removed')
  }
  const retry = async (failed) => {
    setJournals((list) => list.map((entry) => (entry === failed ? { ...entry, status: 'pending' } : entry)))
    await roundTrip()
    setJournals((list) =>
      list.map((entry) =>
        entry.reference === failed.reference && entry.event === failed.event && entry.connection === failed.connection
          ? { ...entry, status: 'posted', id: `JV-2026-${String(4822 + Math.floor(Math.random() * 100)).padStart(5, '0')}`, at: new Date().toISOString(), error: undefined }
          : entry,
      ),
    )
    notify(`${failed.reference} posted`)
  }

  return (
    <div className="space-y-6">
      <p role="note" className="flex items-start gap-2 rounded-md bg-warning/10 px-3 py-2.5 text-sm text-warning">
        <FlaskConical className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
        Sample data. These ledgers, accounts and postings are made up to show how ledger connections will work. Changes stay on this page until you reload it, and nothing is sent anywhere.
      </p>

      <LedgerList connections={connections} journals={journals} selectedId={selectedId} onSelect={setSelectedId} onAdd={addConnection} />

      {selected ? <ConnectionPanel key={selected.id} connection={selected} onSave={saveConnection} onRemove={() => removeConnection(selected.id)} /> : null}

      <PostingRulesPanel rules={rules} onSave={(saved) => (setRules(saved), notify('Posting rules saved on this page only: sample data'))} />

      <JournalPanel journals={journals} connections={connections} onRetry={retry} />
    </div>
  )
}

// ---------------------------------------------------------------------------

function LedgerList({ connections, journals, selectedId, onSelect, onAdd }) {
  return (
    <Panel
      title="Ledgers"
      description="Each payout is posted to the ledger of the branch that made the loan."
      action={
        <Button size="sm" variant="outline" onClick={onAdd}>
          <Plus />
          Add a ledger
        </Button>
      }
      bodyClassName="p-0"
    >
      <div className="overflow-x-auto">
        <table className="w-full min-w-[720px] text-sm">
          <caption className="sr-only">Ledger connections</caption>
          <thead>
            <tr className="border-b bg-muted/40 text-left text-xs text-muted-foreground">
              <th scope="col" className="px-4 py-2.5 font-medium">Ledger</th>
              <th scope="col" className="px-4 py-2.5 font-medium">System</th>
              <th scope="col" className="px-4 py-2.5 font-medium">Last posted</th>
              <th scope="col" className="px-4 py-2.5 text-right font-medium">Entries</th>
              <th scope="col" className="px-4 py-2.5 font-medium">Status</th>
              <th scope="col" className="px-4 py-2.5"><span className="sr-only">Open</span></th>
            </tr>
          </thead>
          <tbody className="divide-y">
            {connections.map((connection) => {
              const status = CONNECTION_STATUSES[connection.enabled ? connection.status : 'disabled']
              const { failed } = journalSummary(journals, connection.id)
              const active = connection.id === selectedId
              return (
                <tr key={connection.id} className={cn('group cursor-pointer transition-colors hover:bg-muted/30', active && 'bg-primary/5')} onClick={() => onSelect(connection.id)}>
                  <td className="px-4 py-3">
                    <span className="flex items-center gap-3">
                      <span className="grid size-8 shrink-0 place-items-center rounded-md bg-primary/10 text-primary">
                        <BookOpen className="size-4" aria-hidden="true" />
                      </span>
                      <span className="min-w-0">
                        <button
                          type="button"
                          aria-current={active ? 'true' : undefined}
                          onClick={(event) => {
                            event.stopPropagation()
                            onSelect(connection.id)
                          }}
                          className="block rounded text-left font-medium text-foreground group-hover:text-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                        >
                          {connection.name || 'New ledger'}
                        </button>
                        <span className="block text-xs text-muted-foreground">{connection.company || 'No company code yet'}</span>
                      </span>
                    </span>
                  </td>
                  <td className="px-4 py-3 text-muted-foreground">{systemLabel(connection.system)}</td>
                  <td className="whitespace-nowrap px-4 py-3 text-muted-foreground">{connection.lastSyncAt ? timeAgo(connection.lastSyncAt) : 'Never'}</td>
                  <td className="px-4 py-3 text-right tabular-nums text-muted-foreground">{connection.entriesPosted.toLocaleString()}</td>
                  <td className="px-4 py-3">
                    <span className="flex flex-wrap items-center gap-1.5">
                      <Pill tone={status.tone}>{status.label}</Pill>
                      {failed ? <Pill tone="destructive">{failed} failed</Pill> : null}
                    </span>
                  </td>
                  <td className="px-4 py-3 text-right">
                    <ChevronRight className="ml-auto size-4 text-muted-foreground group-hover:text-foreground" aria-hidden="true" />
                  </td>
                </tr>
              )
            })}
            {!connections.length ? (
              <tr>
                <td colSpan={6} className="px-4 py-6 text-center text-sm text-muted-foreground">
                  No ledgers yet. Payouts are recorded here only.
                </td>
              </tr>
            ) : null}
          </tbody>
        </table>
      </div>
    </Panel>
  )
}

// ---------------------------------------------------------------------------

function ConnectionPanel({ connection, onSave, onRemove }) {
  const [value, setValue] = useState(connection)
  const [test, setTest] = useState(null)
  const [testing, setTesting] = useState(false)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  // A test answers for the details it ran with: any change makes it stale.
  const set = (changes) => {
    setTest(null)
    setValue((prev) => ({ ...prev, ...changes }))
  }
  const field = (key) => (event) => set({ [key]: event.target.value })
  const dirty = JSON.stringify(value) !== JSON.stringify(connection)

  const runTest = async () => {
    setTesting(true)
    setTest(null)
    await roundTrip()
    setTest(mockTestResult(value))
    setTesting(false)
  }

  const save = async () => {
    const gaps = connectionGaps(value)
    if (value.enabled && gaps.length) {
      setError(`To switch this ledger on, add its ${gaps.join(', ')}.`)
      return
    }
    setError('')
    setSaving(true)
    await roundTrip()
    const { clientSecret, ...rest } = value
    const status = !value.enabled ? 'disabled' : test?.ok ? 'connected' : test ? 'error' : connection.status === 'disabled' ? 'untested' : connection.status
    const saved = { ...rest, clientSecretSet: rest.clientSecretSet || Boolean(clientSecret), status, lastError: test && !test.ok ? test.message : status === 'connected' ? '' : rest.lastError }
    setSaving(false)
    setTest(null)
    setValue(saved)
    onSave(saved)
  }

  const statusNote = !connection.enabled
    ? 'Off: nothing is posted to this ledger.'
    : connection.status === 'error'
      ? connection.lastError
      : connection.status === 'connected'
        ? `Connected. Last posted ${connection.lastSyncAt ? timeAgo(connection.lastSyncAt) : 'never'}.`
        : 'Not tested yet.'

  return (
    <Panel
      title={connection.name || 'New ledger'}
      description={statusNote}
      action={
        <Button size="sm" variant="ghost" onClick={onRemove} className="text-destructive hover:text-destructive">
          <Trash2 />
          Remove
        </Button>
      }
    >
      <div className="space-y-5">
        <Toggle
          id="ledger-enabled"
          label="Post to this ledger"
          description="Journals are sent for every loan this ledger covers. Off: payouts are recorded in the workspace only."
          checked={value.enabled}
          onChange={(enabled) => set({ enabled })}
        />
        <div className="grid gap-4 sm:grid-cols-2">
          <Field id="ledger-name" label="Name" hint="How the ledger is shown to staff.">
            <Input id="ledger-name" value={value.name} onChange={field('name')} placeholder="Head office general ledger" />
          </Field>
          <Field id="ledger-system" label="Accounting system">
            <Select id="ledger-system" value={value.system} onChange={field('system')}>
              {LEDGER_SYSTEMS.map((system) => (
                <option key={system.id} value={system.id}>
                  {system.label}
                </option>
              ))}
            </Select>
          </Field>
        </div>
        <Field id="ledger-url" label="API address" hint="For example https://ledger.example.com/api">
          <Input id="ledger-url" value={value.baseUrl} onChange={field('baseUrl')} placeholder="https://" />
        </Field>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field id="ledger-company" label="Company or entity code" hint="The books in the ledger that loans are posted to.">
            <Input id="ledger-company" value={value.company} onChange={field('company')} className="font-mono text-xs" />
          </Field>
          <Field id="ledger-currency" label="Currency">
            <Select id="ledger-currency" value={value.currency} onChange={field('currency')}>
              {CURRENCIES.map((currency) => (
                <option key={currency} value={currency}>
                  {currency}
                </option>
              ))}
            </Select>
          </Field>
          <Field id="ledger-client" label="Client ID">
            <Input id="ledger-client" autoComplete="off" value={value.clientId} onChange={field('clientId')} />
          </Field>
          <SecretField id="ledger-secret" label="Client secret" isSet={value.clientSecretSet} value={value.clientSecret} onChange={(clientSecret) => set({ clientSecret })} />
        </div>
        <fieldset className="space-y-2">
          <legend className="text-sm font-medium text-foreground">When to post</legend>
          <div className="grid gap-2 sm:grid-cols-2">
            {Object.entries(POSTING_MODES).map(([mode, { label, hint }]) => (
              <label key={mode} className={cn('flex cursor-pointer items-start gap-3 rounded-lg border p-3', value.postingMode === mode && 'border-primary bg-primary/5')}>
                <input type="radio" name="ledger-mode" checked={value.postingMode === mode} onChange={() => set({ postingMode: mode })} className="mt-1 accent-[hsl(var(--primary))]" />
                <span>
                  <span className="block text-sm font-medium text-foreground">{label}</span>
                  <span className="block text-xs text-muted-foreground">{hint}</span>
                </span>
              </label>
            ))}
          </div>
        </fieldset>
        {value.postingMode === 'daily' ? (
          <Field id="ledger-batch-time" label="Batch time" hint="Lusaka time.">
            <Input id="ledger-batch-time" type="time" value={value.batchTime} onChange={field('batchTime')} className="w-40" />
          </Field>
        ) : null}
        {test ? (
          <p role="status" className={cn('flex items-start gap-2 rounded-md p-3 text-sm', test.ok ? 'bg-success/10 text-success' : 'bg-destructive/10 text-destructive')}>
            {test.ok ? <Check className="mt-0.5 size-4 shrink-0" aria-hidden="true" /> : <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />}
            {test.message}
          </p>
        ) : null}
      </div>
      <FormError message={error} />
      <SaveBar dirty={dirty || Boolean(test)} saving={saving} onSave={save}>
        <Button variant="outline" size="sm" onClick={runTest} disabled={testing}>
          {testing ? <Loader2 className="animate-spin" /> : <PlugZap />}
          Test connection
        </Button>
      </SaveBar>
    </Panel>
  )
}

// ---------------------------------------------------------------------------

function PostingRulesPanel({ rules, onSave }) {
  const [value, setValue] = useState(rules)
  const dirty = JSON.stringify(value) !== JSON.stringify(rules)
  const problems = value.map(ruleProblem)
  const update = (event, changes) => setValue((list) => list.map((rule) => (rule.event === event ? { ...rule, ...changes } : rule)))

  return (
    <Panel title="Posting rules" description="The accounts each event is posted to. Every journal debits one account and credits another by the same amount.">
      <div className="divide-y rounded-lg border">
        {value.map((rule, index) => (
          <div key={rule.event} className="space-y-3 p-4">
            <Toggle id={`rule-${rule.event}`} label={rule.label} description={rule.hint} checked={rule.enabled} onChange={(enabled) => update(rule.event, { enabled })} />
            {rule.enabled ? (
              <div className="grid gap-3 sm:grid-cols-2">
                {['debit', 'credit'].map((side) => (
                  <Field key={side} id={`rule-${rule.event}-${side}`} label={side === 'debit' ? 'Debit' : 'Credit'}>
                    <Select id={`rule-${rule.event}-${side}`} value={rule[side]} onChange={(event) => update(rule.event, { [side]: event.target.value })}>
                      <option value="">Choose an account</option>
                      {MOCK_ACCOUNTS.map((account) => (
                        <option key={account.code} value={account.code}>
                          {accountLabel(account.code)}
                        </option>
                      ))}
                    </Select>
                  </Field>
                ))}
              </div>
            ) : null}
            {problems[index] ? (
              <p role="alert" className="text-sm text-destructive">
                {problems[index]}
              </p>
            ) : null}
          </div>
        ))}
      </div>
      <SaveBar dirty={dirty && problems.every((problem) => !problem)} saving={false} onSave={() => onSave(value)} />
    </Panel>
  )
}

// ---------------------------------------------------------------------------

function JournalPanel({ journals, connections, onRetry }) {
  const [filter, setFilter] = useState('all')
  const names = useMemo(() => Object.fromEntries(connections.map((entry) => [entry.id, entry.name || 'New ledger'])), [connections])
  const shown = journals.filter((entry) => filter === 'all' || entry.status === filter).sort((a, b) => b.at.localeCompare(a.at))
  const summary = journalSummary(journals)

  return (
    <Panel
      title="Recent postings"
      description={`${summary.posted} posted (${amount(summary.postedAmount)}), ${summary.pending} waiting, ${summary.failed} failed.`}
      action={
        <Select aria-label="Show postings" value={filter} onChange={(event) => setFilter(event.target.value)} className="h-8 w-36 text-xs">
          <option value="all">All</option>
          {Object.entries(JOURNAL_STATUSES).map(([status, { label }]) => (
            <option key={status} value={status}>
              {label}
            </option>
          ))}
        </Select>
      }
      bodyClassName="p-0"
    >
      <div className="overflow-x-auto">
        <table className="w-full min-w-[820px] text-sm">
          <caption className="sr-only">Recent ledger postings</caption>
          <thead>
            <tr className="border-b bg-muted/40 text-left text-xs text-muted-foreground">
              <th scope="col" className="px-4 py-2.5 font-medium">When</th>
              <th scope="col" className="px-4 py-2.5 font-medium">Application</th>
              <th scope="col" className="px-4 py-2.5 font-medium">Event</th>
              <th scope="col" className="px-4 py-2.5 font-medium">Ledger</th>
              <th scope="col" className="px-4 py-2.5 text-right font-medium">Amount</th>
              <th scope="col" className="px-4 py-2.5 font-medium">Journal</th>
              <th scope="col" className="px-4 py-2.5 font-medium">Status</th>
            </tr>
          </thead>
          <tbody className="divide-y">
            {shown.map((entry) => {
              const status = JOURNAL_STATUSES[entry.status]
              return (
                <tr key={`${entry.connection}-${entry.reference}-${entry.event}`}>
                  <td className="whitespace-nowrap px-4 py-3 text-muted-foreground" title={dateTime(entry.at)}>
                    {timeAgo(entry.at)}
                  </td>
                  <td className="whitespace-nowrap px-4 py-3 font-mono text-xs text-foreground">{entry.reference}</td>
                  <td className="px-4 py-3 text-muted-foreground">{EVENT_LABELS[entry.event] || entry.event}</td>
                  <td className="px-4 py-3 text-muted-foreground">{names[entry.connection] || 'Removed ledger'}</td>
                  <td className="px-4 py-3 text-right tabular-nums text-foreground">{amount(entry.amount)}</td>
                  <td className="whitespace-nowrap px-4 py-3 font-mono text-xs text-muted-foreground">{entry.id || '—'}</td>
                  <td className="px-4 py-3">
                    <span className="flex flex-wrap items-center gap-2">
                      <Pill tone={status.tone}>{status.label}</Pill>
                      {entry.status === 'failed' ? (
                        <Button size="sm" variant="ghost" className="h-7 px-2 text-xs" onClick={() => onRetry(entry)} title={entry.error}>
                          <RefreshCw />
                          Retry
                        </Button>
                      ) : null}
                    </span>
                  </td>
                </tr>
              )
            })}
            {!shown.length ? (
              <tr>
                <td colSpan={7} className="px-4 py-6 text-center text-sm text-muted-foreground">
                  No postings to show.
                </td>
              </tr>
            ) : null}
          </tbody>
        </table>
      </div>
    </Panel>
  )
}
