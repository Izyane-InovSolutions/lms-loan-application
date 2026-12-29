import React, { useEffect, useState } from 'react'
import { Loader2 } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { cn } from '@/lib/utils'
import { Field, FormError } from '../components'
import { missingFields } from './obligationActions'

const textareaClass =
  'w-full rounded-md border border-input bg-background px-3 py-2 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring'

const todayIso = () => {
  const now = new Date()
  return new Date(now.getTime() - now.getTimezoneOffset() * 60000).toISOString().slice(0, 10)
}

/**
 * One action on a case's loans, accounts or payments, drawn from its form (obligationActions.js).
 *
 * Evidence used before isn't refused outright: the server says where it turned up, and the
 * same form is sent again with a written reason, which is kept with the decision.
 */
export function ObligationDialog({ form, onClose, onSubmit }) {
  const [values, setValues] = useState({})
  const [errors, setErrors] = useState({})
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [concerns, setConcerns] = useState(null)

  useEffect(() => {
    if (!form) return
    setValues(form.initial || {})
    setErrors({})
    setError('')
    setBusy(false)
    setConcerns(null)
  }, [form])

  if (!form) return null

  const set = (name, value) => {
    setValues((prev) => ({ ...prev, [name]: value }))
    setErrors((prev) => ({ ...prev, [name]: undefined }))
  }
  const reuse = concerns ? [{ name: 'reuseReason', label: 'Why it is right to use it here', type: 'textarea', required: true, hint: 'Kept with the decision.' }] : []
  const fields = [...form.fields.filter((field) => !field.showIf || field.showIf(values)), ...reuse]

  const handleSubmit = async (event) => {
    event.preventDefault()
    const missing = missingFields(fields, values)
    setErrors(missing)
    setError('')
    const first = fields.find((field) => missing[field.name])
    if (first) {
      document.getElementById(`obligation-${first.name}`)?.focus()
      return
    }
    setBusy(true)
    try {
      const { reuseReason, ...rest } = values
      const body = form.body ? form.body(rest) : rest
      // A form with a file is multipart: a plain property on it would never be sent.
      if (reuseReason && body instanceof FormData) body.append('reuseReason', reuseReason)
      else if (reuseReason) body.reuseReason = reuseReason
      await onSubmit(form, body)
      onClose()
    } catch (submitError) {
      if (submitError.code === 'evidence_reused') setConcerns(submitError.data?.concerns || [])
      setError(submitError.message)
      setBusy(false)
    }
  }

  return (
    <Dialog open onOpenChange={(open) => !open && !busy && onClose()}>
      <DialogContent className={cn('max-h-[calc(100dvh-2rem)] overflow-y-auto', form.wide && 'max-w-2xl')}>
        <DialogHeader>
          <DialogTitle>{form.title}</DialogTitle>
          <DialogDescription>{form.description}</DialogDescription>
        </DialogHeader>
        <form onSubmit={handleSubmit} className="space-y-4" noValidate>
          <div className={cn('grid gap-4', form.wide && 'sm:grid-cols-2')}>
            {fields.map((field) => (
              <div key={field.name} className={cn(form.wide && ['choice', 'textarea', 'checkbox'].includes(field.type) && 'sm:col-span-2')}>
                <FormField field={field} form={form} value={values[field.name]} error={errors[field.name]} onChange={(value) => set(field.name, value)} />
              </div>
            ))}
          </div>
          <FormError message={error} />
          <DialogFooter>
            <Button type="button" variant="outline" disabled={busy} onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" variant={form.tone === 'destructive' ? 'destructive' : 'default'} disabled={busy}>
              {busy ? <Loader2 className="animate-spin" aria-hidden="true" /> : null}
              {form.submitLabel}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

function FormField({ field, form, value, error, onChange }) {
  const id = `obligation-${field.name}`
  const described = error ? `${id}-error` : field.hint ? `${id}-hint` : undefined
  const wiring = { id, 'aria-invalid': error ? true : undefined, 'aria-describedby': described }

  if (field.type === 'choice') {
    return (
      <fieldset className="space-y-2" aria-describedby={described}>
        <legend className="text-sm font-medium text-foreground">{field.label}</legend>
        <div className="grid gap-2 sm:grid-cols-2">
          {field.options.map((option, index) => (
            <label
              key={option.value}
              className={cn(
                'relative flex cursor-pointer flex-col rounded-lg border p-3 text-sm transition has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-ring',
                value === option.value ? 'border-primary bg-primary/5 ring-1 ring-primary' : 'hover:bg-muted/40'
              )}
            >
              <input id={index === 0 ? id : undefined} type="radio" name={id} value={option.value} checked={value === option.value} onChange={() => onChange(option.value)} className="sr-only" />
              <span className="font-medium text-foreground">{option.label}</span>
              {option.hint ? <span className="mt-0.5 text-xs text-muted-foreground">{option.hint}</span> : null}
            </label>
          ))}
        </div>
        {error ? (
          <p id={`${id}-error`} role="alert" className="text-sm text-destructive">
            {error}
          </p>
        ) : null}
      </fieldset>
    )
  }
  if (field.type === 'checkbox') {
    return (
      <div className="space-y-1.5">
        <label className="flex cursor-pointer items-start gap-2 text-sm text-foreground">
          <input {...wiring} type="checkbox" checked={value === true} onChange={(event) => onChange(event.target.checked)} className="mt-0.5 size-4 accent-primary" />
          {field.label}
        </label>
        {error ? (
          <p id={`${id}-error`} role="alert" className="text-sm text-destructive">
            {error}
          </p>
        ) : null}
      </div>
    )
  }
  return (
    <Field id={id} label={field.label} hint={field.hint} error={error}>
      {field.type === 'textarea' ? (
        <textarea {...wiring} rows={3} className={textareaClass} value={value ?? ''} onChange={(event) => onChange(event.target.value)} />
      ) : field.type === 'select' ? (
        <Select {...wiring} value={value ?? ''} onChange={(event) => onChange(event.target.value)}>
          {field.options.map((option) => (
            <option key={option.value} value={option.value} disabled={option.disabled}>
              {option.label}
            </option>
          ))}
        </Select>
      ) : field.type === 'file' ? (
        <Input {...wiring} type="file" accept={(form.accept || ['application/pdf', 'image/jpeg', 'image/png']).join(',')} onChange={(event) => onChange(event.target.files?.[0] || null)} />
      ) : field.type === 'date' ? (
        <Input {...wiring} type="date" max={field.latest === 'today' ? todayIso() : undefined} value={value ?? ''} onChange={(event) => onChange(event.target.value)} />
      ) : (
        <Input {...wiring} type="text" inputMode={field.type === 'money' ? 'decimal' : field.type === 'number' ? 'numeric' : undefined} autoComplete="off" value={value ?? ''} onChange={(event) => onChange(event.target.value)} />
      )}
    </Field>
  )
}
