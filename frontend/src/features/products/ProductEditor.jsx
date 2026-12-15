import React, { useEffect, useState } from 'react'
import { AlertTriangle, CheckCircle2, CircleDot, Loader2, Save, Trash2, Undo2 } from 'lucide-react'
import { Button } from '@/shared/ui/button'
import { Input } from '@/shared/ui/input'
import { Select } from '@/shared/ui/select'
import { cn } from '@/shared/lib/utils'
import { APPLICANT_FORMS, LOAN_PURPOSES, OTHER_PURPOSE, OTHER_PURPOSE_MAX } from '@/domain/loanProducts'
import { GUARANTOR_REQUIREMENTS } from '@/domain/guarantors'
import { Field, Panel } from '@/shared/ui/workspace'
import { DeleteProductDialog } from './ProductList.jsx'
import { PreApprovalFields } from './fields/PreApprovalFields.jsx'
import { EligibilityFields } from './fields/EligibilityFields.jsx'
import { PricingFields } from './fields/PricingFields.jsx'
import { DocumentsEditor } from './fields/DocumentsEditor.jsx'
import { CollateralRules } from './collateral/CollateralRules.jsx'
import { textareaClass, editable } from './lib.js'

/**
 * "What it's for": one of the form's listed purposes, general purpose, or Other with the
 * admin's own wording (shown to applicants like a listed one). Calls onChange with
 * { purpose, customPurpose }.
 */
export function PurposeField({ id, form, purpose, customPurpose, hint, onChange }) {
  const other = purpose === OTHER_PURPOSE
  return (
    <Field id={id} label="What it’s for" hint={hint}>
      <div className="space-y-2">
        <Select
          id={id}
          value={purpose || ''}
          onChange={(event) => {
            const next = event.target.value
            onChange({ purpose: next || null, customPurpose: next === OTHER_PURPOSE ? customPurpose : '' })
          }}
        >
          <option value="">General purpose</option>
          {LOAN_PURPOSES[form].map((entry) => (
            <option key={entry.key} value={entry.key}>
              {entry.label}
            </option>
          ))}
          <option value={OTHER_PURPOSE}>Other…</option>
        </Select>
        {other ? (
          <Input
            id={`${id}-other`}
            aria-label="What the loan is for"
            placeholder="e.g. Solar installation loan"
            maxLength={OTHER_PURPOSE_MAX}
            value={customPurpose}
            onChange={(event) => onChange({ customPurpose: event.target.value })}
            autoFocus={!customPurpose}
          />
        ) : null}
      </div>
    </Field>
  )
}

