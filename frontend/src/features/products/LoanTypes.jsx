import React, { useEffect, useState } from 'react'
import { Plus, Trash2 } from 'lucide-react'
import { Button } from '@/shared/ui/button'
import { Input } from '@/shared/ui/input'
import { Select } from '@/shared/ui/select'
import { APPLICANT_FORMS, LOAN_TYPE_KEY_PATTERN, buildLoanTypes, subcategoryOf } from '@/domain/loanProducts'
import { api } from '@/shared/api/client'
import { Field, Panel } from '@/shared/ui/workspace'
import { SaveCard } from './ProductEditor.jsx'
import { slugOf } from './lib.js'

/**
 * The loan categories applicants choose first (Personal loans, Business loans, …), each with
 * the sub categories they choose next (Asset loans, Non-asset loans, …). A category uses one of
 * the two application forms, chosen when it is added. A category or sub category with products
 * can't be deleted: move its products first (on each product, Loan category / Sub category).
 */
export function LoanTypes({ loanTypes, products, onSaved, notify }) {
  const [value, setValue] = useState(loanTypes)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [draft, setDraft] = useState({ label: '', form: 'personal' })
  const [subDrafts, setSubDrafts] = useState({})
  useEffect(() => setValue(loanTypes), [loanTypes])
  const dirty = JSON.stringify(value) !== JSON.stringify(loanTypes)
  const update = (key, changes) => setValue((prev) => prev.map((type) => (type.key === key ? { ...type, ...changes } : type)))
  const updateSub = (typeKey, subKey, changes) =>
    setValue((prev) =>
      prev.map((type) =>
        type.key === typeKey
          ? {
              ...type,
              subcategories: type.subcategories.map((sub) => (sub.key === subKey ? { ...sub, ...changes } : sub)),
            }
          : type
      )
    )
  const countOf = (key) => products.filter((product) => product.loanType === key).length
  // Counted against the saved categories: a product's sub category is resolved as the server will.
  const countInSub = (typeKey, subKey) => products.filter((product) => product.loanType === typeKey && subcategoryOf(product, loanTypes)?.key === subKey).length
  const newKey = slugOf(draft.label)
  const canAdd = draft.label.trim().length >= 2 && LOAN_TYPE_KEY_PATTERN.test(newKey) && !value.some((type) => type.key === newKey)

  const addSub = (type) => {
    const label = (subDrafts[type.key] || '').trim()
    const key = slugOf(label)
    if (label.length < 2 || !LOAN_TYPE_KEY_PATTERN.test(key) || type.subcategories.some((sub) => sub.key === key)) return
    update(type.key, {
      subcategories: [...type.subcategories, { key, label, description: '' }],
    })
    setSubDrafts((prev) => ({ ...prev, [type.key]: '' }))
  }

  const save = async () => {
    setSaving(true)
    setError('')
    try {
      const response = await api('/settings/loanTypes', {
        method: 'PUT',
        body: { types: value },
      })
      onSaved(buildLoanTypes(response.loanTypes))
      notify('Loan categories saved')
    } catch (saveError) {
      setError(saveError.message)
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="space-y-5">
      <Panel
        title="Loan categories"
        description="What applicants choose first, then a sub category, then a product. Each category uses the individual or the company application form; every product belongs to one category and one of its sub categories."
      >
        <ul className="space-y-4">
          {value.map((type) => {
            const count = countOf(type.key)
            const saved = loanTypes.some((entry) => entry.key === type.key)
            return (
              <li key={type.key} className="rounded-lg border">
                <div className="grid gap-3 p-3 sm:grid-cols-[minmax(0,14rem)_minmax(0,1fr)_auto] sm:items-start">
                  <div className="space-y-1">
                    <Input aria-label="Loan category name" value={type.label} onChange={(event) => update(type.key, { label: event.target.value })} className="h-9 text-sm font-medium" />
                    <p className="text-xs text-muted-foreground">
                      {APPLICANT_FORMS[type.form].label} form · {count} {count === 1 ? 'product' : 'products'}
                      {saved ? '' : ' · new'}
                    </p>
                  </div>
                  <Input
                    aria-label={`What ${type.label} are`}
                    placeholder="One line for applicants, e.g. For farmers and agricultural co-operatives"
                    value={type.description}
                    onChange={(event) => update(type.key, { description: event.target.value })}
                    className="h-9 text-sm"
                  />
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon"
                    className="size-9 text-destructive"
                    disabled={count > 0 || value.length === 1}
                    onClick={() => setValue((prev) => prev.filter((entry) => entry.key !== type.key))}
                    aria-label={`Delete ${type.label}`}
                    title={
                      count > 0
                        ? `Move its ${count} ${count === 1 ? 'product' : 'products'} to another loan category first (Products → Loan category).`
                        : value.length === 1
                          ? 'Keep at least one loan category.'
                          : 'Delete this loan category.'
                    }
                  >
                    <Trash2 className="size-4" />
                  </Button>
                </div>
                <div className="border-t bg-muted/30 p-3">
                  <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Sub categories</p>
                  <ul className="space-y-2">
                    {type.subcategories.map((sub) => {
                      const inSub = countInSub(type.key, sub.key)
                      return (
                        <li key={sub.key} className="grid gap-2 sm:grid-cols-[minmax(0,14rem)_minmax(0,1fr)_auto] sm:items-start">
                          <div className="space-y-1">
                            <Input
                              aria-label="Sub category name"
                              value={sub.label}
                              onChange={(event) =>
                                updateSub(type.key, sub.key, {
                                  label: event.target.value,
                                })
                              }
                              className="h-9 bg-card text-sm"
                            />
                            <p className="text-xs text-muted-foreground">
                              {inSub} {inSub === 1 ? 'product' : 'products'}
                            </p>
                          </div>
                          <Input
                            aria-label={`What ${sub.label} are`}
                            placeholder="One line for applicants"
                            value={sub.description}
                            onChange={(event) =>
                              updateSub(type.key, sub.key, {
                                description: event.target.value,
                              })
                            }
                            className="h-9 bg-card text-sm"
                          />
                          <Button
                            type="button"
                            variant="ghost"
                            size="icon"
                            className="size-9 text-destructive"
                            disabled={inSub > 0 || type.subcategories.length === 1}
                            onClick={() =>
                              update(type.key, {
                                subcategories: type.subcategories.filter((entry) => entry.key !== sub.key),
                              })
                            }
                            aria-label={`Delete ${sub.label}`}
                            title={
                              inSub > 0
                                ? `Move its ${inSub} ${inSub === 1 ? 'product' : 'products'} to another sub category first (Products → Sub category).`
                                : type.subcategories.length === 1
                                  ? 'Keep at least one sub category.'
                                  : 'Delete this sub category.'
                            }
                          >
                            <Trash2 className="size-4" />
                          </Button>
                        </li>
                      )
                    })}
                  </ul>
                  <div className="mt-3 flex flex-wrap items-center gap-2">
                    <Input
                      aria-label={`Add a sub category to ${type.label}`}
                      placeholder={type.form === 'personal' ? 'e.g. Salary advance' : 'e.g. Agricultural finance'}
                      value={subDrafts[type.key] || ''}
                      onChange={(event) =>
                        setSubDrafts((prev) => ({
                          ...prev,
                          [type.key]: event.target.value,
                        }))
                      }
                      onKeyDown={(event) => {
                        if (event.key === 'Enter') {
                          event.preventDefault()
                          addSub(type)
                        }
                      }}
                      className="h-9 w-64 bg-card text-sm"
                    />
                    <Button type="button" variant="outline" size="sm" disabled={(subDrafts[type.key] || '').trim().length < 2} onClick={() => addSub(type)}>
                      <Plus />
                      Add sub category
                    </Button>
                  </div>
                </div>
              </li>
            )
          })}
        </ul>
        <p className="mt-2 text-xs text-muted-foreground">A category or sub category with products can’t be deleted: move them first.</p>
        <div className="mt-4 flex flex-wrap items-end gap-2">
          <Field id="new-loan-type" label="Add a loan category">
            <Input id="new-loan-type" placeholder="e.g. Agricultural loans" value={draft.label} onChange={(event) => setDraft({ ...draft, label: event.target.value })} className="h-9 w-64 text-sm" />
          </Field>
          <Field id="new-loan-type-form" label="Application form">
            <Select id="new-loan-type-form" value={draft.form} onChange={(event) => setDraft({ ...draft, form: event.target.value })} className="h-9 w-48 text-sm">
              {Object.entries(APPLICANT_FORMS).map(([key, entry]) => (
                <option key={key} value={key}>
                  {entry.label}
                </option>
              ))}
            </Select>
          </Field>
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={!canAdd}
            onClick={() => {
              const label = draft.label.trim()
              setValue((prev) => [
                ...prev,
                {
                  key: newKey,
                  label,
                  description: '',
                  form: draft.form,
                  subcategories: [{ key: 'general', label, description: '' }],
                },
              ])
              setDraft({ label: '', form: 'personal' })
            }}
          >
            <Plus />
            Add
          </Button>
        </div>
        <p className="mt-2 text-xs text-muted-foreground">The form can’t be changed once the category is saved: it decides the questions its applicants answer.</p>
      </Panel>
      <SaveCard
        dirty={dirty}
        saving={saving}
        error={error}
        onSave={save}
        onDiscard={() => setValue(loanTypes)}
        note="Applicants see the change straight away. A new category or sub category shows on the website once one of its products is switched on."
      />
    </div>
  )
}
