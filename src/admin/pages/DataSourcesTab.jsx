import React, { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { AlertTriangle, ArrowDownToLine, ArrowRight, Check, FlaskConical, Loader2, RefreshCw } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { cn } from '@/lib/utils'
import { Field, FormError, Panel, Pill, dateTime, timeAgo } from '../components'
import { SaveBar, SecretField } from './SettingsPage'
import {
  CHANGES,
  DATA_SOURCES,
  MOCK_CURRENT,
  MOCK_INCOMING,
  MOCK_SETTINGS,
  ON_MISSING,
  SCHEDULES,
  SOURCE_KINDS,
  applySync,
  describeSummary,
  diffRecords,
  formatValue,
  settingsGaps,
  syncSummary,
} from './dataSourcesMock'

/** Pauses like a round trip to the source would. */
const roundTrip = () => new Promise((resolve) => setTimeout(resolve, 700))

/**
 * Settings → Data sources: where loan products, collateral types and collateral items come
 * from (typed in here, the LMS, or another system's API), how source fields map onto ours,
 * and a check of what a sync would change before it is applied. On sample data
 * (dataSourcesMock.js): changes live on this page until it is reloaded.
 */
export function DataSourcesTab({ notify }) {
  const [section, setSection] = useState(DATA_SOURCES[0].id)
  const [settings, setSettings] = useState(MOCK_SETTINGS)
  const [records, setRecords] = useState(MOCK_CURRENT)
  const source = DATA_SOURCES.find((entry) => entry.id === section)
  const typeNames = useMemo(() => Object.fromEntries(records.collateralTypes.map((type) => [type.key, type.label])), [records.collateralTypes])

  const saveSettings = (saved) => {
    setSettings((all) => ({ ...all, [section]: saved }))
    notify('Saved on this page only: sample data')
  }
  const applied = (list, lastSync) => {
    setRecords((all) => ({ ...all, [section]: list }))
    setSettings((all) => ({ ...all, [section]: { ...all[section], lastSync } }))
    notify(`${source.label}: ${lastSync.message}`)
  }

  return (
    <div className="space-y-6">
      <p role="note" className="flex items-start gap-2 rounded-md bg-warning/10 px-3 py-2.5 text-sm text-warning">
        <FlaskConical className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
        Sample data. These sources, records and sync results are made up to show how data sources will work. Changes stay on this page until you reload it, and nothing is read from or sent to another system.
      </p>

      <div className="flex gap-1 overflow-x-auto border-b" role="tablist" aria-label="Data sources">
        {DATA_SOURCES.map((entry) => {
          const kind = settings[entry.id].kind
          const failed = kind !== 'workspace' && settings[entry.id].lastSync?.ok === false
          return (
            <button
              key={entry.id}
              type="button"
              role="tab"
              aria-selected={section === entry.id}
              onClick={() => setSection(entry.id)}
              className={cn(
                '-mb-px flex shrink-0 items-center gap-2 border-b-2 px-3 py-2 text-sm font-medium transition-colors',
                section === entry.id ? 'border-primary text-foreground' : 'border-transparent text-muted-foreground hover:text-foreground',
              )}
            >
              {entry.label}
              <span className="text-xs font-normal text-muted-foreground">{SOURCE_KINDS[kind].label}</span>
              {failed ? <span className="inline-block size-1.5 rounded-full bg-destructive" aria-label="last sync failed" /> : null}
            </button>
          )
        })}
      </div>

      <SourceSettings key={section} source={source} settings={settings[section]} onSave={saveSettings} />
      <RecordsPanel key={`${section}-records`} source={source} settings={settings[section]} records={records[section]} typeNames={typeNames} onApplied={applied} />
    </div>
  )
}

// ---------------------------------------------------------------------------

function SourceSettings({ source, settings, onSave }) {
  const [value, setValue] = useState(settings)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const set = (changes) => setValue((prev) => ({ ...prev, ...changes }))
  const dirty = JSON.stringify(value) !== JSON.stringify(settings)
  const external = value.kind !== 'workspace'

  const save = async () => {
    const gaps = settingsGaps(value, source)
    if (gaps.length) {
      setError(`To read ${source.label.toLowerCase()} from ${SOURCE_KINDS[value.kind].label.toLowerCase()}, add ${gaps.join(', ')}.`)
      return
    }
    setError('')
    setSaving(true)
    await roundTrip()
    const { apiKey, ...rest } = value
    const saved = { ...rest, apiKeySet: rest.apiKeySet || Boolean(apiKey) }
    setSaving(false)
    setValue(saved)
    onSave(saved)
  }

  return (
    <Panel title={`Where ${source.label.toLowerCase()} come from`} description="One source per list. Applications already made keep what they were made with.">
      <div className="space-y-5">
        <fieldset className="space-y-2">
          <legend className="sr-only">Source</legend>
          <div className="grid gap-2 sm:grid-cols-3">
            {Object.entries(SOURCE_KINDS).map(([kind, { label, hint }]) => (
              <label key={kind} className={cn('flex cursor-pointer items-start gap-3 rounded-lg border p-3', value.kind === kind && 'border-primary bg-primary/5')}>
                <input type="radio" name={`source-kind-${source.id}`} checked={value.kind === kind} onChange={() => set({ kind })} className="mt-1 accent-[hsl(var(--primary))]" />
                <span>
                  <span className="block text-sm font-medium text-foreground">{label}</span>
                  <span className="block text-xs text-muted-foreground">{hint}</span>
                </span>
              </label>
            ))}
          </div>
        </fieldset>

        {value.kind === 'workspace' ? (
          <p className="text-sm text-muted-foreground">
            {source.label} are added and edited by hand in{' '}
            <Link to="/admin/settings?tab=products" className="text-primary hover:underline">
              Loan products
            </Link>
            . Nothing is synced.
          </p>
        ) : null}

        {value.kind === 'lms' ? (
          <Field id={`${source.id}-path`} label="LMS path" hint="The doctype or method that lists the records, for example /api/resource/Loan Product.">
            <Input id={`${source.id}-path`} value={value.path} onChange={(event) => set({ path: event.target.value })} className="font-mono text-xs" />
          </Field>
        ) : null}

        {value.kind === 'api' ? (
          <>
            <Field id={`${source.id}-url`} label="Address" hint="Answers a GET with the full list as JSON.">
              <Input id={`${source.id}-url`} value={value.baseUrl} onChange={(event) => set({ baseUrl: event.target.value })} placeholder="https://" />
            </Field>
            <div className="grid gap-4 sm:grid-cols-2">
              <SecretField id={`${source.id}-key`} label="API key" isSet={value.apiKeySet} value={value.apiKey} onChange={(apiKey) => set({ apiKey })} unsetHint="Sent as a bearer token. Stored encrypted." />
              <Field id={`${source.id}-records-at`} label="Records are under" hint="The JSON field holding the list. Empty if the answer is the list itself.">
                <Input id={`${source.id}-records-at`} value={value.recordsAt} onChange={(event) => set({ recordsAt: event.target.value })} className="font-mono text-xs" />
              </Field>
            </div>
          </>
        ) : null}

        {external ? (
          <>
            <div className="grid gap-4 sm:grid-cols-2">
              <Field id={`${source.id}-schedule`} label="Sync">
                <Select id={`${source.id}-schedule`} value={value.schedule} onChange={(event) => set({ schedule: event.target.value })}>
                  {Object.entries(SCHEDULES).map(([schedule, label]) => (
                    <option key={schedule} value={schedule}>
                      {label}
                    </option>
                  ))}
                </Select>
              </Field>
              <Field id={`${source.id}-missing`} label={`When ${/^[aeiou]/.test(source.noun) ? 'an' : 'a'} ${source.noun} is no longer in the source`} hint={ON_MISSING[value.onMissing].hint}>
                <Select id={`${source.id}-missing`} value={value.onMissing} onChange={(event) => set({ onMissing: event.target.value })}>
                  {Object.entries(ON_MISSING).map(([choice, { label }]) => (
                    <option key={choice} value={choice}>
                      {label}
                    </option>
                  ))}
                </Select>
              </Field>
            </div>

            <div className="rounded-lg border">
              <div className="border-b px-4 py-3">
                <h3 className="text-sm font-medium text-foreground">Field mapping</h3>
                <p className="text-xs text-muted-foreground">The source field each of ours is read from. {source.fields.find((field) => field.key === source.key).label} matches records on both sides.</p>
              </div>
              <div className="divide-y">
                {source.fields.map((field) => (
                  <div key={field.key} className="grid items-center gap-2 px-4 py-2.5 sm:grid-cols-[1fr_auto_1fr]">
                    <label htmlFor={`${source.id}-map-${field.key}`} className="text-sm text-foreground">
                      {field.label}
                      {field.required ? <span className="text-muted-foreground"> (required)</span> : null}
                    </label>
                    <ArrowRight className="hidden size-4 rotate-180 text-muted-foreground sm:block" aria-hidden="true" />
                    <Input
                      id={`${source.id}-map-${field.key}`}
                      value={value.mapping[field.key] || ''}
                      onChange={(event) => set({ mapping: { ...value.mapping, [field.key]: event.target.value } })}
                      placeholder={field.required ? '' : 'Not read'}
                      className="h-9 font-mono text-xs"
                    />
                  </div>
                ))}
              </div>
            </div>
          </>
        ) : null}
      </div>
      <FormError message={error} />
      <SaveBar dirty={dirty} saving={saving} onSave={save} />
    </Panel>
  )
}

// ---------------------------------------------------------------------------

function RecordsPanel({ source, settings, records, typeNames, onApplied }) {
  const [check, setCheck] = useState(null)
  const [checking, setChecking] = useState(false)
  const [applying, setApplying] = useState(false)
  const external = settings.kind !== 'workspace'
  const live = records.filter((record) => !record.retired)
  const ready = !settingsGaps(settings, source).length

  const runCheck = async () => {
    setChecking(true)
    setCheck(null)
    await roundTrip()
    const diff = diffRecords(records, MOCK_INCOMING[source.id], source.key, source.fields)
    setCheck({ diff, summary: syncSummary(diff, settings.onMissing), at: new Date().toISOString() })
    setChecking(false)
  }

  const apply = async () => {
    setApplying(true)
    await roundTrip()
    const list = applySync(records, MOCK_INCOMING[source.id], source.key, settings.onMissing)
    onApplied(list, { at: new Date().toISOString(), ok: true, message: describeSummary(check.summary, source.noun) })
    setApplying(false)
    setCheck(null)
  }

  const last = settings.lastSync
  const description = !external
    ? `${live.length} ${source.label.toLowerCase()} in use, typed in here.`
    : last
      ? `Last synced ${timeAgo(last.at)}${last.ok ? '' : ' and failed'}. ${last.message}`
      : 'Not synced yet.'
  const changes = check ? check.summary.added + check.summary.updated + check.summary.retired : 0

  return (
    <Panel
      title={check ? 'What a sync would change' : `${source.label} (${live.length})`}
      description={check ? `Read from the source just now. Nothing changes until you apply it.` : description}
      action={
        external ? (
          <Button size="sm" variant="outline" onClick={runCheck} disabled={checking || !ready} title={ready ? undefined : 'Save the source settings first'}>
            {checking ? <Loader2 className="animate-spin" /> : <RefreshCw />}
            {check ? 'Check again' : 'Check the source'}
          </Button>
        ) : null
      }
      bodyClassName="p-0"
    >
      {external && last && !last.ok && !check ? (
        <p role="status" className="m-4 flex items-start gap-2 rounded-md bg-destructive/10 p-3 text-sm text-destructive">
          <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
          <span>
            The sync of {dateTime(last.at)} failed: {last.message}
          </span>
        </p>
      ) : null}

      {check ? (
        <div className="flex flex-wrap items-center gap-2 border-b px-4 py-3">
          {Object.entries({ new: check.summary.added, changed: check.summary.updated, missing: check.summary.retired + check.summary.kept, same: check.summary.unchanged }).map(([change, count]) =>
            count ? (
              <Pill key={change} tone={CHANGES[change].tone}>
                {count} {CHANGES[change].label.toLowerCase()}
              </Pill>
            ) : null,
          )}
          {check.summary.kept ? <span className="text-xs text-muted-foreground">Kept here, as set above.</span> : null}
        </div>
      ) : null}

      <div className="overflow-x-auto">
        <table className="w-full min-w-[640px] text-sm">
          <caption className="sr-only">{source.label}</caption>
          <thead>
            <tr className="border-b bg-muted/40 text-left text-xs text-muted-foreground">
              {source.fields.map((field) => (
                <th key={field.key} scope="col" className={cn('px-4 py-2.5 font-medium', field.format && field.format !== 'type' && 'text-right')}>
                  {field.label}
                </th>
              ))}
              <th scope="col" className="px-4 py-2.5 font-medium">
                {check ? 'Change' : 'Status'}
              </th>
            </tr>
          </thead>
          <tbody className="divide-y">
            {check
              ? check.diff.map((row) => <DiffRow key={row.id} row={row} source={source} typeNames={typeNames} onMissing={settings.onMissing} />)
              : records.map((record) => (
                  <tr key={record[source.key]} className={cn(record.retired && 'text-muted-foreground')}>
                    {source.fields.map((field) => (
                      <Cell key={field.key} field={field} typeNames={typeNames}>
                        {formatValue(field.format, record[field.key], typeNames)}
                      </Cell>
                    ))}
                    <td className="px-4 py-3">{record.retired ? <Pill>Off</Pill> : <Pill tone="success">In use</Pill>}</td>
                  </tr>
                ))}
          </tbody>
        </table>
      </div>

      {check ? (
        <div className="flex flex-wrap items-center justify-end gap-2 border-t px-4 py-3">
          <Button size="sm" variant="ghost" onClick={() => setCheck(null)}>
            Cancel
          </Button>
          <Button size="sm" onClick={apply} disabled={applying || !changes}>
            {applying ? <Loader2 className="animate-spin" /> : changes ? <ArrowDownToLine /> : <Check />}
            {changes ? `Apply ${changes} ${changes === 1 ? 'change' : 'changes'}` : 'Nothing to apply'}
          </Button>
        </div>
      ) : null}
    </Panel>
  )
}

function Cell({ field, children, className }) {
  return <td className={cn('px-4 py-3', field.key === 'code' || field.key === 'key' ? 'whitespace-nowrap font-mono text-xs' : '', field.format && field.format !== 'type' && 'text-right tabular-nums', className)}>{children}</td>
}

/** One record of a check: the source's values, with what they replace struck through. */
function DiffRow({ row, source, typeNames, onMissing }) {
  const record = row.after || row.before
  const change = CHANGES[row.change]
  return (
    <tr className={cn(row.change === 'missing' && 'text-muted-foreground', row.change === 'same' && 'text-muted-foreground')}>
      {source.fields.map((field) => {
        const changed = row.changedFields.includes(field.key)
        return (
          <Cell key={field.key} field={field} typeNames={typeNames} className={cn(changed && 'bg-warning/5')}>
            {changed ? (
              <span className="inline-flex flex-wrap items-center gap-x-1.5">
                <s className="text-xs text-muted-foreground">{formatValue(field.format, row.before[field.key], typeNames)}</s>
                <span className="font-medium text-foreground">{formatValue(field.format, row.after[field.key], typeNames)}</span>
              </span>
            ) : (
              formatValue(field.format, record[field.key], typeNames)
            )}
          </Cell>
        )
      })}
      <td className="px-4 py-3">
        <span className="flex flex-col items-start gap-0.5">
          <Pill tone={change.tone}>{change.label}</Pill>
          {row.change === 'missing' ? <span className="text-xs">{onMissing === 'retire' ? 'Will be switched off' : 'Kept here'}</span> : null}
        </span>
      </td>
    </tr>
  )
}
