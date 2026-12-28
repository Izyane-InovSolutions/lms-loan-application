import React, { useEffect, useState } from 'react'
import { AlertTriangle, CheckCircle2, CircleDashed, Eye, Loader2, Pencil, Plus, Save } from 'lucide-react'
import { Button } from '@/shared/ui/button'
import { Input } from '@/shared/ui/input'
import { Select } from '@/shared/ui/select'
import { cn } from '@/shared/lib/utils'
import { LEGAL_CHECKS, LEGAL_ROLES, legalDocumentsOf, nextLegalSlot } from '@/domain/underwriting'
import { FormError, Panel, timeAgo } from '@/shared/ui/workspace'
import { textareaClass, SectionState, Missing, Labelled, Facts, SubHeading, FilePicker } from './parts'

const legalForm = (record) => ({
  title: { number: record?.title?.number || '', owner: record?.title?.owner || '', details: record?.title?.details || '' },
  verifiedBy: { name: record?.verifiedBy?.name || '', firm: record?.verifiedBy?.firm || '', role: record?.verifiedBy?.role || '', licence: record?.verifiedBy?.licence || '' },
  checks: Object.fromEntries(LEGAL_CHECKS.map(([key]) => [key, { done: Boolean(record?.checks?.[key]?.done), note: record?.checks?.[key]?.note || '' }])),
  remark: record?.remark || '',
})

/** How a check stands: done, an issue (not done, with a note), or not done. */
const checkState = (check) => (check?.done ? 'done' : check?.note ? 'issue' : 'open')