export function ProductEditor({ product, loanTypes, types, partners = [], onSave, onDelete }) {
  const [deleting, setDeleting] = useState(false)
  const [value, setValue] = useState(product)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  useEffect(() => setValue(product), [product])
  const set = (changes) => setValue((prev) => ({ ...prev, ...changes }))
  const dirty = JSON.stringify(editable(value)) !== JSON.stringify(editable(product))

  const save = async () => {
    setSaving(true)
    setError('')
    try {
      await onSave(value)
    } catch (saveError) {
      setError(saveError.message)
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="space-y-5">
      <Panel
        title={value.name || 'Untitled product'}
        description={`${APPLICANT_FORMS[value.form].label} application form · id “${value.id}”`}
        action={<Toggle id={`${value.id}-enabled`} label="Offered" checked={value.enabled} onChange={(enabled) => set({ enabled })} />}
      >
        <div className="space-y-4">
          <div className="grid gap-4 sm:grid-cols-2">
            <Field id={`${value.id}-name`} label="Name">
              <Input id={`${value.id}-name`} value={value.name} onChange={(event) => set({ name: event.target.value })} />
            </Field>
            <Field id={`${value.id}-tagline`} label="Tagline" hint="One line under the name on the website.">
              <Input id={`${value.id}-tagline`} value={value.tagline} onChange={(event) => set({ tagline: event.target.value })} />
            </Field>
          </div>
          <Field id={`${value.id}-description`} label="Description">
            <textarea id={`${value.id}-description`} rows={3} className={textareaClass} value={value.description} onChange={(event) => set({ description: event.target.value })} />
          </Field>
        </div>
      </Panel>

      <Panel title="Loan type and eligibility" description="What the loan is for, how it is described, and who automatically qualifies.">
        <EligibilityFields product={value} loanTypes={loanTypes} onChange={set} />
      </Panel>

      <Panel title="Pricing" description="Submitted applications keep the price they were given.">
        <PricingFields id={value.id} pricing={value} onChange={set} />
      </Panel>

      <Panel title="Documents" description="What applicants upload. Each one is checked by the AI as it arrives.">
        <DocumentsEditor product={value} onChange={(documents) => set({ documents })} />
      </Panel>

      <Panel title="Collateral" description="Whether applicants pledge security for this loan, and how much.">
        <CollateralRules id={value.id} product={value} types={types} onChange={(changes) => set({ collateral: { ...value.collateral, ...changes } })} />
      </Panel>

      <Panel title="Guarantors" description="Whether applicants name someone who will repay if they can’t. Up to three; each guarantor’s name, NRC, phone, relationship and address are asked.">
        <fieldset className="grid gap-2 sm:grid-cols-3">
          <legend className="sr-only">Guarantors are</legend>
          {Object.entries(GUARANTOR_REQUIREMENTS).map(([key, entry]) => (
            <label
              key={key}
              className={cn(
                'flex cursor-pointer flex-col rounded-lg border p-3 text-sm',
                (value.guarantors?.requirement || 'none') === key ? 'border-primary bg-primary/5 ring-1 ring-primary' : 'hover:bg-muted/40'
              )}
            >
              <input
                type="radio"
                name={`${value.id}-guarantors`}
                value={key}
                checked={(value.guarantors?.requirement || 'none') === key}
                onChange={() => set({ guarantors: { requirement: key } })}
                className="sr-only"
              />
              <span className="font-medium text-foreground">{entry.label}</span>
              <span className="mt-0.5 text-xs text-muted-foreground">{entry.hint}</span>
            </label>
          ))}
        </fieldset>
      </Panel>

      {value.form === 'personal' ? (
        <Panel
          title="Pre-approval"
          description="For the employees of a partner you have an MoU with: the partner confirms each applicant works there, then a loan officer or sales manager issues the offer straight away, without appraisal, review or approval."
        >
          <PreApprovalFields id={value.id} preApproval={value.preApproval || {}} partners={partners} onChange={(changes) => set({ preApproval: { ...(value.preApproval || {}), ...changes } })} />
        </Panel>
      ) : null}

      <Panel title="Delete this product" description="Applicants can no longer choose it. Applications already made under it keep it, so they still read as they did.">
        <Button type="button" variant="outline" className="border-destructive/40 text-destructive hover:bg-destructive/10 hover:text-destructive" onClick={() => setDeleting(true)}>
          <Trash2 />
          Delete {product.name}
        </Button>
      </Panel>
      <DeleteProductDialog product={product} open={deleting} onOpenChange={setDeleting} onDelete={onDelete} />

      <SaveCard
        dirty={dirty}
        saving={saving}
        error={error}
        onSave={save}
        onDiscard={() => setValue(product)}
        note="Saved changes apply to new applications straight away. Submitted applications keep the terms they were given."
      />
    </div>
  )
}

/**
 * Stays at the foot of the screen while editing: whether there is anything unsaved, what
 * saving does, and the buttons. A failed save says why here, beside the button.
 */
export function SaveCard({ dirty, saving, error, note, onSave, onDiscard }) {
  const Icon = error ? AlertTriangle : dirty ? CircleDot : CheckCircle2
  return (
    <div className="sticky bottom-4 z-10">
      <div
        role="status"
        className={cn(
          'flex flex-col gap-3 rounded-xl border bg-card px-4 py-3 shadow-lg transition-colors sm:flex-row sm:items-center',
          error ? 'border-destructive/50' : dirty ? 'border-warning/50' : 'border-border'
        )}
      >
        <div className="flex min-w-0 flex-1 items-start gap-3">
          <Icon className={cn('mt-0.5 size-4 shrink-0', error ? 'text-destructive' : dirty ? 'text-warning' : 'text-success')} aria-hidden="true" />
          <div className="min-w-0">
            <p className="text-sm font-medium text-foreground">{error ? 'Not saved' : dirty ? 'Unsaved changes' : 'All changes saved'}</p>
            <p className={cn('text-xs', error ? 'text-destructive' : 'text-muted-foreground')}>{error || note}</p>
          </div>
        </div>
        <div className="flex shrink-0 justify-end gap-2">
          {dirty ? (
            <Button type="button" variant="ghost" size="sm" onClick={onDiscard} disabled={saving}>
              <Undo2 />
              Discard
            </Button>
          ) : null}
          <Button type="button" size="sm" onClick={onSave} disabled={!dirty || saving}>
            {saving ? <Loader2 className="animate-spin" /> : <Save />}
            Save changes
          </Button>
        </div>
      </div>
    </div>
  )
}

export function Toggle({ id, label, checked, onChange }) {
  return (
    <label htmlFor={id} className="flex shrink-0 cursor-pointer items-center gap-3 text-sm font-medium text-foreground">
      {label}
      <span className="relative">
        <input id={id} type="checkbox" role="switch" checked={checked} onChange={(event) => onChange(event.target.checked)} className="peer sr-only" />
        <span className="block h-6 w-11 rounded-full bg-muted transition-colors peer-checked:bg-primary peer-focus-visible:ring-2 peer-focus-visible:ring-ring peer-focus-visible:ring-offset-2" />
        <span className="absolute left-0.5 top-0.5 size-5 rounded-full bg-white shadow transition-transform peer-checked:translate-x-5" />
      </span>
    </label>
  )
}
