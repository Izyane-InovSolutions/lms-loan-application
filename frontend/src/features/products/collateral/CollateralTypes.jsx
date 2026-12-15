import React, { useEffect, useState } from 'react'
import { Plus, Shield, Trash2 } from 'lucide-react'
import { Button } from '@/shared/ui/button'
import { Input } from '@/shared/ui/input'
import { cn } from '@/shared/lib/utils'
import { buildCollateralCatalog } from '@/domain/collateral'
import { Field, Panel } from '@/shared/ui/workspace'
import { SaveCard } from '../ProductEditor.jsx'
import { slugOf } from '../lib.js'
import { useSaveCollateral } from '../api.js'

// Haircuts and loan-to-value ratios are kept as fractions (0.3) and shown as percentages (30).
export const asPercent = (value) => (value === '' || value === null || value === undefined ? '' : Number((Number(value) * 100).toFixed(2)))
export const fromPercent = (value) => (value === '' ? '' : Number(value) / 100)

/** Saves the whole catalog; a type or item that applications use comes back switched off instead of deleted. */
export const saveCatalog = async (saveCollateral, next, notify, what) => {
  const response = await saveCollateral(next)
  const saved = buildCollateralCatalog(response.collateral)
  const kept = [
    ...saved.types.filter((type) => !next.types.some((entry) => entry.key === type.key)).map((type) => type.label),
    ...saved.items.filter((item) => !next.items.some((entry) => entry.code === item.code)).map((item) => item.name),
  ]
  notify(
    kept.length
      ? `Saved. ${kept.join(', ')} ${kept.length === 1 ? 'is' : 'are'} used on applications, so ${kept.length === 1 ? 'it was' : 'they were'} switched off instead of deleted.`
      : `${what} saved`
  )
  return saved
}