/** One asset's legal verification: documents, title, who verified it, the six checks, a remark. */
export function LegalCard({ record, entry, editable, documentOf, onView, onSave, onUpload }) {
  const [values, setValues] = useState(() => legalForm(record))
  const [labels, setLabels] = useState({})
  const [renaming, setRenaming] = useState(null)
  const [adding, setAdding] = useState(false)
  const [newName, setNewName] = useState('')
  const [busy, setBusy] = useState(null)
  const [error, setError] = useState('')
  // Checks whose note box was opened with "Add note" (one with a note always shows it).
  const [notesOpen, setNotesOpen] = useState({})
  useEffect(() => {
    setValues(legalForm(record))
    setLabels({})
    setNotesOpen({})
  }, [record?.at])

  const slots = legalDocumentsOf(record)
  const issues = LEGAL_CHECKS.filter(([key]) => checkState(record?.checks?.[key]) === 'issue').length
  const run = async (key, fn) => {
    setBusy(key)
    setError('')
    try {
      await fn()
      return true
    } catch (runError) {
      setError(runError.message)
      return false
    } finally {
      setBusy(null)
    }
  }
  const setPart = (part, key) => (event) => setValues((prev) => ({ ...prev, [part]: { ...prev[part], [key]: event.target.value } }))
  const setCheck = (key, change) => setValues((prev) => ({ ...prev, checks: { ...prev.checks, [key]: { ...prev.checks[key], ...change } } }))
  const save = (event) => {
    event.preventDefault()
    run('save', () => onSave({ ...values, documents: Object.fromEntries(Object.entries(labels).map(([key, label]) => [key, { label }])) }))
  }

  const documentList = (
    <ul className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
      {Object.entries(slots).map(([key, slot]) => {
        const file = slot.documentId ? documentOf(slot.documentId) : null
        const label = labels[key] ?? slot.label
        return (
          <li key={key} className={cn('flex flex-col justify-between gap-3 rounded-lg border p-3', !file && slot.required ? 'border-dashed border-warning/50' : 'border-dashed')}>
            <div className="min-w-0 text-sm">
              {renaming === key ? (
                <Input
                  autoFocus
                  aria-label="Document name"
                  value={label}
                  maxLength={120}
                  onChange={(event) => setLabels((prev) => ({ ...prev, [key]: event.target.value }))}
                  onBlur={() => setRenaming(null)}
                  onKeyDown={(event) => {
                    if (event.key === 'Enter') {
                      event.preventDefault()
                      setRenaming(null)
                    }
                  }}
                  className="h-8 text-sm"
                />
              ) : (
                <p className="font-medium text-foreground [overflow-wrap:anywhere]">
                  {label}
                  <span className="ml-1.5 text-xs font-normal text-muted-foreground">{slot.required ? 'Required' : 'Optional'}</span>
                </p>
              )}
              <p className={cn('text-xs [overflow-wrap:anywhere]', file || !slot.required ? 'text-muted-foreground' : 'text-warning')}>
                {file ? `${file.filename} · added ${timeAgo(file.createdAt)}` : 'Not attached'}
              </p>
            </div>
            <div className="flex shrink-0 flex-wrap gap-2">
              {file ? (
                <Button type="button" variant="outline" size="sm" className="h-8 px-3 text-xs" onClick={() => onView(file)}>
                  <Eye />
                  View
                </Button>
              ) : null}
              {editable ? (
                <>
                  <Button type="button" variant="ghost" size="sm" className="h-8 px-3 text-xs" onClick={() => setRenaming(key)}>
                    <Pencil />
                    Rename
                  </Button>
                  <FilePicker label={file ? 'Replace' : 'Attach'} busy={busy === `upload:${key}`} onFile={(picked) => run(`upload:${key}`, () => onUpload(key, picked, label))} />
                </>
              ) : null}
            </div>
          </li>
        )
      })}
    </ul>
  )

  if (!editable) {
    const role = LEGAL_ROLES.find(([key]) => key === record?.verifiedBy?.role)?.[1]
    return (
      <Panel title="Legal verification" action={<SectionState complete={entry?.complete} missing={entry?.missing} issues={issues} earlier={entry?.earlier} />}>
        <div className="space-y-4">
          <Missing entry={entry} />
          {documentList}
          <div className="grid items-start gap-x-8 gap-y-4 lg:grid-cols-2">
          <Facts
            rows={[
              ['Title / registration no.', record?.title?.number],
              ['Registered owner', record?.title?.owner],
              ['Registration details', record?.title?.details],
              ['Verified by', [record?.verifiedBy?.name, record?.verifiedBy?.firm, role].filter(Boolean).join(', ')],
              ['Licence no.', record?.verifiedBy?.licence],
            ]}
          />
          <ul className="space-y-1.5 text-sm">
            {LEGAL_CHECKS.map(([key, label]) => (
              <CheckLine key={key} label={label} check={record?.checks?.[key]} />
            ))}
          </ul>
          </div>
          {record?.remark ? <Facts rows={[['Remark', record.remark]]} /> : null}
        </div>
      </Panel>
    )
  }

  return (
    <Panel title="Legal verification" action={<SectionState complete={entry?.complete} missing={entry?.missing} issues={issues} earlier={entry?.earlier} />}>
      <form onSubmit={save} noValidate className="space-y-4">
        <Missing entry={entry} />
        <div className="space-y-2">
          <SubHeading>Documents</SubHeading>
          {documentList}
          {adding ? (
            <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
              <Input autoFocus aria-label="Name of the document" placeholder="Name of the document" value={newName} maxLength={120} onChange={(event) => setNewName(event.target.value)} className="h-8 text-sm sm:flex-1" />
              <div className="flex gap-2">
                <FilePicker
                  label="Choose file"
                  disabled={newName.trim().length < 2}
                  busy={busy === 'upload:new'}
                  onFile={async (file) => {
                    if (await run('upload:new', () => onUpload(nextLegalSlot(slots), file, newName.trim()))) {
                      setAdding(false)
                      setNewName('')
                    }
                  }}
                />
                <Button type="button" variant="ghost" size="sm" className="h-8" onClick={() => setAdding(false)}>
                  Cancel
                </Button>
              </div>
            </div>
          ) : (
            <Button type="button" variant="outline" size="sm" className="h-8" onClick={() => setAdding(true)}>
              <Plus />
              Add document
            </Button>
          )}
          {Object.keys(labels).length ? <p className="text-xs text-muted-foreground">Save to keep the new names.</p> : null}
        </div>

        <div className="grid items-start gap-x-8 gap-y-5 lg:grid-cols-2">
        <div className="space-y-5">
        <div className="space-y-3">
          <SubHeading>Title information</SubHeading>
          <div className="grid gap-3 sm:grid-cols-2">
            <Labelled label="Title / registration no.">
              <Input value={values.title.number} onChange={setPart('title', 'number')} className="h-9 text-sm" />
            </Labelled>
            <Labelled label="Registered owner">
              <Input autoCapitalize="words" value={values.title.owner} onChange={setPart('title', 'owner')} className="h-9 text-sm" />
            </Labelled>
            <Labelled label="Registration details" className="sm:col-span-2">
              <textarea rows={2} value={values.title.details} onChange={setPart('title', 'details')} maxLength={1000} className={textareaClass} />
            </Labelled>
          </div>
        </div>

        <div className="space-y-3">
          <SubHeading>Verified by</SubHeading>
          <div className="grid gap-3 sm:grid-cols-2">
            <Labelled label="Name">
              <Input autoCapitalize="words" value={values.verifiedBy.name} onChange={setPart('verifiedBy', 'name')} className="h-9 text-sm" />
            </Labelled>
            <Labelled label="Firm">
              <Input autoCapitalize="words" value={values.verifiedBy.firm} onChange={setPart('verifiedBy', 'firm')} className="h-9 text-sm" />
            </Labelled>
            <Labelled label="Role">
              <Select value={values.verifiedBy.role} onChange={setPart('verifiedBy', 'role')} className="h-9 text-sm">
                <option value="">Choose…</option>
                {LEGAL_ROLES.map(([key, label]) => (
                  <option key={key} value={key}>
                    {label}
                  </option>
                ))}
              </Select>
            </Labelled>
            <Labelled label="Licence no.">
              <Input value={values.verifiedBy.licence} onChange={setPart('verifiedBy', 'licence')} className="h-9 text-sm" />
            </Labelled>
          </div>
        </div>
        </div>

        <div className="space-y-2">
          <SubHeading>Legal checks</SubHeading>
          <p className="text-xs text-muted-foreground">Tick each check once done. Left unticked with a note, it shows as an issue.</p>
          <ul className="divide-y rounded-md border">
            {LEGAL_CHECKS.map(([key, label]) => {
              const check = values.checks[key]
              const state = checkState(check)
              return (
                <li key={key} className="space-y-2 px-3 py-2.5">
                  <div className="flex items-center gap-2 text-sm text-foreground">
                    <label className="flex min-w-0 flex-1 cursor-pointer items-center gap-2">
                      <input type="checkbox" checked={check.done} onChange={(event) => setCheck(key, { done: event.target.checked })} className="size-4 shrink-0 accent-primary" />
                      <span className="min-w-0">{label}</span>
                    </label>
                    {state === 'issue' ? <span className="shrink-0 text-xs font-medium text-destructive">Issue found</span> : null}
                    {!check.note && !notesOpen[key] ? (
                      <button type="button" onClick={() => setNotesOpen((prev) => ({ ...prev, [key]: true }))} className="shrink-0 rounded text-xs font-medium text-primary hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
                        Add note
                      </button>
                    ) : null}
                  </div>
                  {check.note || notesOpen[key] ? (
                    <Input autoFocus={!check.note} aria-label={`Note on ${label.toLowerCase()}`} placeholder="Note" value={check.note} maxLength={500} onChange={(event) => setCheck(key, { note: event.target.value })} className="ml-6 h-8 w-[calc(100%-1.5rem)] text-sm" />
                  ) : null}
                </li>
              )
            })}
          </ul>
        </div>
        </div>

        <Labelled label="Remark (optional)">
          <textarea rows={2} value={values.remark} onChange={(event) => setValues((prev) => ({ ...prev, remark: event.target.value }))} maxLength={1000} className={textareaClass} />
        </Labelled>

        <FormError message={error} />
        <div className="flex flex-wrap items-center gap-3">
          <Button type="submit" size="sm" disabled={Boolean(busy)}>
            {busy === 'save' ? <Loader2 className="animate-spin" /> : <Save />}
            Save legal verification
          </Button>
          {record?.byName ? (
            <p className="text-xs text-muted-foreground">
              Saved by {record.byName}, {timeAgo(record.at)}
            </p>
          ) : null}
        </div>
      </form>
    </Panel>
  )
}

function CheckLine({ label, check }) {
  const state = checkState(check)
  return (
    <li className="flex items-start gap-2">
      {state === 'done' ? (
        <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-success" aria-hidden="true" />
      ) : state === 'issue' ? (
        <AlertTriangle className="mt-0.5 size-4 shrink-0 text-destructive" aria-hidden="true" />
      ) : (
        <CircleDashed className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
      )}
      <span className="min-w-0 [overflow-wrap:anywhere]">
        <span className="text-foreground">{label}</span>
        {state === 'issue' ? <span className="text-destructive"> · Issue found: {check.note}</span> : state === 'done' && check.note ? <span className="text-muted-foreground"> · {check.note}</span> : null}
        {state === 'open' ? <span className="text-muted-foreground"> · Not done</span> : null}
      </span>
    </li>
  )
}
