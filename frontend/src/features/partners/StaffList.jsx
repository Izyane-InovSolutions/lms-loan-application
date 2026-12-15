import React, { useEffect, useRef, useState } from 'react'
import { ChevronLeft, ChevronRight, Download, FileUp, Loader2, Pencil, Search, Trash2, UserPlus } from 'lucide-react'

import { Button } from '@/shared/ui/button'
import { Input } from '@/shared/ui/input'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/shared/ui/dialog'
import { cn } from '@/shared/lib/utils'
import { formatNrc } from '@/domain/nrc'
import { downloadStaffTemplate, readStaffFile } from './lib/staffListFile'
import { api } from '@/shared/api/client'
import { Field, FormError, Panel, dateTime } from '@/shared/ui/workspace'

const STAFF_PAGE_SIZE = 25

/** Downloads the Excel template, saying so if it can't be made. */
export const downloadTemplate = (partner, notify) => downloadStaffTemplate(partner).catch(() => notify('The template couldn’t be made. Try again.'))

/** A partner's staff list: who uploaded it and when, an upload (Excel or CSV) that replaces it, and the people on it, searchable, a page at a time. */
export function StaffList({ partner, notify, onUploaded }) {
  const input = useRef(null)
  const [uploading, setUploading] = useState(false)
  const [result, setResult] = useState(null)
  const [error, setError] = useState('')
  const [search, setSearch] = useState('')
  const [q, setQ] = useState('')
  const [page, setPage] = useState(1)
  const [people, setPeople] = useState({ status: 'loading' })
  // The person being added ({}) or edited, and the one waiting on "Remove?".
  const [editing, setEditing] = useState(null)
  const [removing, setRemoving] = useState(null)
  const [reload, setReload] = useState(0)
  const list = partner.staffList
  // After a change by hand: this page again, and the partner's count.
  const changed = (message) => {
    notify(message)
    setReload((count) => count + 1)
    onUploaded()
  }

  // The search waits for a pause in typing, and starts again from the first page.
  useEffect(() => {
    const timer = setTimeout(() => {
      setQ(search.trim())
      setPage(1)
    }, 300)
    return () => clearTimeout(timer)
  }, [search])

  useEffect(() => {
    if (!list?.count) {
      setPeople({ status: 'ready', people: [], total: 0 })
      return undefined
    }
    let cancelled = false
    setPeople((prev) => ({ ...prev, status: prev.people ? 'refreshing' : 'loading' }))
    const query = new URLSearchParams({ page: String(page), pageSize: String(STAFF_PAGE_SIZE), ...(q ? { q } : {}) })
    api(`/admin/partners/${partner.id}/staff/people?${query}`)
      .then((data) => !cancelled && setPeople({ status: 'ready', ...data }))
      .catch((loadError) => !cancelled && setPeople({ status: 'error', message: loadError.message }))
    return () => {
      cancelled = true
    }
  }, [partner.id, list?.version, list?.count, page, q, reload])

  const upload = async (file) => {
    if (!file) return
    setUploading(true)
    setError('')
    setResult(null)
    try {
      // An Excel sheet is read here into the same CSV text a CSV upload sends.
      const csv = await readStaffFile(file)
      if (!csv.trim()) throw new Error('That file has no rows to read.')
      const response = await api(`/admin/partners/${partner.id}/staff`, { method: 'POST', body: { csv } })
      setResult(response)
      setPage(1)
      notify(`Staff list uploaded: ${response.count.toLocaleString()} people`)
      onUploaded()
    } catch (uploadError) {
      setError(uploadError.message)
    } finally {
      setUploading(false)
      if (input.current) input.current.value = ''
    }
  }

  const total = people.total || 0
  const pages = Math.max(1, Math.ceil(total / STAFF_PAGE_SIZE))
  const from = total ? (page - 1) * STAFF_PAGE_SIZE + 1 : 0
  const to = Math.min(total, page * STAFF_PAGE_SIZE)

  return (
    <Panel
      title="Staff list"
      description={
        list?.count
          ? `${list.count.toLocaleString()} ${list.count === 1 ? 'person' : 'people'}${list.editedAt ? `, last changed ${dateTime(list.editedAt)}${list.editedByName ? ` by ${list.editedByName}` : ''}` : `, uploaded ${dateTime(list.uploadedAt)}${list.uploadedByName ? ` by ${list.uploadedByName}` : ''}`}. An upload replaces the whole list.`
          : 'None uploaded. The partner can still confirm applicants without one.'
      }
    >
      <input
        ref={input}
        type="file"
        accept=".xlsx,.csv,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        className="sr-only"
        onChange={(event) => upload(event.target.files?.[0])}
        aria-label={`Staff list (Excel or CSV) for ${partner.name}`}
      />
      <div className="flex flex-wrap items-center justify-between gap-3">
        {list?.count ? (
          <div className="relative w-full sm:w-72">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
            <Input aria-label="Find someone on the staff list" value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Name, employee no. or NRC" className="h-9 pl-8" />
          </div>
        ) : (
          <p className="max-w-xl text-sm text-muted-foreground">Fill in the Excel template, one person per row, and upload it as it is. A CSV with the columns nrc, employee_number and name works too.</p>
        )}
        <div className="flex flex-wrap gap-2">
          <Button variant="ghost" size="sm" onClick={() => downloadTemplate(partner, notify)}>
            <Download />
            Download template
          </Button>
          <Button variant="outline" size="sm" onClick={() => input.current?.click()} disabled={uploading}>
            {uploading ? <Loader2 className="animate-spin" /> : <FileUp />}
            {list?.count ? 'Replace staff list' : 'Upload staff list'}
          </Button>
          <Button size="sm" onClick={() => setEditing({})}>
            <UserPlus />
            Add a person
          </Button>
        </div>
      </div>
      {result?.skipped ? (
        <p role="status" className="mt-3 text-sm text-warning">
          {result.skipped} {result.skipped === 1 ? 'row was' : 'rows were'} skipped for a missing or malformed NRC (line {result.errors.join(', ')}
          {result.skipped > result.errors.length ? ', …' : ''}).
        </p>
      ) : null}
      <FormError message={error} />

      {list?.count ? (
        <div className="mt-4">
          {people.status === 'error' ? (
            <FormError message={people.message} />
          ) : people.status === 'loading' ? (
            <p className="flex items-center gap-2 py-6 text-sm text-muted-foreground">
              <Loader2 className="size-4 animate-spin" aria-hidden="true" />
              Loading the staff list…
            </p>
          ) : (
            <>
              <div className={cn('overflow-x-auto rounded-lg border transition-opacity', people.status === 'refreshing' && 'opacity-60')}>
                <table className="w-full min-w-[600px] text-sm">
                  <caption className="sr-only">Staff list of {partner.name}</caption>
                  <thead>
                    <tr className="border-b bg-muted/40 text-left text-xs text-muted-foreground">
                      <th scope="col" className="px-4 py-2.5 font-medium">
                        Name
                      </th>
                      <th scope="col" className="px-4 py-2.5 font-medium">
                        Employee no.
                      </th>
                      <th scope="col" className="px-4 py-2.5 font-medium">
                        NRC
                      </th>
                      <th scope="col" className="px-4 py-2.5">
                        <span className="sr-only">Actions</span>
                      </th>
                    </tr>
                  </thead>
                  <tbody className="divide-y">
                    {people.people.map((person) => (
                      <tr key={person.nrc}>
                        <td className="px-4 py-2.5 text-foreground">{person.name || <span className="text-muted-foreground">—</span>}</td>
                        <td className="px-4 py-2.5 tabular-nums text-muted-foreground">{person.employeeNumber || '—'}</td>
                        <td className="px-4 py-2.5 tabular-nums text-muted-foreground">{person.nrc}</td>
                        <td className="px-2 py-1.5 text-right">
                          <span className="inline-flex gap-1">
                            <Button variant="ghost" size="icon" className="size-8" aria-label={`Edit ${person.name || person.nrc}`} onClick={() => setEditing(person)}>
                              <Pencil />
                            </Button>
                            <Button variant="ghost" size="icon" className="size-8 text-destructive hover:text-destructive" aria-label={`Remove ${person.name || person.nrc}`} onClick={() => setRemoving(person)}>
                              <Trash2 />
                            </Button>
                          </span>
                        </td>
                      </tr>
                    ))}
                    {!people.people.length ? (
                      <tr>
                        <td colSpan={4} className="px-4 py-6 text-center text-sm text-muted-foreground">
                          {q ? `No one on the list matches “${q}”.` : 'The list is empty.'}
                        </td>
                      </tr>
                    ) : null}
                  </tbody>
                </table>
              </div>
              {total ? (
                <div className="mt-3 flex flex-wrap items-center justify-between gap-3 text-sm text-muted-foreground">
                  <span>
                    Showing{' '}
                    <span className="font-medium tabular-nums text-foreground">
                      {from.toLocaleString()}–{to.toLocaleString()}
                    </span>{' '}
                    of <span className="font-medium tabular-nums text-foreground">{total.toLocaleString()}</span>
                    {q ? ` matching “${q}”` : ''}
                  </span>
                  {pages > 1 ? (
                    <span className="flex items-center gap-2">
                      <Button variant="outline" size="sm" disabled={page <= 1} onClick={() => setPage(page - 1)} aria-label="Previous page">
                        <ChevronLeft />
                      </Button>
                      <span className="tabular-nums">
                        Page {page} of {pages}
                      </span>
                      <Button variant="outline" size="sm" disabled={page >= pages} onClick={() => setPage(page + 1)} aria-label="Next page">
                        <ChevronRight />
                      </Button>
                    </span>
                  ) : null}
                </div>
              ) : null}
            </>
          )}
        </div>
      ) : null}
      <PersonDialog
        partner={partner}
        person={editing}
        onClose={() => setEditing(null)}
        onSaved={(added) => {
          setEditing(null)
          changed(added ? 'Added to the staff list' : 'Staff member updated')
        }}
      />
      <RemovePersonDialog
        partner={partner}
        person={removing}
        onClose={() => setRemoving(null)}
        onRemoved={() => {
          setRemoving(null)
          changed('Removed from the staff list')
        }}
      />
    </Panel>
  )
}

