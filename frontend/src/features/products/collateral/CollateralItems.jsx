import React, { useEffect, useState } from 'react'
import { Plus, Trash2 } from 'lucide-react'
import { Button } from '@/shared/ui/button'
import { Input } from '@/shared/ui/input'
import { Select } from '@/shared/ui/select'
import { cn } from '@/shared/lib/utils'
import { COLLATERAL_CODE_PATTERN } from '@/domain/collateral'
import { Field, Panel } from '@/shared/ui/workspace'
import { SaveCard } from '../ProductEditor.jsx'
import { asPercent, saveCatalog } from './CollateralTypes.jsx'
import { useSaveCollateral } from '../api.js'

export function CollateralItems({ catalog, onSaved, notify }) {
  const [value, setValue] = useState(catalog.items)
  const saveCollateral = useSaveCollateral()
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [draft, setDraft] = useState({ code: '', type: '', name: '' })
  useEffect(() => setValue(catalog.items), [catalog.items])
  const dirty = JSON.stringify(value) !== JSON.stringify(catalog.items)
  const update = (index, changes) => setValue((prev) => prev.map((item, position) => (position === index ? { ...item, ...changes } : item)))
  const typeOf = (key) => catalog.types.find((type) => type.key === key)
  const codeOf = (text) =>
    text
      .toUpperCase()
      .replace(/[^A-Z0-9_-]/g, '')
      .slice(0, 20)
  const draftProblem = !draft.code
    ? null
    : !COLLATERAL_CODE_PATTERN.test(draft.code)
      ? 'A code needs 2 to 20 capital letters, numbers or dashes.'
      : value.some((item) => item.code === draft.code)
        ? 'Another item already uses this code.'
        : null
  const duplicate = value.find((item, index) => value.findIndex((entry) => entry.code === item.code) !== index)

  const save = async () => {
    setSaving(true)
    setError('')
    try {
      onSaved(await saveCatalog(saveCollateral.mutateAsync, { types: catalog.types, items: value }, notify, 'Collateral items'))
    } catch (saveError) {
      setError(saveError.message)
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="space-y-5">
      <Panel
        title="Collateral items"
        description="What applicants pick when they pledge collateral. Each takes the haircut and loan-to-value ratio of its type (set under Collateral types); applicants enter the value themselves."
      >
        <div className="overflow-x-auto rounded-lg border">
          <table className="w-full min-w-[48rem] text-sm">
            <thead className="bg-muted/40 text-left text-xs text-muted-foreground">
              <tr>
                <th className="w-36 px-3 py-2 font-medium">Collateral code</th>
                <th className="w-52 px-3 py-2 font-medium">Collateral type</th>
                <th className="px-3 py-2 font-medium">Collateral name</th>
                <th className="w-24 px-3 py-2 font-medium">Loan to value</th>
                <th className="w-20 px-3 py-2 font-medium">Haircut</th>
                <th className="w-16 px-3 py-2 font-medium">Active</th>
                <th className="w-12 px-3 py-2">
                  <span className="sr-only">Delete</span>
                </th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {value.map((item, index) => {
                const type = typeOf(item.type)
                return (
                  <tr key={index} className={cn((item.retired || type?.retired) && 'opacity-60')}>
                    <td className="px-3 py-2">
                      <Input aria-label="Collateral code" value={item.code} onChange={(event) => update(index, { code: codeOf(event.target.value) })} className="h-9 font-mono text-sm" />
                    </td>
                    <td className="px-3 py-2">
                      <Select aria-label={`${item.code} collateral type`} value={item.type} onChange={(event) => update(index, { type: event.target.value })} className="h-9 text-sm">
                        {catalog.types.map((entry) => (
                          <option key={entry.key} value={entry.key}>
                            {entry.label}
                            {entry.retired ? ' (off)' : ''}
                          </option>
                        ))}
                      </Select>
                    </td>
                    <td className="px-3 py-2">
                      <Input aria-label={`${item.code} collateral name`} value={item.name} onChange={(event) => update(index, { name: event.target.value })} className="h-9 text-sm" />
                    </td>
                    <td className="px-3 py-2 tabular-nums text-muted-foreground" aria-readonly="true">
                      {type ? `${asPercent(type.ltv)}%` : '—'}
                    </td>
                    <td className="px-3 py-2 tabular-nums text-muted-foreground" aria-readonly="true">
                      {type ? `${asPercent(type.haircut)}%` : '—'}
                    </td>
                    <td className="px-3 py-2">
                      <input
                        type="checkbox"
                        aria-label={`${item.code} active`}
                        checked={!item.retired}
                        onChange={(event) => update(index, { retired: !event.target.checked })}
                        className="size-4 accent-primary"
                      />
                    </td>
                    <td className="px-3 py-2">
                      <Button
                        type="button"
                        variant="ghost"
                        size="icon"
                        className="size-9 text-destructive"
                        onClick={() => setValue((prev) => prev.filter((_, position) => position !== index))}
                        aria-label={`Delete ${item.code}`}
                        title="Delete. If applications already use it, it is switched off instead."
                      >
                        <Trash2 className="size-4" />
                      </Button>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
        {!value.length ? <p className="mt-3 text-sm text-muted-foreground">No items yet: applicants have nothing to pledge until you add some.</p> : null}
        <div className="mt-4 flex flex-wrap items-end gap-2">
          <Field id="new-collateral-code" label="Collateral code">
            <Input
              id="new-collateral-code"
              placeholder="e.g. MV-CAR"
              value={draft.code}
              onChange={(event) => setDraft({ ...draft, code: codeOf(event.target.value) })}
              className="h-9 w-36 font-mono text-sm"
            />
          </Field>
          <Field id="new-collateral-item-type" label="Collateral type">
            <Select id="new-collateral-item-type" value={draft.type} onChange={(event) => setDraft({ ...draft, type: event.target.value })} className="h-9 w-52 text-sm">
              <option value="">Choose…</option>
              {catalog.types
                .filter((type) => !type.retired)
                .map((type) => (
                  <option key={type.key} value={type.key}>
                    {type.label}
                  </option>
                ))}
            </Select>
          </Field>
          <Field id="new-collateral-name" label="Collateral name">
            <Input
              id="new-collateral-name"
              placeholder="e.g. Passenger vehicle"
              value={draft.name}
              onChange={(event) => setDraft({ ...draft, name: event.target.value })}
              className="h-9 w-56 text-sm"
            />
          </Field>
          {typeOf(draft.type) ? (
            <p className="pb-2 text-xs text-muted-foreground">
              LTV {asPercent(typeOf(draft.type).ltv)}% · haircut {asPercent(typeOf(draft.type).haircut)}%
            </p>
          ) : null}
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={!draft.code || Boolean(draftProblem) || !draft.type || draft.name.trim().length < 2}
            onClick={() => {
              setValue((prev) => [
                ...prev,
                {
                  code: draft.code,
                  type: draft.type,
                  name: draft.name.trim(),
                  retired: false,
                },
              ])
              setDraft({ code: '', type: '', name: '' })
            }}
          >
            <Plus />
            Add
          </Button>
        </div>
        {draftProblem ? <p className="mt-2 text-xs text-destructive">{draftProblem}</p> : null}
        {duplicate ? <p className="mt-2 text-xs text-destructive">The code {duplicate.code} is used twice.</p> : null}
      </Panel>
      <SaveCard
        dirty={dirty}
        saving={saving}
        error={error}
        onSave={save}
        onDiscard={() => setValue(catalog.items)}
        note="Applicants see the change straight away. Items already used on applications are switched off rather than deleted."
      />
    </div>
  )
}