export function CollateralTypes({ catalog, onSaved, notify }) {
  const [value, setValue] = useState(catalog.types)
  const saveCollateral = useSaveCollateral()
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [draft, setDraft] = useState({ label: '', haircut: '', ltv: '' })
  useEffect(() => setValue(catalog.types), [catalog.types])
  const dirty = JSON.stringify(value) !== JSON.stringify(catalog.types)
  const update = (key, changes) => setValue((prev) => prev.map((type) => (type.key === key ? { ...type, ...changes } : type)))
  const newKey = slugOf(draft.label).replace(/-/g, '_')
  const itemsOf = (key) => catalog.items.filter((item) => item.type === key).length
  const percentOk = (number, min, max) => number !== '' && number >= min && number <= max
  const canAdd = draft.label.trim().length >= 2 && /^[a-z]/.test(newKey) && !value.some((type) => type.key === newKey) && percentOk(draft.haircut, 0, 0.99) && percentOk(draft.ltv, 0.01, 1)

  const save = async () => {
    setSaving(true)
    setError('')
    try {
      onSaved(await saveCatalog(saveCollateral.mutateAsync, { types: value, items: catalog.items }, notify, 'Collateral types'))
    } catch (saveError) {
      setError(saveError.message)
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="space-y-5">
      <Panel
        title="Collateral types"
        description="Classes of security, and how each is valued: the haircut comes off the applicant’s stated value, and the loan-to-value ratio is the share of what is left that can be lent against. Switch a type off to stop offering its items."
      >
        <div className="overflow-x-auto rounded-lg border">
          <table className="w-full min-w-[36rem] text-sm">
            <thead className="bg-muted/40 text-left text-xs text-muted-foreground">
              <tr>
                <th className="px-3 py-2 font-medium">Collateral type name</th>
                <th className="w-32 px-3 py-2 font-medium">Haircut %</th>
                <th className="w-32 px-3 py-2 font-medium">Loan to value %</th>
                <th className="w-20 px-3 py-2 font-medium">Active</th>
                <th className="w-12 px-3 py-2">
                  <span className="sr-only">Delete</span>
                </th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {value.map((type) => (
                <tr key={type.key} className={cn(type.retired && 'opacity-60')}>
                  <td className="px-3 py-2">
                    <div className="flex items-center gap-2">
                      <Shield className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                      <Input aria-label="Collateral type name" value={type.label} onChange={(event) => update(type.key, { label: event.target.value })} className="h-9 text-sm" />
                    </div>
                    <p className="mt-1 pl-6 text-xs text-muted-foreground">{itemsOf(type.key) === 1 ? '1 item' : `${itemsOf(type.key)} items`}</p>
                  </td>
                  <td className="px-3 py-2 align-top">
                    <Input
                      aria-label={`${type.label} haircut %`}
                      type="number"
                      step="any"
                      min="0"
                      max="99"
                      value={asPercent(type.haircut)}
                      onChange={(event) =>
                        update(type.key, {
                          haircut: fromPercent(event.target.value),
                        })
                      }
                      className="h-9 text-sm"
                    />
                  </td>
                  <td className="px-3 py-2 align-top">
                    <Input
                      aria-label={`${type.label} loan to value %`}
                      type="number"
                      step="any"
                      min="1"
                      max="100"
                      value={asPercent(type.ltv)}
                      onChange={(event) =>
                        update(type.key, {
                          ltv: fromPercent(event.target.value),
                        })
                      }
                      className="h-9 text-sm"
                    />
                  </td>
                  <td className="px-3 py-2 align-top">
                    <input
                      type="checkbox"
                      aria-label={`${type.label} active`}
                      checked={!type.retired}
                      onChange={(event) => update(type.key, { retired: !event.target.checked })}
                      className="mt-2.5 size-4 accent-primary"
                    />
                  </td>
                  <td className="px-3 py-2 align-top">
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon"
                      className="size-9 text-destructive"
                      disabled={itemsOf(type.key) > 0}
                      onClick={() => setValue((prev) => prev.filter((entry) => entry.key !== type.key))}
                      aria-label={`Delete ${type.label}`}
                      title={itemsOf(type.key) > 0 ? 'Collateral items use this type. Move or delete them first.' : 'Delete. If applications already use it, it is switched off instead.'}
                    >
                      <Trash2 className="size-4" />
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="mt-4 flex flex-wrap items-end gap-2">
          <Field id="new-collateral-type" label="Add a type">
            <Input id="new-collateral-type" placeholder="e.g. Livestock" value={draft.label} onChange={(event) => setDraft({ ...draft, label: event.target.value })} className="h-9 w-56 text-sm" />
          </Field>
          <Field id="new-collateral-haircut" label="Haircut %">
            <Input
              id="new-collateral-haircut"
              type="number"
              step="any"
              placeholder="e.g. 30"
              value={asPercent(draft.haircut)}
              onChange={(event) => setDraft({ ...draft, haircut: fromPercent(event.target.value) })}
              className="h-9 w-28 text-sm"
            />
          </Field>
          <Field id="new-collateral-ltv" label="Loan to value %">
            <Input
              id="new-collateral-ltv"
              type="number"
              step="any"
              placeholder="e.g. 70"
              value={asPercent(draft.ltv)}
              onChange={(event) => setDraft({ ...draft, ltv: fromPercent(event.target.value) })}
              className="h-9 w-28 text-sm"
            />
          </Field>
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={!canAdd}
            onClick={() => {
              setValue((prev) => [
                ...prev,
                {
                  key: newKey,
                  label: draft.label.trim(),
                  haircut: draft.haircut,
                  ltv: draft.ltv,
                  retired: false,
                },
              ])
              setDraft({ label: '', haircut: '', ltv: '' })
            }}
          >
            <Plus />
            Add
          </Button>
        </div>
      </Panel>
      <SaveCard
        dirty={dirty}
        saving={saving}
        error={error}
        onSave={save}
        onDiscard={() => setValue(catalog.types)}
        note="Applies to applications submitted from now on; submitted ones keep the haircut and loan-to-value they were filed with."
      />
    </div>
  )
}