/** Adding someone to the staff list (`person` is {}), or editing them: NRC, employee number and name. */
function PersonDialog({ partner, person, onClose, onSaved }) {
  const adding = !person?.id
  const [values, setValues] = useState({ nrc: '', employeeNumber: '', name: '' })
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)
  useEffect(() => {
    if (!person) return
    setValues({ nrc: person.nrc || '', employeeNumber: person.employeeNumber || '', name: person.name || '' })
    setError('')
    setSaving(false)
  }, [person])
  const set = (field) => (event) => setValues((prev) => ({ ...prev, [field]: field === 'nrc' ? formatNrc(event.target.value) : event.target.value }))

  const submit = async (event) => {
    event.preventDefault()
    setSaving(true)
    setError('')
    try {
      const path = `/admin/partners/${partner.id}/staff/people${adding ? '' : `/${person.id}`}`
      await api(path, { method: adding ? 'POST' : 'PATCH', body: values })
      onSaved(adding)
    } catch (saveError) {
      setError(saveError.message)
      setSaving(false)
    }
  }

  return (
    <Dialog open={Boolean(person)} onOpenChange={(open) => (open ? null : onClose())}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{adding ? 'Add a person' : 'Edit staff member'}</DialogTitle>
          <DialogDescription>{adding ? `Someone who works at ${partner.name}. Their applications are matched to the list by NRC.` : 'Changes apply to applications checked from now on.'}</DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-4" noValidate>
          <Field id="staff-nrc" label="NRC">
            <Input id="staff-nrc" inputMode="numeric" autoComplete="off" placeholder="123456/78/9" value={values.nrc} onChange={set('nrc')} autoFocus />
          </Field>
          <div className="grid gap-4 sm:grid-cols-2">
            <Field id="staff-employee" label="Employee no. (optional)">
              <Input id="staff-employee" autoComplete="off" value={values.employeeNumber} onChange={set('employeeNumber')} />
            </Field>
            <Field id="staff-name" label="Name (optional)">
              <Input id="staff-name" autoComplete="off" value={values.name} onChange={set('name')} />
            </Field>
          </div>
          <FormError message={error} />
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" disabled={saving || !values.nrc.trim()}>
              {saving ? <Loader2 className="animate-spin" /> : null}
              {adding ? 'Add' : 'Save'}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

/** "Remove … from the staff list?" */
function RemovePersonDialog({ partner, person, onClose, onRemoved }) {
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    setError('')
    setBusy(false)
  }, [person])
  const remove = async () => {
    setBusy(true)
    try {
      await api(`/admin/partners/${partner.id}/staff/people/${person.id}`, { method: 'DELETE' })
      onRemoved()
    } catch (removeError) {
      setError(removeError.message)
      setBusy(false)
    }
  }
  return (
    <Dialog open={Boolean(person)} onOpenChange={(open) => (open ? null : onClose())}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Remove {person?.name || person?.nrc} from the staff list?</DialogTitle>
          <DialogDescription>New applications from them won’t match the list. {partner.name} can still confirm them by hand.</DialogDescription>
        </DialogHeader>
        <FormError message={error} />
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="destructive" onClick={remove} disabled={busy}>
            {busy ? <Loader2 className="animate-spin" /> : <Trash2 />}
            Remove
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
