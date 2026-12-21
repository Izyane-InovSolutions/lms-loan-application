/* eslint-disable react/prop-types */
import React from 'react'

import { Input } from '@/shared/ui/input'
import { FormField } from './FormField'

/**
 * A labelled date, held as YYYY-MM-DD ('' when there is none), on the browser's own date input.
 * `min` and `max` are dates of the same form.
 */
export function DateField({ name, label, value, onChange, required = false, error, hint, min, max, className }) {
  return (
    <FormField name={name} label={label} required={required} error={error} hint={hint} className={className}>
      {(field) => <Input {...field} type="date" value={value || ''} min={min || undefined} max={max || undefined} onChange={(event) => onChange(event.target.value)} />}
    </FormField>
  )
}
